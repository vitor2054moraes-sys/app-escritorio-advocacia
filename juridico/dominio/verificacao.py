"""Verificador das afirmações da IA (regras 3, 4 e 5 de `docs/regras_do_agente.md`), em código, sem IA. Sessão 10.

A IA pode ESCREVER "verificada" no JSON, mas quem decide é este verificador:
- sem `fonte_id` ou sem `artigo`                       → pendente ("sem fonte");
- `fonte_id` que não existe em `docs/fontes.json`       → pendente ("fonte fora do catálogo": a regra 5 manda não inventar);
- fonte do catálogo ainda não conferida (`pendente` lá) → pendente ("fonte do catálogo ainda não conferida");
- só vira "verificada" com uma conferência por ferramenta registrada (MCP "leis", base local, DataJud) ou pelo advogado.
  Neste módulo mínimo nenhuma ferramenta roda ainda: tudo sai pendente e o caso vai para "Pendente", como o fluxo manda.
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


def verificar(resposta: dict, fontes: dict[str, dict], conferidas: dict[str, str] | None = None) -> list[Afirmacao]:
    """`fontes`: id -> entrada de docs/fontes.json. `conferidas`: código da afirmação -> quem conferiu (ferramenta)."""
    conferidas = conferidas or {}
    saida = []
    for x in resposta.get("afirmacoes") or []:
        codigo = str(x.get("id") or "").strip() or f"A{len(saida) + 1}"
        fonte, artigo = (x.get("fonte_id") or None), (x.get("artigo") or None)
        if not fonte or not artigo:
            estado, motivo = "pendente", "sem fonte ou sem artigo"
        elif fonte not in fontes:
            estado, motivo = "pendente", "fonte fora do catálogo"
        elif codigo in conferidas:
            estado, motivo = "verificada", None
        elif ((fontes[fonte].get("verificacao") or {}).get("status") or "pendente") != "verificada":
            estado, motivo = "pendente", "fonte do catálogo ainda não conferida"
        else:
            estado, motivo = "pendente", "artigo ainda não conferido por ferramenta"
        saida.append(Afirmacao(codigo, str(x.get("texto") or ""), fonte, artigo, x.get("trecho_citado") or None,
                               estado, motivo))
    return saida


def pendentes(afirmacoes: list[Afirmacao]) -> int:
    return sum(1 for a in afirmacoes if a.verificacao != "verificada")
