"""A API pública do DataJud (CNJ) — SÓ consulta por número de processo.

Sessão 15 (módulo 7). OK do usuário para o DataJud em 08/12/2026; regra da sessão 14: nunca varredura de índice (a API
devolveu 429 depois de duas consultas pesadas).

- Para fora vai SÓ o número (20 dígitos, já conferido pelos dígitos do CNJ) e o tribunal: nada do cliente nem do caso.
- A chave pública do CNJ vem do ambiente ou do `.env` local (`DATAJUD_API_KEY`), NUNCA do código: ela muda de tempos
  em tempos, e o git não guarda chave nenhuma. Sem a chave, a consulta fica desligada e a tela explica.
- Uma consulta de cada vez, com pausa mínima entre duas, prazo curto e resposta de tamanho limitado.
- Falha que passa sozinha (429, erro 5xx, rede) = `DataJudIndisponivel` (a fila tenta de novo); chave recusada,
  tribunal inexistente, resposta grande demais = `DataJudRecusou` (repetir não adianta).

`JURIDICO_DATAJUD`: vazio = a API, se houver chave; `gravado` = dados FICTÍCIOS (demonstração, nada sai do computador);
`desligado` = sem consulta (os testes).
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import relogio

URL = "https://api-publica.datajud.cnj.jus.br/api_publica_{alias}/_search"
AGENTE = "consulta-processual/1.0"
TEMPO_S = 30
TAMANHO_MAX = 8_000_000
INTERVALO_S = 2.0
BASE_GRAVADO = datetime(2026, 11, 2, 13, 0, tzinfo=timezone.utc)   # datas FIXAS: a mesma consulta, o mesmo andamento
POR_CONSULTA = 10                 # um documento por grau do mesmo número (1º grau, 2º grau, juizado…)
_ALIAS = re.compile(r"^(stj|tst|trf[1-6]|trt([1-9]|1\d|2[0-4])|tj[a-z]{2,3})$")


class DataJudIndisponivel(RuntimeError):
    """O DataJud não respondeu agora (429, erro do servidor, rede): vale tentar de novo mais tarde."""


class DataJudRecusou(RuntimeError):
    """O DataJud recusou o pedido (chave, tribunal) ou respondeu algo que não dá para usar: repetir não adianta."""


def _abrir(pedido, timeout):
    """A chamada de rede (os testes trocam esta função; nenhum teste vai à API)."""
    return urllib.request.urlopen(pedido, timeout=timeout)  # noqa: S310 — endereço fixo, https


def _conferir(alias: str, numero: str) -> None:
    if not _ALIAS.match(alias or ""):
        raise ValueError("tribunal fora da lista conferida")
    if not (isinstance(numero, str) and len(numero) == 20 and numero.isdigit()):
        raise ValueError("número do processo fora do padrão (20 dígitos)")


class DataJud:
    modo = "real"

    def __init__(self, chave: str, intervalo_s: float = INTERVALO_S, dormir=time.sleep, agora_s=time.monotonic):
        if not chave or not chave.strip():
            raise ValueError("DataJud sem chave")
        self._chave = chave.strip()
        self._intervalo_s = intervalo_s
        self._dormir = dormir
        self._agora_s = agora_s
        self._trava = threading.Lock()
        self._ultimo: float | None = None

    def __repr__(self) -> str:          # a chave nunca aparece em log nem em erro
        return "DataJud(modo='real')"

    def buscar(self, alias: str, numero: str) -> list[dict]:
        """Os documentos (`_source`) do número no tribunal. Lista vazia = o DataJud não tem esse número."""
        _conferir(alias, numero)
        corpo = json.dumps({"query": {"match": {"numeroProcesso": numero}}, "size": POR_CONSULTA}).encode()
        pedido = urllib.request.Request(URL.format(alias=alias), data=corpo, method="POST", headers={
            "Authorization": f"APIKey {self._chave}", "Content-Type": "application/json",
            "Accept": "application/json", "User-Agent": AGENTE})
        with self._trava:                                   # uma consulta de cada vez, com pausa entre duas
            if self._ultimo is not None:
                falta = self._intervalo_s - (self._agora_s() - self._ultimo)
                if falta > 0:
                    self._dormir(falta)
            try:
                with _abrir(pedido, TEMPO_S) as r:
                    dados = r.read(TAMANHO_MAX + 1)
            except urllib.error.HTTPError as e:
                e.close()
                if e.code in (401, 403):
                    raise DataJudRecusou(f"o DataJud recusou a chave ({e.code}): confira a DATAJUD_API_KEY no .env "
                                         "(a chave pública do CNJ muda de tempos em tempos)") from None
                if e.code == 404:
                    raise DataJudRecusou(f"o DataJud não tem o tribunal {alias.upper()} (404)") from None
                if e.code == 429 or e.code >= 500:
                    raise DataJudIndisponivel(f"o DataJud respondeu {e.code}: nova tentativa mais tarde") from None
                raise DataJudRecusou(f"o DataJud recusou o pedido ({e.code})") from None
            except Exception as e:  # noqa: BLE001 — qualquer falha de rede vira o mesmo aviso claro
                raise DataJudIndisponivel(f"sem resposta do DataJud ({type(e).__name__})") from None
            finally:
                self._ultimo = self._agora_s()
        if len(dados) > TAMANHO_MAX:
            raise DataJudRecusou("a resposta do DataJud passou do tamanho máximo")
        try:
            j = json.loads(dados)
        except ValueError:
            raise DataJudIndisponivel("resposta do DataJud fora do formato") from None
        hits = j.get("hits", {}).get("hits") if isinstance(j, dict) and isinstance(j.get("hits"), dict) else None
        if not isinstance(hits, list):
            raise DataJudIndisponivel("resposta do DataJud fora do formato")
        return [h["_source"] for h in hits if isinstance(h, dict) and isinstance(h.get("_source"), dict)]


class DataJudGravado:
    """DEMONSTRAÇÃO: andamentos FICTÍCIOS e nenhum pedido sai do computador.

    Cada consulta do mesmo número depois da primeira traz um andamento novo (a demonstração mostra o alerta). Número
    com o sequencial começando por 9 = "não encontrado"."""
    modo = "gravado"

    def __init__(self):
        self._trava = threading.Lock()
        self._extras: dict[str, list[str]] = {}       # número -> as datas dos andamentos novos (um por consulta)

    def __repr__(self) -> str:
        return "DataJudGravado()"

    def buscar(self, alias: str, numero: str) -> list[dict]:
        _conferir(alias, numero)
        if numero.startswith("9"):
            return []
        agora = relogio.agora()
        with self._trava:
            if numero in self._extras:                # da segunda consulta em diante: um andamento novo
                self._extras[numero].append(relogio.iso(agora))
            extras = list(self._extras.setdefault(numero, []))
        def em(dias: int) -> str:
            return relogio.iso(BASE_GRAVADO + timedelta(days=dias))
        movimentos = [
            {"codigo": 26, "nome": "Distribuição", "dataHora": em(0),
             "complementosTabelados": [{"descricao": "tipo_de_distribuicao", "nome": "sorteio"}]},
            {"codigo": 51, "nome": "Conclusão", "dataHora": em(2)},
            {"codigo": 11010, "nome": "Mero expediente", "dataHora": em(5)},
            {"codigo": 60, "nome": "Expedição de documento", "dataHora": em(6),
             "complementosTabelados": [{"descricao": "tipo_de_documento", "nome": "Carta"}]},
        ] + [{"codigo": 85, "nome": f"Petição nº {i} (andamento fictício da demonstração)", "dataHora": x}
             for i, x in enumerate(extras, 1)]                  # o nº separa duas consultas no mesmo segundo
        return [{"numeroProcesso": numero, "grau": "G1", "nivelSigilo": 0,
                 "classe": {"codigo": 7, "nome": "Procedimento Comum Cível"},
                 "orgaoJulgador": {"nome": "Vara fictícia da demonstração"},
                 "sistema": {"nome": "PJe"}, "formato": {"nome": "Eletrônico"},
                 "assuntos": [{"nome": "Indenização por Dano Moral"}],
                 "dataAjuizamento": em(0), "dataHoraUltimaAtualizacao": relogio.iso(agora),
                 "movimentos": movimentos}]


def _chave_do_env(raiz_local: Path | None) -> str | None:
    if os.environ.get("DATAJUD_API_KEY"):
        return os.environ["DATAJUD_API_KEY"].strip() or None
    if raiz_local is not None and (raiz_local / ".env").exists():
        from .mensagens import _ler_env
        return _ler_env(raiz_local / ".env").get("DATAJUD_API_KEY") or None
    return None


def escolher(raiz_local: Path | None = None):
    """O DataJud deste computador: `DataJud` (com a chave), `DataJudGravado` (demonstração) ou None (desligado)."""
    modo = os.environ.get("JURIDICO_DATAJUD", "").strip().lower()
    if modo == "desligado":
        return None
    if modo == "gravado":
        return DataJudGravado()
    if modo not in ("", "real"):
        raise ValueError(f"JURIDICO_DATAJUD desconhecido: {modo!r} (use gravado ou desligado)")
    chave = _chave_do_env(raiz_local)
    return DataJud(chave) if chave else None


def situacao(d) -> dict:
    if d is None:
        return {"ligado": False, "modo": "desligado",
                "explicacao": "A consulta ao DataJud está desligada neste computador: falta a chave pública do CNJ "
                              "(DATAJUD_API_KEY) no .env local. Os processos cadastrados ficam guardados e são "
                              "consultados quando a chave existir."}
    if getattr(d, "modo", "") == "gravado":
        return {"ligado": True, "modo": "gravado",
                "explicacao": "Demonstração: os andamentos são FICTÍCIOS e nenhum pedido sai do computador."}
    return {"ligado": True, "modo": "real",
            "explicacao": "Consulta à API pública do DataJud (CNJ): vai só o número do processo, uma vez por dia."}
