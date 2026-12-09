"""Módulo 5 (sessão 13): correção monetária e juros por série oficial do Banco Central — puro (as séries chegam prontas).

Decisão do usuário (08/12/2026): "utilize o mais utilizado" para o índice de cada área e para a regra de antes da Lei
14.905/2024. O que está aqui, por regime (o padrão sai da área do caso; o advogado pode escolher outro da lista):
- **cível** (consumidor, cível, família, empresarial, imobiliário…), sem índice no contrato ou na decisão:
  - até 08/2024: INPC + juros de 1% ao mês (CC, art. 406, com o CTN, art. 161, § 1º) — o padrão das tabelas
    práticas dos tribunais estaduais; antes de 2003, 0,5% ao mês (CC de 1916, art. 1.062);
  - desde 09/2024: IPCA + juros pela taxa legal = Selic − IPCA, e zero quando der negativo (CC, art. 389, parágrafo
    único, e art. 406, §§ 1º e 3º, com a Lei 14.905/2024);
- **trabalhista** (ADC 58 do STF e a Lei 14.905/2024, como o TST aplica): antes do ajuizamento IPCA-E + juros pela
  TR (Lei 8.177/1991, art. 39); do ajuizamento a 08/2024 só a Selic; desde 09/2024 IPCA + taxa legal;
- **Fazenda Pública** (previdenciário e administrativo): Selic uma única vez, desde 12/2021 (EC 113/2021, art. 3º);
- **tributário**: Selic (Lei 9.250/1995, art. 39, § 4º), desde 01/1996.
Convenções (as das tabelas dos tribunais): meses cheios, do mês da data inicial ao mês ANTERIOR ao da data final, sem
pro rata die; juros simples sobre o valor corrigido; mês com deflação entra, mas o valor não fica abaixo do original.
Regra 8 de `docs/regras_do_agente.md`: só série oficial (SGS), sempre com a memória.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

Mes = tuple[int, int]

SERIES = {"ipca": 433, "inpc": 188, "selic": 4390, "ipca_e": 10764, "tr": 7811}
NOMES_SERIE = {"ipca": "IPCA", "inpc": "INPC", "selic": "Selic acumulada no mês", "ipca_e": "IPCA-E",
               "tr": "TR (mensal)"}
REGIMES = {
    "civel": "Cível — Código Civil, com a Lei 14.905/2024",
    "trabalhista": "Trabalhista — ADC 58 do STF e Lei 14.905/2024 (como o TST aplica)",
    "fazenda": "Fazenda Pública — Selic uma única vez (EC 113/2021)",
    "tributario": "Tributário — Selic (Lei 9.250/1995)",
}
REGIME_DA_AREA = {"trabalhista": "trabalhista", "previdenciario": "fazenda", "administrativo": "fazenda",
                  "tributario": "tributario"}
LEI_14905: Mes = (2024, 9)         # a lei vale desde 30/08/2024: agosto inteiro fica na regra antiga
CC_2002: Mes = (2003, 1)
EC_113: Mes = (2021, 12)
LEI_9250: Mes = (1996, 1)
PLANO_REAL = date(1994, 7, 1)
VALOR_MAX = Decimal("1000000000000")
CENTAVO = Decimal("0.01")


class ErroCorrecao(ValueError):
    pass


def regime_da_area(area: str | None) -> str:
    return REGIME_DA_AREA.get(area or "", "civel")


def mes(d: date) -> Mes:
    return d.year, d.month


def meses(de: date, ate: date) -> list[Mes]:
    """Do mês de `de` ao mês ANTERIOR ao de `ate` (a convenção das tabelas: o índice do mês final ainda não saiu)."""
    y, m = mes(de)
    fim = mes(ate)
    lista = []
    while (y, m) < fim:
        lista.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return lista


def rotulo(m: Mes) -> str:
    return f"{m[1]:02d}/{m[0]}"


@dataclass(frozen=True)
class Regra:
    correcao: str | None      # chave de SERIES (None = sem correção à parte)
    juros: str                # "1%", "0,5%", "taxa_legal", "tr", "selic"
    texto: str


def regra(regime: str, m: Mes, ajuizamento: Mes | None) -> Regra:
    if regime == "civel":
        if m >= LEI_14905:
            return Regra("ipca", "taxa_legal", "IPCA + taxa legal (Selic − IPCA, mínimo zero) — Lei 14.905/2024")
        if m >= CC_2002:
            return Regra("inpc", "1%", "INPC + juros de 1% ao mês (CC, art. 406; CTN, art. 161, § 1º)")
        return Regra("inpc", "0,5%", "INPC + juros de 0,5% ao mês (CC de 1916, art. 1.062)")
    if regime == "trabalhista":
        if ajuizamento is None:
            raise ErroCorrecao("no regime trabalhista, informe a data do ajuizamento (muda a regra)")
        if m >= LEI_14905:
            return Regra("ipca", "taxa_legal", "IPCA + taxa legal (Selic − IPCA, mínimo zero) — Lei 14.905/2024")
        if m >= ajuizamento:
            return Regra(None, "selic", "Selic: correção e juros juntos, desde o ajuizamento (ADC 58 do STF)")
        return Regra("ipca_e", "tr", "IPCA-E + juros pela TR, antes do ajuizamento (ADC 58; Lei 8.177/1991, art. 39)")
    if regime == "fazenda":
        if m < EC_113:
            raise ErroCorrecao("contra a Fazenda Pública, antes de 12/2021 valem os Temas 810 do STF e 905 do STJ, que "
                               "esta versão não calcula: comece em 12/2021 ou faça essa parte à mão")
        return Regra(None, "selic", "Selic uma única vez: correção e juros juntos (EC 113/2021, art. 3º)")
    if regime == "tributario":
        if m < LEI_9250:
            raise ErroCorrecao("a Selic nos tributos federais vale desde 01/1996 (Lei 9.250/1995)")
        return Regra(None, "selic", "Selic: correção e juros juntos (Lei 9.250/1995, art. 39, § 4º)")
    raise ErroCorrecao("regime desconhecido: use " + ", ".join(REGIMES))


def series_necessarias(regime: str, de: date, ate: date, ajuizamento: date | None) -> set[str]:
    aj = mes(ajuizamento) if ajuizamento else None
    usadas: set[str] = set()
    for m in meses(de, ate):
        r = regra(regime, m, aj)
        if r.correcao:
            usadas.add(r.correcao)
        if r.juros in ("taxa_legal", "selic"):
            usadas.add("selic")
        if r.juros == "taxa_legal":
            usadas.add("ipca")
        if r.juros == "tr":
            usadas.add("tr")
    return usadas


def _pct(x: Decimal) -> str:
    return f"{x.quantize(Decimal('0.0001'), ROUND_HALF_UP)}".replace(".", ",")


def _dinheiro(x: Decimal) -> str:
    return f"{x.quantize(CENTAVO, ROUND_HALF_UP)}"


def calcular(valor: Decimal, data_inicial: date, data_final: date, regime: str,
             series: dict[str, dict[Mes, Decimal]], *, data_juros: date | None = None,
             data_ajuizamento: date | None = None) -> dict:
    """`series[chave][(ano, mes)]` = variação do mês em %. Falta de mês publicado = erro que diz até quando dá."""
    if regime not in REGIMES:
        raise ErroCorrecao("regime desconhecido: use " + ", ".join(REGIMES))
    if not Decimal("0") < valor <= VALOR_MAX:
        raise ErroCorrecao("valor inválido")
    if data_inicial < PLANO_REAL:
        raise ErroCorrecao("antes de 01/07/1994 (Plano Real) a conta pede conversão de moeda: não é feita aqui")
    if data_final <= data_inicial:
        raise ErroCorrecao("a data final tem de ser depois da data inicial")
    data_juros = data_juros or data_inicial
    if data_juros < data_inicial or data_juros > data_final:
        raise ErroCorrecao("o início dos juros fica entre a data inicial e a final")
    aj = mes(data_ajuizamento) if data_ajuizamento else None
    lista = meses(data_inicial, data_final)
    precisa = series_necessarias(regime, data_inicial, data_final, data_ajuizamento)
    for chave in sorted(precisa):
        faltam = [m for m in lista if m in _usados(chave, regime, lista, aj) and m not in series.get(chave, {})]
        if faltam:
            ultimo = max(series.get(chave, {}) or [None], key=lambda x: x or (0, 0))
            ate = f"; o último publicado é {rotulo(ultimo)}" if ultimo else ""
            raise ErroCorrecao(f"a série {NOMES_SERIE[chave]} (SGS {SERIES[chave]}) não tem o mês {rotulo(faltam[0])}"
                               f"{ate}. Escolha uma data final até o mês seguinte ao último publicado.")

    fator, juros_pct = Decimal(1), Decimal(0)
    houve_deflacao = False
    linhas = []
    inicio_juros = mes(data_juros)
    for m in lista:
        r = regra(regime, m, aj)
        c = series[r.correcao][m] if r.correcao else None
        if c is not None:
            fator *= 1 + c / 100
            houve_deflacao |= c < 0
        conta_juros = r.juros == "selic" or m >= inicio_juros
        j = Decimal(0)
        if conta_juros:
            if r.juros == "1%":
                j = Decimal(1)
            elif r.juros == "0,5%":
                j = Decimal("0.5")
            elif r.juros == "selic":
                j = series["selic"][m]
            elif r.juros == "tr":
                j = series["tr"][m]
            elif r.juros == "taxa_legal":
                j = max(Decimal(0), series["selic"][m] - series["ipca"][m])
        juros_pct += j
        linhas.append({"mes": rotulo(m), "regra": r.texto,
                       "correcao": f"{NOMES_SERIE[r.correcao]} {_pct(c)}%" if r.correcao else "—",
                       "juros_mes": f"{_pct(j)}%" if conta_juros else "— (antes do início dos juros)",
                       "fator_acumulado": f"{fator.quantize(Decimal('0.00000001'), ROUND_HALF_UP)}".replace(".", ","),
                       "juros_acumulados": f"{_pct(juros_pct)}%"})
    corrigido = valor * fator
    preservado = corrigido < valor
    corrigido = max(corrigido, valor)
    juros = corrigido * juros_pct / 100
    total = corrigido + juros

    alertas = ["Conta para quando o contrato ou a decisão NÃO fixam índice e juros: se fixam, vale o que está lá "
               "(CC, art. 389, parágrafo único).",
               "Meses cheios, do mês da data inicial ao mês anterior ao da data final, sem pro rata die, e juros "
               "simples sobre o valor corrigido (como as tabelas práticas dos tribunais)."]
    if regime == "civel" and lista and lista[0] < LEI_14905:
        alertas.append("Antes de 30/08/2024 a conta usa INPC + 1% ao mês, a regra mais usada nas tabelas dos "
                       "tribunais estaduais. A Corte Especial do STJ decidiu em 2024 que os juros legais desse período "
                       "eram a Selic (sem correção à parte): confira o que diz a decisão do caso. Agosto de 2024 fica "
                       "inteiro na regra antiga.")
    if regime == "trabalhista":
        alertas.append("Confira no PJe-Calc, o cálculo oficial da Justiça do Trabalho. O mês do ajuizamento entra "
                       "inteiro na fase judicial.")
    if regime in ("fazenda", "tributario") and data_juros != data_inicial:
        alertas.append("Na Selic, correção e juros andam juntos desde a data inicial: o início dos juros informado "
                       "não muda a conta.")
    if houve_deflacao:
        alertas.append("Mês com índice negativo (deflação) entra na conta" + (
            ", e o valor corrigido ficou no ORIGINAL: a deflação não reduz o valor nominal (entendimento do STJ)."
            if preservado else "; o valor corrigido não fica abaixo do original (entendimento do STJ)."))
    usadas = sorted(precisa)
    return {
        "regime": regime, "regime_nome": REGIMES[regime],
        "valor": _dinheiro(valor), "data_inicial": data_inicial.isoformat(), "data_final": data_final.isoformat(),
        "data_juros": data_juros.isoformat(),
        "data_ajuizamento": data_ajuizamento.isoformat() if data_ajuizamento else None,
        "meses": len(lista),
        "fator": f"{fator.quantize(Decimal('0.00000001'), ROUND_HALF_UP)}".replace(".", ","),
        "valor_corrigido": _dinheiro(corrigido), "juros_percentual": _pct(juros_pct) + "%",
        "juros": _dinheiro(juros), "total": _dinheiro(total),
        "series": [{"nome": NOMES_SERIE[s], "codigo_sgs": SERIES[s]} for s in usadas],
        "memoria": linhas, "alertas": alertas,
    }


def _usados(chave: str, regime: str, lista: list[Mes], aj: Mes | None) -> set[Mes]:
    """Os meses em que a série `chave` entra na conta."""
    out = set()
    for m in lista:
        r = regra(regime, m, aj)
        if r.correcao == chave or (chave == "selic" and r.juros in ("taxa_legal", "selic")) or \
                (chave == "ipca" and r.juros == "taxa_legal") or (chave == "tr" and r.juros == "tr"):
            out.add(m)
    return out
