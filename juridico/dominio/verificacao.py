"""Verificador das afirmações da IA (regras 3, 4 e 5 de `docs/regras_do_agente.md`), em código, sem IA. Sessão 10.

A IA pode ESCREVER "verificada" no JSON, mas quem decide é este verificador:
- sem `fonte_id` ou sem `artigo`                       → pendente ("sem fonte");
- `fonte_id` que não existe em `docs/fontes.json`       → pendente ("fonte fora do catálogo": a regra 5 manda não inventar);
- fonte do catálogo ainda não conferida (`pendente` lá) → pendente ("fonte do catálogo ainda não conferida");
- só vira "verificada" com uma conferência por ferramenta registrada (MCP "leis", base local, DataJud) ou pelo advogado.
  Sessão 14: o MCP "leis" confere a afirmação de lei (`infra/leis.py`): o artigo existe, a fonte não o dá como revogado e
  o `trecho_citado` está, palavra por palavra, no texto (regra 4). Quando a conferência tenta e não confirma, o motivo
  dela vai junto (`motivos`).
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Afirmacao:
    codigo: str
    texto: str
    fonte_id: str | None
    artigo: str | None
    trecho_citado: str | None
    verificacao: str          # sempre a do VERIFICADOR, nunca a que a IA escreveu
    motivo: str | None


def verificar(resposta: dict, fontes: dict[str, dict], conferidas: dict[str, str] | None = None,
              motivos: dict[str, str] | None = None) -> list[Afirmacao]:
    """`fontes`: id -> entrada de docs/fontes.json. `conferidas`: código da afirmação -> quem conferiu (ferramenta).
    `motivos`: código -> por que a ferramenta não confirmou (vai para o advogado no lugar do motivo genérico)."""
    conferidas, motivos = conferidas or {}, motivos or {}
    saida = []
    for x in resposta.get("afirmacoes") or []:
        dado = str(x.get("id") or "").strip()
        codigo = dado or f"A{len(saida) + 1}"        # código inventado aqui nunca casa com uma conferência
        fonte, artigo = (x.get("fonte_id") or None), (x.get("artigo") or None)
        if not fonte or not artigo:
            estado, motivo = "pendente", "sem fonte ou sem artigo"
        elif fonte not in fontes:
            estado, motivo = "pendente", "fonte fora do catálogo"
        elif dado and codigo in conferidas:
            estado, motivo = "verificada", None
        elif dado and codigo in motivos:
            estado, motivo = "pendente", motivos[codigo]
        elif ((fontes[fonte].get("verificacao") or {}).get("status") or "pendente") != "verificada":
            estado, motivo = "pendente", "fonte do catálogo ainda não conferida"
        else:
            estado, motivo = "pendente", "artigo ainda não conferido por ferramenta"
        saida.append(Afirmacao(codigo, str(x.get("texto") or ""), fonte, artigo, x.get("trecho_citado") or None,
                               estado, motivo))
    return saida


def pendentes(afirmacoes: list[Afirmacao]) -> int:
    return sum(1 for a in afirmacoes if a.verificacao != "verificada")
