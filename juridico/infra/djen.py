"""A API pública de comunicações do DJEN (CNJ), a mesma que o site comunica.pje.jus.br usa — SÓ por número da OAB.

Sessão 27 (25/12/2026), pelo pedido "mais funções… o que poderia ajudar o advogado". É a parte que os concorrentes mais cobram.

- Para fora vai SÓ o número da OAB, o estado e o período. Nada de cliente, de caso ou de processo.
- Só começa quando o próprio advogado liga o acompanhamento da OAB dele (`casos_de_uso/intimacoes.py`).
- A API não pede chave e limita os pedidos (cerca de 20 por minuto): uma consulta de cada vez, com pausa entre duas.
- O formato (endereço, parâmetros, datas AAAA-MM-DD, 100 por página) foi conferido em três fontes independentes, porque a
  página oficial recusa leitura automática. O projeto Rito (MIT, github.com/matheusmongarde/rito) documenta o limite e o
  teto por consulta: só a informação veio de lá, nenhum código.

`JURIDICO_DJEN`: vazio = a API; `gravado` = publicações FICTÍCIAS (demonstração, nada sai do computador); `desligado` (os
testes).
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date, timedelta

URL = "https://comunicaapi.pje.jus.br/api/v1/comunicacao"
AGENTE = "consulta-intimacoes/1.0"
TEMPO_S = 30
TAMANHO_MAX = 30_000_000
INTERVALO_S = 3.5
POR_PAGINA = 100
PAGINAS_MAX = 10                 # 1.000 comunicações por período; acima disso, o período é dividido ao meio


class DjenIndisponivel(RuntimeError):
    """O DJEN não respondeu agora (429, erro do servidor, rede): vale tentar de novo mais tarde."""


class DjenRecusou(RuntimeError):
    """O pedido foi recusado (repetir não adianta)."""


@dataclass(frozen=True)
class Leitura:
    itens: list[dict]
    ate: date | None             # último dia lido sem buraco desde o começo (None = nem o primeiro trecho veio inteiro)
    completa: bool


class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):      # o endereço é fixo: um desvio para outro site não é seguido
        return None


_abridor = urllib.request.build_opener(_SemRedirecionar)


def _abrir(pedido, prazo):
    return _abridor.open(pedido, timeout=prazo)


class Djen:
    modo = "real"

    def __init__(self, intervalo_s: float = INTERVALO_S, dormir=time.sleep, agora_s=time.monotonic):
        self._intervalo_s, self._dormir, self._agora_s = intervalo_s, dormir, agora_s
        self._ultimo: float | None = None
        self._trava = threading.Lock()

    def _pagina(self, oab: str, uf: str, de: date, ate: date, pagina: int) -> tuple[int, list[dict]]:
        q = urllib.parse.urlencode({"numeroOab": oab, "ufOab": uf, "dataDisponibilizacaoInicio": de.isoformat(),
                                    "dataDisponibilizacaoFim": ate.isoformat(), "pagina": pagina, "itensPorPagina": POR_PAGINA})
        pedido = urllib.request.Request(f"{URL}?{q}", headers={"Accept": "application/json", "User-Agent": AGENTE})
        with self._trava:
            if self._ultimo is not None:
                falta = self._intervalo_s - (self._agora_s() - self._ultimo)
                if falta > 0:
                    self._dormir(falta)
            try:
                with _abrir(pedido, TEMPO_S) as r:
                    dados = r.read(TAMANHO_MAX + 1)
            except urllib.error.HTTPError as e:
                e.close()
                if e.code == 429 or e.code >= 500:
                    raise DjenIndisponivel(f"o DJEN respondeu {e.code}: nova tentativa mais tarde") from None
                raise DjenRecusou(f"o DJEN recusou o pedido ({e.code})") from None
            except Exception as e:  # noqa: BLE001 — qualquer falha de rede vira o mesmo aviso claro
                raise DjenIndisponivel(f"sem resposta do DJEN ({type(e).__name__})") from None
            finally:
                self._ultimo = self._agora_s()
        if len(dados) > TAMANHO_MAX:
            raise DjenRecusou("a resposta do DJEN passou do tamanho máximo")
        try:
            j = json.loads(dados)
        except ValueError:
            raise DjenIndisponivel("resposta do DJEN fora do formato") from None
        itens, total = (j.get("items"), j.get("count")) if isinstance(j, dict) else (None, None)
        if not isinstance(itens, list) or isinstance(total, bool) or not isinstance(total, int) or total < 0:
            raise DjenIndisponivel("resposta do DJEN fora do formato")
        return total, itens

    def buscar(self, oab: str, uf: str, de: date, ate: date) -> Leitura:
        if not re.fullmatch(r"\d{1,7}", oab) or not re.fullmatch(r"[A-Z]{2}", uf) or de > ate:
            raise DjenRecusou("consulta inválida")
        itens: list[dict] = []
        for n in range(1, PAGINAS_MAX + 1):
            total, pagina = self._pagina(oab, uf, de, ate, n)
            if n == 1 and total > PAGINAS_MAX * POR_PAGINA and de < ate:
                return self._dividir(oab, uf, de, ate)
            itens += pagina
            if len(itens) >= total:
                return Leitura(itens, ate, True)
            if not pagina:                    # disse que há mais e não mandou: não dá para dizer que leu tudo
                break
        # um dia só acima do teto: a API não entrega mais que isso. O cursor segue, com o aviso de que faltou parte
        return Leitura(itens, ate if de == ate else None, False)

    def _dividir(self, oab: str, uf: str, de: date, ate: date) -> Leitura:
        meio = de + timedelta(days=(ate - de).days // 2)
        a = self.buscar(oab, uf, de, meio)
        b = self.buscar(oab, uf, meio + timedelta(days=1), ate)
        lido = (b.ate or meio) if a.ate == meio else a.ate
        return Leitura(a.itens + b.itens, lido, a.completa and b.completa)


class DjenGravado:
    """DEMONSTRAÇÃO: publicações FICTÍCIAS e nenhum pedido sai do computador. A mesma OAB recebe sempre as mesmas."""
    modo = "gravado"

    def __init__(self, numeros: tuple[str, ...] = ()):
        self.numeros = numeros            # processos fictícios da demonstração (dominio/processos.com_digitos)

    def buscar(self, oab: str, uf: str, de: date, ate: date) -> Leitura:
        def item(n: int, dias: int, numero: str, tipo: str, classe: str, orgao: str, texto: str) -> dict:
            return {"id": n, "data_disponibilizacao": (ate - timedelta(days=dias)).isoformat(), "numero_processo": numero,
                    "siglaTribunal": "TJPR", "tipoComunicacao": tipo, "tipoDocumento": "Despacho", "nomeClasse": classe,
                    "nomeOrgao": orgao, "texto": texto, "link": None, "ativo": True}
        n = list(self.numeros) or []
        if len(n) < 2:
            return Leitura([], ate, True)
        itens = [
            item(900001, 1, n[0], "Intimação", "Procedimento Comum Cível", "Vara fictícia da demonstração",
                 "<p>DESPACHO FICTÍCIO da demonstração.</p><p>Intime-se a parte autora para, no prazo de 15 (quinze) dias, "
                 "manifestar-se sobre a contestação e os documentos.</p>"),
            item(900002, 3, n[1], "Intimação", "Procedimento do Juizado Especial Cível", "Juizado fictício da demonstração",
                 "<p>ATO FICTÍCIO da demonstração.</p><p>Fica designada audiência de conciliação. Informe os contatos no "
                 "prazo de cinco dias.</p>"),
            item(900003, 6, n[0], "Lista de distribuição", "Procedimento Comum Cível", "Distribuidor fictício",
                 "Processo distribuído por sorteio (publicação fictícia, sem prazo)."),
        ]
        return Leitura([i for i in itens if i["data_disponibilizacao"] >= de.isoformat()], ate, True)


def escolher():
    """O DJEN deste computador: `Djen` (a API pública), `DjenGravado` (demonstração) ou None (desligado)."""
    modo = os.environ.get("JURIDICO_DJEN", "").strip().lower()
    if modo == "desligado":
        return None
    if modo == "gravado":
        return DjenGravado()
    if modo not in ("", "real"):
        raise ValueError(f"JURIDICO_DJEN desconhecido: {modo!r} (use gravado ou desligado)")
    return Djen()


def situacao(d) -> dict:
    if d is None:
        return {"ligado": False, "modo": "desligado", "explicacao": "A consulta ao DJEN está desligada neste computador."}
    if getattr(d, "modo", "") == "gravado":
        return {"ligado": True, "modo": "gravado",
                "explicacao": "Demonstração: as publicações são FICTÍCIAS e nenhum pedido sai do computador."}
    return {"ligado": True, "modo": "real",
            "explicacao": "Consulta à API pública do DJEN (CNJ), quatro vezes por dia: vai só o número da OAB, o estado e o "
                          "período. Publicação fora do DJEN (portal do tribunal, Domicílio Judicial Eletrônico, sistemas que "
                          "ainda não o usam) NÃO aparece aqui: continue conferindo os tribunais."}
