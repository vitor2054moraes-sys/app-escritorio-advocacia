"""Medidas do piloto (sessão 25, 21/12/2026): lê do banco só o que não é dado pessoal e entrega as contas de
`dominio/piloto`. Roteiro do piloto em docs/piloto.md; linha de comando `python -m juridico piloto`.

Colunas lidas: ids, datas, status e área do caso; a verificação de cada afirmação (sem o texto); a decisão de cada
revisão (sem o comentário nem o JSON: só SE houve edição); modelo, erro (só se houve) e tokens de cada análise.
Nenhum nome, relato, documento, afirmação, comentário ou mensagem sai daqui.
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import select

from ..dominio import piloto as dp
from ..infra.banco import Banco

EXEMPLOS = ("incluir", "excluir", "so")   # os exemplos apagáveis do site real (`dados_exemplo`, sessão 08)


class Piloto:
    def __init__(self, banco: Banco):
        self.banco = banco

    def medir(self, exemplos: str = "incluir", desde: str | None = None, area: str | None = None,
              preco_entrada: float | None = None, preco_saida: float | None = None) -> dict:
        if exemplos not in EXEMPLOS:
            raise ValueError(f"exemplos: use {', '.join(EXEMPLOS)}")
        if desde is not None:
            date.fromisoformat(desde)          # AAAA-MM-DD; outra coisa é erro, não filtro vazio
        b = self.banco
        t_ca, t_h, t_an, t_af, t_rv, t_ex = (b.t(n) for n in ("casos", "historico_status", "analises", "afirmacoes",
                                                              "revisoes", "dados_exemplo"))
        with b.leitura() as c:
            de_exemplo = {r.id for r in c.execute(select(t_ex.c.id).where(t_ex.c.tabela == "casos"))}
            q = select(t_ca.c.id, t_ca.c.criado_em)
            if desde is not None:
                q = q.where(t_ca.c.criado_em >= f"{desde}T00:00:00Z")    # a data ISO do banco é ordenável como texto
            if area is not None:
                q = q.where(t_ca.c.area_codigo == area)
            casos = {r.id: r.criado_em for r in c.execute(q)
                     if exemplos == "incluir" or (r.id in de_exemplo) == (exemplos == "so")}
            ids = list(casos)
            hist = [dict(r._mapping) for r in c.execute(
                select(t_h.c.caso_id, t_h.c.ordem, t_h.c.para, t_h.c.em).where(t_h.c.caso_id.in_(ids)))]
            ans = [dict(r._mapping) for r in c.execute(
                select(t_an.c.id, t_an.c.modelo, t_an.c.schema_valido, t_an.c.tokens_entrada, t_an.c.tokens_saida,
                       t_an.c.erro.is_not(None).label("erro"), t_an.c.concluida_em.is_not(None).label("concluida"))
                .where(t_an.c.caso_id.in_(ids)))]
            ids_an = [a["id"] for a in ans]
            afs = [dict(r._mapping) for r in c.execute(
                select(t_af.c.verificacao, t_af.c.verificada_por).where(t_af.c.analise_id.in_(ids_an)))]
            rvs = [dict(r._mapping) for r in c.execute(
                select(t_rv.c.decisao, t_rv.c.json_editado.is_not(None).label("editada"))
                .where(t_rv.c.analise_id.in_(ids_an)))]
        return {"filtro": {"exemplos": exemplos, "desde": desde, "area": area},
                "casos": len(casos),
                "tempos": dp.tempos(dp.duracoes(casos, hist)),
                "rodadas": dp.rodadas(hist),
                "afirmacoes": dp.afirmacoes(afs),
                "revisoes": dp.revisoes(rvs),
                "analises": dp.analises(ans, preco_entrada, preco_saida),
                "precos": {"entrada": preco_entrada, "saida": preco_saida}}


# ------------------------------------------------------------------ relatório em texto (Markdown)
def _num(x: float, casas: int = 1) -> str:
    return f"{x:,.{casas}f}".replace(",", "_").replace(".", ",").replace("_", ".")


def _inteiro(n: int) -> str:
    return f"{n:,}".replace(",", ".")


def _duracao(minutos: float | None) -> str:
    if minutos is None:
        return "-"
    if minutos < 120:
        return f"{_num(minutos)} min"
    if minutos < 48 * 60:
        return f"{_num(minutos / 60)} h"
    return f"{_num(minutos / 1440)} dias"


def _pct(parte: int, todo: int) -> str:
    return f"{_num(100 * parte / todo, 0)}%" if todo else "-"


def relatorio(m: dict) -> str:
    """Só números agregados. Sem setas nem símbolos fora do Latin-1: o console do Windows pode não ter UTF-8."""
    f = m["filtro"]
    filtro = [f"exemplos: {f['exemplos']}"] + ([f"desde {f['desde']}"] if f["desde"] else []) \
        + ([f"área {f['area']}"] if f["area"] else [])
    linhas = ["# Medidas do piloto", "", f"Casos medidos: {_inteiro(m['casos'])} ({'; '.join(filtro)}).", "",
              "## Tempo por etapa", "", "| Etapa | Casos | Mediana | Mínimo | Máximo |", "|---|---:|---:|---:|---:|"]
    for t in m["tempos"]:
        linhas.append(f"| {t['nome']} | {t['casos']} | {_duracao(t['mediana_min'])} | {_duracao(t['min'])} | "
                      f"{_duracao(t['max'])} |")
    r = m["rodadas"]
    linhas += ["", f"Casos que entraram em análise: {r['casos_com_analise']}; voltaram para uma análise nova depois de "
               f"uma correção: {r['com_nova_analise']}.", ""]
    a = m["afirmacoes"]
    linhas += ["## Afirmações da IA", "", "| Situação | Quantas | Parte |", "|---|---:|---:|",
               f"| Conferidas por ferramenta (MCP \"leis\", base local, DataJud) | {a['ferramenta']} | "
               f"{_pct(a['ferramenta'], a['total'])} |",
               f"| Conferidas pelo advogado | {a['advogado']} | {_pct(a['advogado'], a['total'])} |",
               f"| Divergentes (a fonte não diz o que a IA afirmou) | {a['divergentes']} | "
               f"{_pct(a['divergentes'], a['total'])} |",
               f"| Ainda pendentes | {a['pendentes']} | {_pct(a['pendentes'], a['total'])} |",
               f"| Total | {a['total']} | |", ""]
    v = m["revisoes"]
    linhas += ["## Revisões do advogado", "",
               f"Revisões: {v['total']}. Aprovar: {v['aprovar']}; corrigir: {v['corrigir']}; recusar: {v['recusar']}. "
               f"Com a resposta editada pelo advogado: {v['editadas']} ({_pct(v['editadas'], v['total'])}).", ""]
    n = m["analises"]
    linhas += ["## Análises e tokens", "",
               f"Análises: {n['total']} (concluídas {n['concluidas']}, no formato certo {n['schema_valido']}, com erro "
               f"{n['com_erro']}). Modelos: {', '.join(n['modelos']) or '-'}."]
    for rotulo, s in (("entrada (fora do cache)", n["tokens_entrada"]), ("saída", n["tokens_saida"])):
        if s["analises"]:
            linhas.append(f"Tokens de {rotulo}: {_inteiro(s['soma'])} em {s['analises']} análises "
                          f"(mediana {_inteiro(round(s['mediana']))}).")
    if n["custo_total"] is not None and not n["custo_analises"]:
        linhas.append("Custo: nenhuma das análises tem tokens gravados (as respostas gravadas da demonstração não têm).")
    elif n["custo_total"] is not None:
        p = m["precos"]
        linhas.append(f"Custo pelos tokens gravados, a US$ {_num(p['entrada'], 2)} e US$ {_num(p['saida'], 2)} por "
                      f"milhão (entrada e saída): US$ {_num(n['custo_total'], 2)} em {n['custo_analises']} análises"
                      + (f", mediana de US$ {_num(n['custo_mediano'], 4)} por análise" if n["custo_mediano"] else "")
                      + ". Fica ABAIXO do real: o banco não guarda os tokens lidos e gravados no cache.")
    else:
        linhas.append("Custo: informe --preco-entrada e --preco-saida (US$ por milhão de tokens). O custo exato do "
                      "piloto é o do painel de uso da Anthropic, com uma chave só para o piloto.")
    return "\n".join(linhas) + "\n"
