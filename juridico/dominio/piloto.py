"""Medidas do piloto (sessão 25, 21/12/2026): contas sobre linhas simples, sem banco e sem dado pessoal.

O piloto (docs/piloto.md) responde a duas perguntas do escritório: o sistema economiza tempo? Evita erro? Os números
saem do que o banco JÁ grava (nada novo é registrado só para medir):
- quanto durou cada etapa do caso, pelo `historico_status` (a primeira passagem do caso por ela);
- quantas afirmações da IA uma ferramenta conferiu, quantas o advogado conferiu à mão e quantas divergiram;
- o que o advogado decidiu na revisão e se editou a resposta;
- quantos tokens cada análise gastou.

Custo em dinheiro só com o preço informado por quem roda: aqui não se supõe preço. E o banco guarda só os tokens de
entrada FORA do cache (`input_tokens` da API; a parte fixa do pedido vai com cache de prompt), então a conta com tokens
fica ABAIXO do real. O custo exato do piloto é o do painel de uso da Anthropic, com uma chave só para o piloto.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from statistics import median

FERRAMENTAS = ("mcp_leis", "base_advocacia_aberta", "datajud")   # `afirmacoes.verificada_por` que não é o advogado
DECISOES = ("aprovar", "corrigir", "recusar")


@dataclass(frozen=True)
class Etapa:
    codigo: str
    nome: str
    inicio: tuple[str, ...]   # status em que a etapa começa; vazio = a criação do caso
    fim: tuple[str, ...]


ETAPAS = (
    Etapa("ia", "Análise pela IA", ("em_analise",), ("analise_concluida", "pendente")),
    Etapa("espera", "Da análise pronta até o advogado abrir a revisão", ("analise_concluida", "pendente"),
          ("em_revisao",)),
    Etapa("revisao", "Revisão do advogado", ("em_revisao",), ("aprovado", "correcao_solicitada", "recusado")),
    Etapa("envio", "Da aprovação ao envio ao cliente", ("aprovado",), ("enviado_cliente",)),
    Etapa("total", "Da criação do caso ao envio ao cliente", (), ("enviado_cliente",)),
)


def _hora(s: str) -> datetime:
    """O formato de data de todo o banco: '2026-11-27T21:00:00Z' (infra/relogio.iso)."""
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _minutos(de: str, ate: str) -> float:
    return (_hora(ate) - _hora(de)).total_seconds() / 60


def _por_caso(historico: list[dict]) -> dict[str, list[dict]]:
    saida: dict[str, list[dict]] = {}
    for h in sorted(historico, key=lambda x: (x["caso_id"], x["ordem"])):
        saida.setdefault(h["caso_id"], []).append(h)
    return saida


def duracoes(casos: dict[str, str], historico: list[dict]) -> dict[str, list[float]]:
    """`casos`: id -> criado_em. `historico`: linhas com caso_id, ordem, para e em. Por etapa, a duração em minutos em
    cada caso que a completou: da PRIMEIRA entrada num status de início até a primeira entrada, depois dela, num status
    de fim. Caso que voltou para correção conta só a primeira rodada aqui; as voltas saem em `rodadas`."""
    linhas_de = _por_caso(historico)
    saida: dict[str, list[float]] = {e.codigo: [] for e in ETAPAS}
    for cid, criado in casos.items():
        linhas = linhas_de.get(cid, [])
        for e in ETAPAS:
            if e.inicio:
                i = next((k for k, h in enumerate(linhas) if h["para"] in e.inicio), None)
                if i is None:
                    continue
                desde, resto = linhas[i]["em"], linhas[i + 1:]
            else:
                desde, resto = criado, linhas
            ate = next((h["em"] for h in resto if h["para"] in e.fim), None)
            if ate is not None:
                saida[e.codigo].append(_minutos(desde, ate))
    return saida


def tempos(d: dict[str, list[float]]) -> list[dict]:
    return [{"etapa": e.codigo, "nome": e.nome, "casos": len(v),
             "mediana_min": median(v) if v else None, "min": min(v) if v else None, "max": max(v) if v else None}
            for e in ETAPAS for v in [d[e.codigo]]]


def rodadas(historico: list[dict]) -> dict:
    """Quantos casos entraram em análise e quantos voltaram para uma análise nova (depois de uma correção)."""
    vezes = [sum(1 for h in linhas if h["para"] == "em_analise") for linhas in _por_caso(historico).values()]
    return {"casos_com_analise": sum(1 for n in vezes if n >= 1), "com_nova_analise": sum(1 for n in vezes if n >= 2)}


def afirmacoes(linhas: list[dict]) -> dict:
    """`linhas`: verificacao e verificada_por de cada afirmação (o texto não entra)."""
    def conta(f) -> int:
        return sum(1 for x in linhas if f(x))
    return {"total": len(linhas),
            "ferramenta": conta(lambda x: x["verificacao"] == "verificada" and x["verificada_por"] in FERRAMENTAS),
            "advogado": conta(lambda x: x["verificacao"] == "verificada" and x["verificada_por"] == "advogado"),
            "divergentes": conta(lambda x: x["verificacao"] == "divergente"),
            "pendentes": conta(lambda x: x["verificacao"] == "pendente")}


def revisoes(linhas: list[dict]) -> dict:
    """`linhas`: decisao e editada (se o advogado mudou o JSON; o comentário e o JSON não entram)."""
    saida = {d: sum(1 for x in linhas if x["decisao"] == d) for d in DECISOES}
    saida["total"] = len(linhas)
    saida["editadas"] = sum(1 for x in linhas if x["editada"])
    return saida


def _serie(valores: list[int]) -> dict:
    return {"analises": len(valores), "soma": sum(valores), "mediana": median(valores) if valores else None}


def analises(linhas: list[dict], preco_entrada: float | None = None, preco_saida: float | None = None) -> dict:
    """`linhas`: schema_valido, erro (bool), concluida (bool), modelo, tokens_entrada e tokens_saida de cada análise.
    `preco_*`: US$ por milhão de tokens, informados por quem roda. Sem os dois, não há custo."""
    entrada = [x["tokens_entrada"] for x in linhas if x["tokens_entrada"] is not None]
    saida_t = [x["tokens_saida"] for x in linhas if x["tokens_saida"] is not None]
    custos = None
    if preco_entrada is not None and preco_saida is not None:
        custos = [x["tokens_entrada"] / 1e6 * preco_entrada + x["tokens_saida"] / 1e6 * preco_saida
                  for x in linhas if x["tokens_entrada"] is not None and x["tokens_saida"] is not None]
    return {"total": len(linhas),
            "concluidas": sum(1 for x in linhas if x["concluida"]),
            "schema_valido": sum(1 for x in linhas if x["schema_valido"]),
            "com_erro": sum(1 for x in linhas if x["erro"]),
            "modelos": sorted({x["modelo"] for x in linhas}),
            "tokens_entrada": _serie(entrada), "tokens_saida": _serie(saida_t),
            "custo_total": sum(custos) if custos is not None else None,
            "custo_mediano": (median(custos) if custos else None) if custos is not None else None,
            "custo_analises": len(custos) if custos is not None else 0}
