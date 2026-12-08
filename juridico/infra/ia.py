"""Quem escreve o rascunho da análise (módulo 3, sessão 10). O caso de uso (`casos_de_uso/analise.py`) não sabe qual.

Implementações (mesma interface `analisar(sistema, entrada, schema) -> RespostaIA`):
- **`claude`**: a API do Claude pelo SDK oficial (`anthropic`, em `requirements-ia.txt`, instalado só quando o
  escritório for usar). Liga sozinha quando há `ANTHROPIC_API_KEY` no ambiente ou no `.env` da pasta local. Saída
  ESTRUTURADA (`output_config.format` com o JSON Schema da resposta): o modelo só consegue responder no formato. A parte
  fixa do pedido (regras, agente da área, catálogo de fontes) vai com cache de prompt, e o caso vem depois dela.
- **`gravada`**: as respostas já geradas para os 12 casos fictícios (`casos_ficticios/respostas/<area>.json`). É a
  demonstração sem custo e sem rede: a tela diz que é uma resposta gravada.
- **`desligada`**: sem chave e fora da demonstração. O botão explica o que falta.

Escolha: `JURIDICO_IA=claude|gravada|desligada`; sem ela, `claude` se houver chave e o SDK estiver instalado.
Nada pessoal vai para a IA: o caso de uso só manda o relato PSEUDONIMIZADO e conferido (regra 12).
"""
from __future__ import annotations

import copy
import importlib.util
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from ..config import RAIZ

MODELO_CLAUDE = "claude-opus-5-5"
ESFORCO = "high"               # análise jurídica: raciocínio mais fundo (a triagem, quando usar IA, fica em "low")
MAX_TOKENS = 32000
RESPOSTAS_GRAVADAS = RAIZ / "casos_ficticios" / "respostas"


class IaIndisponivel(RuntimeError):
    """Não há quem analise aqui (sem chave, sem SDK, sem resposta gravada para a área)."""


class IaFalhou(RuntimeError):
    """A chamada não deu uma resposta utilizável (recusa, corte por tamanho, JSON quebrado, erro da API).
    `transitoria`: pode passar sozinha (rede, tempo esgotado, limite de pedidos, API sobrecarregada) — a fila tenta de
    novo mais tarde; recusa, corte e JSON quebrado NÃO (repetir só gastaria créditos)."""

    def __init__(self, msg: str, transitoria: bool = False):
        super().__init__(msg)
        self.transitoria = transitoria


# erros do SDK que passam sozinhos (o próprio SDK já repete algumas vezes; aqui é a fila, minutos depois)
_TRANSITORIOS = {"APIConnectionError", "APITimeoutError", "RateLimitError", "InternalServerError", "OverloadedError",
                 "ServiceUnavailableError"}


def _transitorio(e: Exception) -> bool:
    status = getattr(e, "status_code", None)
    return type(e).__name__ in _TRANSITORIOS or (isinstance(status, int) and (status in (408, 409, 429) or status >= 500))


@dataclass(frozen=True)
class RespostaIA:
    dados: dict
    modelo: str
    tokens_entrada: int | None = None
    tokens_saida: int | None = None


class ModeloIA(Protocol):
    nome: str

    def analisar(self, sistema: str, entrada: str, schema: dict, area: str) -> RespostaIA: ...


# ------------------------------------------------------------------ demonstração
class IaGravada:
    nome = "gravada"

    def __init__(self, pasta: Path = RESPOSTAS_GRAVADAS):
        self.pasta = pasta

    def analisar(self, sistema: str, entrada: str, schema: dict, area: str) -> RespostaIA:
        arq = self.pasta / f"{area}.json"
        if not arq.exists():
            raise IaIndisponivel(f"não há resposta gravada para a área '{area}' (demonstração)")
        return RespostaIA(json.loads(arq.read_text(encoding="utf-8")), "resposta gravada (demonstração)")


# ------------------------------------------------------------------ Claude
_SUPORTADAS = {"type", "properties", "required", "items", "enum", "const", "anyOf", "additionalProperties",
               "description", "$ref", "$defs", "format"}


def schema_para_api(schema: dict) -> dict:
    """O JSON Schema da resposta só com as palavras que a saída estruturada aceita. O resto (título, $id, $schema…)
    continua valendo: a resposta passa de novo pelo validador completo (`tools/validar_rascunhos.py`)."""
    def limpar(x):
        if isinstance(x, dict):
            saida = {}
            for k, v in x.items():
                if k == "properties":
                    saida[k] = {nome: limpar(sub) for nome, sub in v.items()}
                elif k == "$defs":
                    saida[k] = {nome: limpar(sub) for nome, sub in v.items()}
                elif k in _SUPORTADAS:
                    saida[k] = limpar(v)
            if saida.get("type") == "object" and "properties" in saida:
                saida["additionalProperties"] = False
            return saida
        if isinstance(x, list):
            return [limpar(v) for v in x]
        return x
    return limpar(copy.deepcopy(schema))


class IaClaude:
    nome = "claude"

    def __init__(self, cliente=None, modelo: str = MODELO_CLAUDE, chave: str | None = None):
        """`cliente`: um `anthropic.Anthropic()` (ou um falso, nos testes). Sem ele, cria o do SDK com a chave."""
        if cliente is None:
            if importlib.util.find_spec("anthropic") is None:
                raise IaIndisponivel("o SDK do Claude não está instalado (pip install -r requirements-ia.txt)")
            import anthropic
            cliente = anthropic.Anthropic(api_key=chave) if chave else anthropic.Anthropic()
        self.cliente = cliente
        self.modelo = modelo

    def analisar(self, sistema: str, entrada: str, schema: dict, area: str) -> RespostaIA:
        pedido = dict(
            model=self.modelo,
            max_tokens=MAX_TOKENS,
            # a parte fixa (regras + agente da área + fontes) primeiro e com cache; o caso, que muda, depois
            system=[{"type": "text", "text": sistema, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": entrada}],
            output_config={"effort": ESFORCO, "format": {"type": "json_schema", "schema": schema_para_api(schema)}},
        )
        try:
            with self.cliente.messages.stream(**pedido) as fluxo:     # resposta longa: em fluxo, sem estourar o tempo
                msg = fluxo.get_final_message()
        except IaFalhou:
            raise
        except Exception as e:  # noqa: BLE001 — erro do SDK/da rede vira falha registrada, sem derrubar o site
            raise IaFalhou(f"a API do Claude não respondeu: {type(e).__name__}", transitoria=_transitorio(e)) from e
        if msg.stop_reason == "refusal":
            raise IaFalhou("o Claude recusou o pedido (a análise fica com o advogado)")
        if msg.stop_reason == "max_tokens":
            raise IaFalhou("a resposta passou do tamanho máximo e veio cortada")
        texto = next((b.text for b in msg.content if getattr(b, "type", None) == "text"), None)
        if texto is None:
            raise IaFalhou("a resposta não trouxe texto")
        try:
            dados = json.loads(texto)
        except ValueError as e:
            raise IaFalhou("a resposta não é um JSON válido") from e
        uso = getattr(msg, "usage", None)
        return RespostaIA(dados, getattr(msg, "model", None) or self.modelo,
                          getattr(uso, "input_tokens", None), getattr(uso, "output_tokens", None))


# ------------------------------------------------------------------ escolha
def _chave_do_env(raiz_local: Path | None) -> str | None:
    if os.environ.get("ANTHROPIC_API_KEY"):
        return os.environ["ANTHROPIC_API_KEY"]
    if raiz_local is not None and (raiz_local / ".env").exists():
        from .mensagens import _ler_env
        return _ler_env(raiz_local / ".env").get("ANTHROPIC_API_KEY") or None
    return None


def escolher(raiz_local: Path | None = None) -> ModeloIA | None:
    """O modelo deste computador, ou None (desligada). Erro de configuração (pediu `claude` sem chave) também vira None
    — a tela explica por `situacao()`."""
    nome = os.environ.get("JURIDICO_IA", "").strip().lower()
    if nome == "desligada":
        return None
    if nome == "gravada":
        return IaGravada()
    chave = _chave_do_env(raiz_local)
    if nome not in ("", "claude"):
        raise ValueError(f"JURIDICO_IA desconhecido: {nome!r} (use claude, gravada ou desligada)")
    if not chave:
        return None
    try:
        return IaClaude(chave=chave)
    except IaIndisponivel:
        return None


def situacao(modelo: ModeloIA | None) -> dict:
    if modelo is None:
        return {"ligada": False, "modo": "desligada",
                "explicacao": "A análise por IA está desligada: falta a chave da API do Claude no .env da pasta local "
                              "(ANTHROPIC_API_KEY) e o SDK (requirements-ia.txt)."}
    if modelo.nome == "gravada":
        return {"ligada": True, "modo": "gravada",
                "explicacao": "Demonstração: a análise usa a resposta já gravada para a área do caso (sem custo)."}
    return {"ligada": True, "modo": "claude", "explicacao": f"Análise pelo Claude ({MODELO_CLAUDE})."}
