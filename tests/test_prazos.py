"""Sessão 13 — módulo 5: a contagem dos prazos (`dominio/prazos.py`), sem rede.

Decisões do usuário (08/12/2026): todas as contagens (CPC, Juizados, CLT, CPP); a data que o advogado usa (a
disponibilização no Diário, a intimação pelo sistema ou o ato); a suspensão de 20/12 a 20/01 SEMPRE aplicada.
Os feriados abaixo são os nacionais da BrasilAPI para 2026 e 2027 (dado público)."""
from datetime import date

import pytest

from juridico.dominio import prazos
from juridico.dominio.prazos import Calendario, ErroPrazo, calcular

FERIADOS = {date.fromisoformat(d): n for d, n in [
    ("2026-01-01", "Confraternização mundial"), ("2026-02-16", "Carnaval"), ("2026-02-17", "Carnaval"),
    ("2026-04-03", "Sexta-feira Santa"), ("2026-04-05", "Páscoa"), ("2026-04-21", "Tiradentes"),
    ("2026-05-01", "Dia do trabalho"), ("2026-06-04", "Corpus Christi"), ("2026-09-07", "Independência do Brasil"),
    ("2026-10-12", "Nossa Senhora Aparecida"), ("2026-11-02", "Finados"), ("2026-11-15", "Proclamação da República"),
    ("2026-11-20", "Dia da consciência negra"), ("2026-12-25", "Natal"),
    ("2027-01-01", "Confraternização mundial"), ("2027-02-08", "Carnaval"), ("2027-02-09", "Carnaval"),
    ("2027-03-26", "Sexta-feira Santa")]}
CAL = Calendario(FERIADOS.get)
D = date.fromisoformat


def test_cpc_pelo_diario_publica_no_dia_util_seguinte_e_comeca_no_outro():
    r = calcular("cpc", "diario", D("2026-03-05"), 15, CAL)           # quinta
    assert r.publicacao == D("2026-03-06") and r.dia_do_comeco == D("2026-03-06")
    assert r.inicio == D("2026-03-09")                                 # segunda (sábado e domingo não contam)
    assert r.vencimento == D("2026-03-27")
    contados = [x for x in r.memoria if x.conta]
    assert len(contados) == 15 and contados[-1].data == r.vencimento
    assert any("não conta: sábado" in x.texto for x in r.memoria)
    assert prazos.ALERTA_FERIADOS in r.alertas                         # regra 7: estadual e municipal viram alerta
    assert any("Lei 11.419/2006, art. 4º" in b for b in r.bases)


def test_feriado_nacional_nao_conta_e_aparece_na_memoria():
    r = calcular("cpc", "diario", D("2026-03-30"), 5, CAL)
    assert r.publicacao == D("2026-03-31") and r.vencimento == D("2026-04-08")
    assert any(x.data == D("2026-04-03") and "Sexta-feira Santa" in x.texto and x.conta is None for x in r.memoria)


def test_suspensao_de_20_12_a_20_01_e_carnaval():
    r = calcular("cpc", "diario", D("2026-12-15"), 15, CAL)
    contados = [x.data for x in r.memoria if x.conta]
    assert contados[:3] == [D("2026-12-17"), D("2026-12-18"), D("2027-01-21")]
    assert not any(prazos.suspenso(d) for d in contados)
    assert r.vencimento == D("2027-02-10")                              # 8 e 9/02/2027 são Carnaval
    assert any("prazo suspenso de 20/12 a 20/01 (CPC, art. 220)" in x.texto for x in r.memoria)


@pytest.mark.parametrize("rito,lei", [("juizado", "Lei 9.099/1995, art. 12-A"), ("clt", "CLT, art. 775")])
def test_juizado_e_clt_contam_dias_uteis_com_a_base_propria(rito, lei):
    r = calcular(rito, "diario", D("2026-03-05"), 15, CAL)
    assert r.vencimento == D("2026-03-27") and any(lei in b for b in r.bases)
    clt = calcular(rito, "diario", D("2026-12-15"), 15, CAL)
    assert clt.vencimento == D("2027-02-10")                           # a suspensão vale para todos (art. 775-A na CLT)


def test_cpp_dias_corridos_comeca_em_dia_util_e_prorroga_o_vencimento():
    sexta = calcular("cpp", "ato", D("2026-03-06"), 5, CAL)
    assert sexta.inicio == D("2026-03-09") and sexta.vencimento == D("2026-03-13")    # Súmula 310 do STF
    r = calcular("cpp", "ato", D("2026-03-03"), 5, CAL)
    assert [x.data for x in r.memoria if x.conta][-1] == D("2026-03-08")             # domingo conta
    assert r.vencimento == D("2026-03-09")                                            # art. 798, § 3º
    assert "art. 798, § 3º" in r.memoria[-1].texto


def test_cpp_no_recesso_so_corre_com_a_excecao_da_lei():
    suspenso = calcular("cpp", "ato", D("2026-12-18"), 5, CAL)
    assert suspenso.inicio == D("2027-01-21") and suspenso.vencimento == D("2027-01-25")
    preso = calcular("cpp", "ato", D("2026-12-18"), 5, CAL, excecao_cpp="reu_preso")
    assert preso.inicio == D("2026-12-21")
    assert [x.data for x in preso.memoria if x.conta][-1] == D("2026-12-25")         # Natal é o 5º dia...
    assert preso.vencimento == D("2026-12-28")                                        # ...e o vencimento vai à segunda
    assert prazos.ALERTA_RECESSO_PLANTAO in preso.alertas
    assert any("NÃO se aplica" in b and "798-A, I" in b for b in preso.bases)


def test_a_suspensao_nao_tem_como_desligar():
    """Decisão do usuário: nem o administrador nem o advogado alteram. A única saída é a exceção da lei, no CPP."""
    import inspect
    assert "suspens" not in " ".join(inspect.signature(calcular).parameters)
    with pytest.raises(ErroPrazo, match="só existem no processo penal"):
        calcular("cpc", "diario", D("2026-12-15"), 15, CAL, excecao_cpp="urgente")


def test_portal_ciencia_e_intimacao_automatica():
    tacita = calcular("cpc", "portal", D("2026-03-02"), 5, CAL)
    assert tacita.dia_do_comeco == D("2026-03-12") and tacita.vencimento == D("2026-03-19")
    sabado = calcular("cpc", "portal", D("2026-03-02"), 5, CAL, data_ciencia=D("2026-03-07"))
    assert sabado.dia_do_comeco == D("2026-03-09") and sabado.vencimento == D("2026-03-16")   # art. 5º, § 2º
    domingo = calcular("cpc", "portal", D("2026-03-05"), 5, CAL)        # 10º dia = domingo, 15/03
    assert domingo.dia_do_comeco == D("2026-03-16") and any("entendimento do STJ" in a for a in domingo.alertas)
    tarde = calcular("cpc", "portal", D("2026-03-02"), 5, CAL, data_ciencia=D("2026-03-20"))
    assert tarde.dia_do_comeco == D("2026-03-12") and any("depois dos 10 dias" in a for a in tarde.alertas)
    with pytest.raises(ErroPrazo, match="antes do envio"):
        calcular("cpc", "portal", D("2026-03-02"), 5, CAL, data_ciencia=D("2026-03-01"))


def test_prazo_em_dobro_avisa_para_conferir():
    r = calcular("cpc", "ato", D("2026-03-06"), 15, CAL, em_dobro=True)
    assert r.dias_contados == 30 and len([x for x in r.memoria if x.conta]) == 30
    assert any("DOBRO" in a for a in r.alertas)


@pytest.mark.parametrize("args,msg", [
    (("xyz", "diario", D("2026-03-05"), 15), "rito"), (("cpc", "xyz", D("2026-03-05"), 15), "evento"),
    (("cpc", "diario", D("2026-03-05"), 0), "de 1 a"), (("cpc", "diario", D("2026-03-05"), 366), "de 1 a")])
def test_entrada_invalida(args, msg):
    with pytest.raises(ErroPrazo, match=msg):
        calcular(*args, CAL)


def test_situacao_urgente_vencido_no_prazo():
    r = calcular("cpc", "diario", D("2026-03-05"), 15, CAL)            # vence 27/03 (sexta)
    assert prazos.situacao(r, D("2026-03-28"), CAL)["situacao"] == "vencido"
    assert prazos.situacao(r, D("2026-03-23"), CAL) == {"situacao": "urgente", "dias_uteis_restantes": 4}
    assert prazos.situacao(r, D("2026-03-20"), CAL) == {"situacao": "no_prazo", "dias_uteis_restantes": 5}


def test_memoria_em_dicionario_tem_dia_da_semana():
    d = calcular("cpc", "diario", D("2026-03-05"), 15, CAL).para_dict()
    assert d["vencimento"] == "2026-03-27" and d["vencimento_dia_semana"] == "sexta-feira"
    assert d["memoria"][0] == {"data": "2026-03-05", "dia_semana": "quinta-feira",
                               "texto": "disponibilização no Diário eletrônico", "conta": None}
