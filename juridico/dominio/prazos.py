"""Módulo 5 (sessão 13): contagem de prazos processuais — puro (sem rede, sem banco, sem relógio).

Decisões do usuário (08/12/2026), respondendo ao plano `docs/modulos/05-prazos-calculos.md`:
- entram TODAS as contagens: CPC, Juizados Especiais Cíveis, CLT e CPP;
- a data de partida é "aquela que os advogados usam": a disponibilização no Diário eletrônico (padrão da tela), a
  intimação pelo sistema do tribunal ou o ato em data certa;
- a suspensão de 20/12 a 20/01 é aplicada SEMPRE e nem o administrador nem o advogado a desligam. Só as exceções
  que a própria lei traz (CPP, art. 798-A: réu preso, Lei Maria da Penha, medida urgente) a afastam, e ficam na memória.
Regra 7 de `docs/regras_do_agente.md`: dias úteis no CPC, corridos no CPP, feriados nacionais da BrasilAPI, o que falte
vira ALERTA, sempre com a memória de cálculo. Quem confere é o advogado (a memória mostra cada dia e o porquê).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta

DIAS_MAX = 365          # prazo processual em dias acima disso é erro de digitação
DIAS_SEMANA = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
DIAS_URGENTE = 5        # regra 9: prazo em menos de 5 dias úteis = urgente


class ErroPrazo(ValueError):
    pass


@dataclass(frozen=True)
class Rito:
    codigo: str
    nome: str
    dias_uteis: bool
    base: str           # a regra da contagem
    suspensao: str      # a regra da suspensão de 20/12 a 20/01


RITOS: dict[str, Rito] = {r.codigo: r for r in (
    Rito("cpc", "Processo civil (CPC)", True,
         "CPC, art. 219 (só dias úteis) e art. 224 (exclui o dia do começo e inclui o do vencimento)", "CPC, art. 220"),
    Rito("juizado", "Juizado Especial Cível", True, "Lei 9.099/1995, art. 12-A (só dias úteis)",
         "CPC, art. 220, aplicado aos Juizados (Resolução CNJ 244/2016)"),
    Rito("clt", "Processo do trabalho (CLT)", True,
         "CLT, art. 775 (dias úteis; exclui o dia do começo e inclui o do vencimento)", "CLT, art. 775-A"),
    Rito("cpp", "Processo penal (CPP)", False,
         "CPP, art. 798 (dias corridos; § 1º exclui o dia do começo; § 3º o vencimento em dia sem expediente passa "
         "para o dia útil seguinte) e Súmula 310 do STF (a contagem começa em dia útil)", "CPP, art. 798-A"),
)}

EVENTOS = {
    "diario": "Disponibilização no Diário eletrônico (DJe, DEJT ou DJEN)",
    "portal": "Intimação eletrônica pelo sistema do tribunal (PJe, eproc…)",
    "ato": "Intimação ou ciência em data certa (pessoal, em audiência, juntada do mandado ou do AR aos autos)",
}
EXCECOES_CPP = {
    "reu_preso": "réu preso, no processo ligado à prisão (CPP, art. 798-A, I)",
    "maria_da_penha": "procedimento da Lei Maria da Penha (CPP, art. 798-A, II)",
    "urgente": "medida urgente, com despacho fundamentado do juiz (CPP, art. 798-A, III)",
}
ALERTA_FERIADOS = (
    "Só os feriados NACIONAIS (BrasilAPI) estão na conta. Feriado estadual ou municipal, dia sem expediente do "
    "tribunal, ponto facultativo, expediente reduzido ou sistema fora do ar (CPC, art. 224, § 1º) e, na Justiça "
    "Federal, os dias da Lei 5.010/1966, art. 62, NÃO estão: confira o calendário do tribunal.")
ALERTA_RECESSO_PLANTAO = (
    "Entre 20/12 e 06/01 muitos tribunais só funcionam em plantão (Resolução CNJ 244/2016): para o prazo que corre "
    "no recesso, confira o expediente do plantão.")


def suspenso(d: date) -> bool:
    """20/12 a 20/01, inclusive (CPC, art. 220; CLT, art. 775-A; CPP, art. 798-A). Fixo: não há opção para desligar."""
    return (d.month == 12 and d.day >= 20) or (d.month == 1 and d.day <= 20)


@dataclass
class Linha:
    data: date
    texto: str
    conta: int | None = None        # o número do dia contado (None = não conta)

    def para_dict(self) -> dict:
        return {"data": self.data.isoformat(), "dia_semana": DIAS_SEMANA[self.data.weekday()], "texto": self.texto,
                "conta": self.conta}


@dataclass
class ResultadoPrazo:
    rito: str
    evento: str
    dias: int
    dias_contados: int
    dia_do_comeco: date
    inicio: date
    vencimento: date
    publicacao: date | None
    memoria: list[Linha] = field(default_factory=list)
    alertas: list[str] = field(default_factory=list)
    bases: list[str] = field(default_factory=list)

    def para_dict(self) -> dict:
        return {"rito": self.rito, "rito_nome": RITOS[self.rito].nome, "evento": self.evento,
                "evento_nome": EVENTOS[self.evento], "dias": self.dias, "dias_contados": self.dias_contados,
                "dia_do_comeco": self.dia_do_comeco.isoformat(), "inicio": self.inicio.isoformat(),
                "vencimento": self.vencimento.isoformat(),
                "vencimento_dia_semana": DIAS_SEMANA[self.vencimento.weekday()],
                "publicacao": self.publicacao.isoformat() if self.publicacao else None,
                "memoria": [x.para_dict() for x in self.memoria], "alertas": self.alertas, "bases": self.bases}


class Calendario:
    """Dia útil = de segunda a sexta, fora dos feriados nacionais recebidos. `feriado(d)` devolve o nome ou None."""

    def __init__(self, feriado: Callable[[date], str | None]):
        self.feriado = feriado

    def sem_expediente(self, d: date) -> str | None:
        if d.weekday() == 5:
            return "sábado"
        if d.weekday() == 6:
            return "domingo"
        nome = self.feriado(d)
        return f"feriado nacional: {nome}" if nome else None

    def util(self, d: date) -> bool:
        return self.sem_expediente(d) is None

    def proximo_util(self, d: date) -> date:
        """O primeiro dia útil DEPOIS de `d`."""
        d += timedelta(days=1)
        while not self.util(d):
            d += timedelta(days=1)
        return d

    def uteis_entre(self, de: date, ate: date) -> int:
        """Dias úteis em (de, ate] — para a urgência (regra 9)."""
        n, d = 0, de
        while d < ate:
            d += timedelta(days=1)
            n += self.util(d)
        return n


def _comeco(cal: Calendario, evento: str, data_evento: date, data_ciencia: date | None,
            memoria: list[Linha], alertas: list[str], bases: list[str]) -> tuple[date, date | None]:
    """O dia do começo (a intimação, que não conta) e a data da publicação, quando o evento é o Diário."""
    if evento == "diario":
        pub = cal.proximo_util(data_evento)
        memoria.append(Linha(data_evento, "disponibilização no Diário eletrônico"))
        memoria.append(Linha(pub, "publicação = o primeiro dia útil depois da disponibilização (intimação)"))
        bases.append("Lei 11.419/2006, art. 4º, §§ 3º e 4º, e CPC, art. 224, §§ 2º e 3º (publicação no dia útil "
                     "seguinte à disponibilização; o prazo começa no dia útil seguinte à publicação)")
        return pub, pub
    if evento == "portal":
        memoria.append(Linha(data_evento, "intimação enviada pelo sistema do tribunal"))
        limite = data_evento + timedelta(days=10)
        bases.append("Lei 11.419/2006, art. 5º, §§ 1º a 3º (intimação no dia da consulta; sem consulta em 10 dias "
                     "corridos, no fim desse prazo)")
        if data_ciencia is not None:
            if data_ciencia < data_evento:
                raise ErroPrazo("a ciência não pode ser antes do envio da intimação")
            if data_ciencia <= limite:
                d = data_ciencia if cal.util(data_ciencia) else cal.proximo_util(data_ciencia)
                texto = "ciência pelo sistema (consulta)"
                if d != data_ciencia:
                    texto += f"; a consulta foi em dia sem expediente ({cal.sem_expediente(data_ciencia)}), então " \
                             "vale o primeiro dia útil seguinte (art. 5º, § 2º)"
                memoria.append(Linha(d, texto))
                return d, None
            alertas.append("A ciência informada é depois dos 10 dias corridos do envio: vale a intimação automática "
                           "no 10º dia (Lei 11.419/2006, art. 5º, § 3º).")
        d = limite
        texto = "intimação automática: 10 dias corridos depois do envio, sem consulta"
        if not cal.util(d):
            texto += f"; o 10º dia caiu em dia sem expediente ({cal.sem_expediente(d)}), então vale o dia útil seguinte"
            d = cal.proximo_util(d)
            alertas.append("O 10º dia da intimação automática caiu em dia sem expediente: a calculadora levou a "
                           "intimação para o dia útil seguinte (entendimento do STJ). Confira no tribunal.")
        memoria.append(Linha(d, texto))
        return d, None
    if evento == "ato":
        memoria.append(Linha(data_evento, "intimação ou ciência em data certa (dia do começo, não conta)"))
        bases.append("CPC, art. 231 (o dia do começo de cada forma de intimação)")
        return data_evento, None
    raise ErroPrazo("evento desconhecido")


def calcular(rito: str, evento: str, data_evento: date, dias: int, calendario: Calendario, *,
             data_ciencia: date | None = None, em_dobro: bool = False, excecao_cpp: str | None = None) -> ResultadoPrazo:
    if rito not in RITOS:
        raise ErroPrazo("rito desconhecido: use cpc, juizado, clt ou cpp")
    if evento not in EVENTOS:
        raise ErroPrazo("evento desconhecido: use diario, portal ou ato")
    if not 1 <= dias <= DIAS_MAX:
        raise ErroPrazo(f"o prazo vai de 1 a {DIAS_MAX} dias")
    if excecao_cpp is not None and (rito != "cpp" or excecao_cpp not in EXCECOES_CPP):
        raise ErroPrazo("as exceções do art. 798-A só existem no processo penal (réu preso, Maria da Penha, urgente)")
    r = RITOS[rito]
    memoria: list[Linha] = []
    alertas: list[str] = [ALERTA_FERIADOS]
    bases: list[str] = [r.base]
    comeco, publicacao = _comeco(calendario, evento, data_evento, data_ciencia, memoria, alertas, bases)
    n = dias * 2 if em_dobro else dias
    if em_dobro:
        alertas.append(f"Prazo em DOBRO ({dias} → {n} dias): confirme a hipótese (CPC, arts. 180, 183, 186 e 229; "
                       "no processo eletrônico, o art. 229 não dobra).")
    corre_no_recesso = excecao_cpp is not None
    if corre_no_recesso:
        bases.append(f"Suspensão de 20/12 a 20/01 NÃO se aplica: {EXCECOES_CPP[excecao_cpp]}")
    else:
        bases.append(f"Suspensão dos prazos de 20/12 a 20/01 ({r.suspensao}), sempre aplicada")

    contados, d, inicio = 0, comeco, None
    while contados < n:
        d += timedelta(days=1)
        motivo = None
        if suspenso(d) and not corre_no_recesso:
            motivo = f"prazo suspenso de 20/12 a 20/01 ({r.suspensao})"
        elif r.dias_uteis:
            motivo = calendario.sem_expediente(d)
        elif inicio is None and not calendario.util(d):     # CPP: o primeiro dia contado é dia útil (Súmula 310)
            motivo = f"{calendario.sem_expediente(d)}: no CPP a contagem só começa em dia útil (Súmula 310 do STF)"
        if motivo:
            memoria.append(Linha(d, f"não conta: {motivo}"))
            continue
        contados += 1
        inicio = inicio or d
        memoria.append(Linha(d, f"dia {contados}", conta=contados))
    vencimento = d
    if not r.dias_uteis and not calendario.util(vencimento):
        motivo = calendario.sem_expediente(vencimento)
        vencimento = calendario.proximo_util(vencimento)
        while suspenso(vencimento) and not corre_no_recesso:
            vencimento = calendario.proximo_util(vencimento)
        memoria.append(Linha(vencimento, f"vencimento prorrogado: o último dia caiu em {motivo} (CPP, art. 798, § 3º)"))
    if corre_no_recesso and any(suspenso(x.data) for x in memoria if x.conta):
        alertas.append(ALERTA_RECESSO_PLANTAO)
    assert inicio is not None
    return ResultadoPrazo(rito, evento, dias, n, comeco, inicio, vencimento, publicacao, memoria, alertas, bases)


def situacao(resultado: ResultadoPrazo, hoje: date, calendario: Calendario) -> dict:
    """Regra 9: menos de 5 dias úteis até o vencimento = urgente. Vencido também aparece (nunca some)."""
    if resultado.vencimento < hoje:
        return {"situacao": "vencido", "dias_uteis_restantes": 0}
    restantes = calendario.uteis_entre(hoje, resultado.vencimento)
    return {"situacao": "urgente" if restantes < DIAS_URGENTE else "no_prazo", "dias_uteis_restantes": restantes}
