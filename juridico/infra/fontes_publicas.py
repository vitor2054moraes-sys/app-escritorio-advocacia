"""Módulo 5 (sessão 13): feriados nacionais (BrasilAPI) e séries mensais do Banco Central (SGS), guardados no banco.

Autorização do usuário (08/12/2026): o servidor consulta a BrasilAPI e a API do Banco Central, e o pedido leva SÓ o
ano ou o código da série — nada do caso sai. Os endereços são FIXOS (nenhuma parte vem de quem pede), com prazo de
resposta curto e tamanho máximo. Fonte fora do ar vira erro claro ("tente de novo"), nunca um calendário incompleto.

Guardar no banco: o ano de feriados já buscado não é pedido de novo (o ano corrente e o seguinte são renovados a cada
30 dias, para pegar um feriado novo por lei); o mês de índice já publicado também não. Mês que ainda não saiu é
consultado de novo no máximo a cada 6 horas.
"""
from __future__ import annotations

import json
import re
import threading
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from sqlalchemy import delete, insert, select

from . import relogio
from .banco import Banco

URL_FERIADOS = "https://brasilapi.com.br/api/feriados/v1/{ano}"
URL_SGS = "https://api.bcb.gov.br/dados/serie/bcdata.sgs.{serie}/dados?formato=json&dataInicial={de}&dataFinal={ate}"
AGENTE = "calculadora-de-prazos/1.0"
TEMPO_S = 15
TAMANHO_MAX = 2_000_000
RENOVAR_ANO = timedelta(days=30)
REPETIR_SERIE = timedelta(hours=6)
_DATA = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATA_BR = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")


class FonteIndisponivel(RuntimeError):
    """A BrasilAPI ou o Banco Central não responderam (ou responderam fora do formato)."""


def _baixar_json(url: str, sem_dado_404: bool = False):
    pedido = urllib.request.Request(url, headers={"User-Agent": AGENTE, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(pedido, timeout=TEMPO_S) as r:  # noqa: S310 — endereço fixo, https
            corpo = r.read(TAMANHO_MAX + 1)
    except urllib.error.HTTPError as e:
        if sem_dado_404 and e.code == 404:
            return None
        raise FonteIndisponivel(f"a fonte respondeu {e.code}") from e
    except Exception as e:  # noqa: BLE001 — qualquer falha de rede vira o mesmo aviso claro
        raise FonteIndisponivel(f"sem resposta ({type(e).__name__})") from e
    if len(corpo) > TAMANHO_MAX:
        raise FonteIndisponivel("resposta grande demais")
    try:
        return json.loads(corpo)
    except ValueError as e:
        raise FonteIndisponivel("resposta fora do formato") from e


def baixar_feriados(ano: int) -> list[tuple[str, str]]:
    dados = _baixar_json(URL_FERIADOS.format(ano=int(ano)))
    if not isinstance(dados, list):
        raise FonteIndisponivel("BrasilAPI: resposta fora do formato")
    out = []
    for x in dados:
        if not (isinstance(x, dict) and isinstance(x.get("date"), str) and _DATA.match(x["date"])
                and isinstance(x.get("name"), str) and x["date"].startswith(str(ano))):
            raise FonteIndisponivel("BrasilAPI: feriado fora do formato")
        out.append((x["date"], x["name"][:120]))
    if not out:
        raise FonteIndisponivel("BrasilAPI: ano sem nenhum feriado")
    return out


def baixar_serie(serie: int, de: date, ate: date) -> dict[str, str]:
    """{'AAAA-MM': '0.42'} entre os dois meses. O SGS responde 404 quando não há dado no intervalo: vira {}."""
    url = URL_SGS.format(serie=int(serie), de=de.strftime("%d/%m/%Y"), ate=ate.strftime("%d/%m/%Y"))
    dados = _baixar_json(url, sem_dado_404=True)
    if dados is None or (isinstance(dados, dict) and dados.get("erro")):
        return {}
    if not isinstance(dados, list):
        raise FonteIndisponivel("Banco Central: resposta fora do formato")
    out = {}
    for x in dados:
        m = _DATA_BR.match(str(x.get("data", ""))) if isinstance(x, dict) else None
        try:
            valor = Decimal(str(x.get("valor")))
        except (InvalidOperation, AttributeError) as e:
            raise FonteIndisponivel("Banco Central: valor fora do formato") from e
        if m is None or not valor.is_finite() or abs(valor) > 100:
            raise FonteIndisponivel("Banco Central: dado fora do formato")
        out[f"{m.group(3)}-{m.group(2)}"] = str(valor)
    return out


class FontesPublicas:
    def __init__(self, banco: Banco, feriados: Callable[[int], list[tuple[str, str]]] = baixar_feriados,
                 serie: Callable[[int, date, date], dict[str, str]] = baixar_serie):
        self.banco = banco
        self._baixar_feriados = feriados
        self._baixar_serie = serie
        self._trava = threading.Lock()

    # ------------------------------------------------------------------ feriados
    def feriados(self, anos: list[int]) -> dict[date, str]:
        fa, f = self.banco.t("feriados_anos"), self.banco.t("feriados")
        agora = relogio.agora()
        with self._trava:
            with self.banco.leitura() as c:
                guardados = {r.ano: r.obtido_em for r in c.execute(select(fa).where(fa.c.ano.in_(anos)))}
            renovar = [a for a in anos if a not in guardados
                       or (a >= agora.year and agora - relogio.de_iso(guardados[a]) > RENOVAR_ANO)]
            for ano in renovar:
                try:
                    lista = self._baixar_feriados(ano)
                except FonteIndisponivel:
                    if ano in guardados:          # renovação falhou: o que já está guardado continua valendo
                        continue
                    raise
                with self.banco.transacao() as c:
                    c.execute(delete(f).where(f.c.ano == ano))
                    c.execute(delete(fa).where(fa.c.ano == ano))
                    for d, nome in lista:
                        c.execute(insert(f).values(data=d, nome=nome, ano=ano))
                    c.execute(insert(fa).values(ano=ano, fonte="BrasilAPI (feriados nacionais)",
                                                obtido_em=relogio.iso(agora)))
            with self.banco.leitura() as c:
                return {date.fromisoformat(r.data): r.nome for r in c.execute(select(f).where(f.c.ano.in_(anos)))}

    # ------------------------------------------------------------------ séries do Banco Central
    def serie_mensal(self, serie: int, meses: list[tuple[int, int]]) -> dict[tuple[int, int], Decimal]:
        if not meses:
            return {}
        im, ic = self.banco.t("indices_mensais"), self.banco.t("indices_consultas")
        chaves = [f"{y:04d}-{m:02d}" for y, m in meses]
        agora = relogio.agora()
        with self._trava:
            with self.banco.leitura() as c:
                tem = {r.mes: r.valor for r in c.execute(select(im).where(im.c.serie == serie, im.c.mes.in_(chaves)))}
                ultima = c.execute(select(ic.c.consultado_em).where(ic.c.serie == serie)).scalar()
            faltam = [k for k in chaves if k not in tem]
            recente = ultima is not None and agora - relogio.de_iso(ultima) < REPETIR_SERIE
            # só falta o fim (mês ainda não publicado) e a consulta é recente: não pergunta de novo
            so_o_fim = faltam and all(k > max(tem) for k in faltam) if tem else False
            if faltam and not (recente and so_o_fim):
                y, m = map(int, faltam[0].split("-"))
                yf, mf = map(int, faltam[-1].split("-"))
                fim = (date(yf + (mf == 12), mf % 12 + 1, 1) - timedelta(days=1))
                baixados = self._baixar_serie(serie, date(y, m, 1), fim)
                with self.banco.transacao() as c:
                    novos = {k: v for k, v in baixados.items() if k in faltam}
                    for k, v in novos.items():
                        c.execute(insert(im).values(serie=serie, mes=k, valor=v, obtido_em=relogio.iso(agora)))
                    c.execute(delete(ic).where(ic.c.serie == serie))
                    c.execute(insert(ic).values(serie=serie, consultado_em=relogio.iso(agora)))
                tem.update(novos)
        return {(int(k[:4]), int(k[5:])): Decimal(v) for k, v in tem.items()}
