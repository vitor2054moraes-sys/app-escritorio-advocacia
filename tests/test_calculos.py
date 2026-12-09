"""Sessão 13 — módulo 5: correção e juros (`dominio/correcao.py`), o caso de uso (`casos_de_uso/calculos.py`), as rotas
e as fontes guardadas no banco (`infra/fontes_publicas.py`). Sem rede: as buscas são trocadas por funções de teste.

IPCA e INPC de 2024 são os publicados pelo Banco Central (acumulados: 4,83% e 4,77%, os oficiais). Selic, IPCA-E e TR
abaixo são valores de TESTE."""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from conftest import APP, cliente_no_banco, entrar
from juridico.casos_de_uso.casos import Ator
from juridico.casos_de_uso.contas import ErroConta
from juridico.dominio import correcao
from juridico.dominio.correcao import ErroCorrecao, calcular
from juridico.infra import cofre, relogio
from juridico.infra.fontes_publicas import FonteIndisponivel
from test_analise import _usuario
from test_prazos import FERIADOS

D = date.fromisoformat
IPCA_2024 = ["0.42", "0.83", "0.16", "0.38", "0.46", "0.21", "0.38", "-0.02", "0.44", "0.56", "0.39", "0.52"]
INPC_2024 = ["0.57", "0.81", "0.19", "0.37", "0.46", "0.25", "0.26", "-0.14", "0.48", "0.61", "0.33", "0.48"]
SELIC_2024 = ["0.97", "0.80", "0.83", "0.89", "0.83", "0.79", "0.91", "0.87", "0.84", "0.93", "0.79", "0.93"]


def _ano(valores, ano=2024):
    return {(ano, i + 1): Decimal(v) for i, v in enumerate(valores)}


SERIES = {"ipca": _ano(IPCA_2024), "inpc": _ano(INPC_2024), "selic": _ano(SELIC_2024),
          "ipca_e": _ano(["0.31"] * 12), "tr": _ano(["0.08"] * 12)}


def _prod(xs):
    f = Decimal(1)
    for x in xs:
        f *= 1 + Decimal(x) / 100
    return f


def test_ipca_e_inpc_de_2024_batem_com_os_oficiais():
    assert round((_prod(IPCA_2024) - 1) * 100, 2) == Decimal("4.83")
    assert round((_prod(INPC_2024) - 1) * 100, 2) == Decimal("4.77")


def test_civel_inpc_e_1_porcento_ate_agosto_e_lei_14905_depois():
    r = calcular(Decimal("1000"), D("2024-01-15"), D("2025-01-10"), "civel", SERIES)
    assert r["meses"] == 12                                      # 01 a 12/2024 (o mês final não entra)
    fator = _prod(INPC_2024[:8]) * _prod(IPCA_2024[8:])
    juros = 8 + sum(max(Decimal(0), Decimal(s) - Decimal(i)) for s, i in zip(SELIC_2024[8:], IPCA_2024[8:]))
    corrigido = Decimal(1000) * fator
    assert r["valor_corrigido"] == str(corrigido.quantize(Decimal("0.01")))
    assert r["total"] == str((corrigido * (1 + juros / 100)).quantize(Decimal("0.01")))
    assert r["memoria"][7]["regra"].startswith("INPC + juros de 1%") and r["memoria"][8]["regra"].startswith("IPCA +")
    assert {s["codigo_sgs"] for s in r["series"]} == {188, 433, 4390}
    assert any("Corte Especial do STJ" in a for a in r["alertas"])     # o advogado confere a regra de antes da lei


def test_taxa_legal_negativa_vira_zero():
    s = {**SERIES, "selic": {**SERIES["selic"], (2024, 9): Decimal("0.10")}}       # Selic abaixo do IPCA
    r = calcular(Decimal("1000"), D("2024-09-01"), D("2024-10-01"), "civel", s)
    assert r["juros_percentual"] == "0,0000%" and r["memoria"][0]["juros_mes"] == "0,0000%"


def test_deflacao_entra_mas_nao_baixa_do_valor_original():
    r = calcular(Decimal("1000"), D("2024-08-01"), D("2024-09-01"), "civel", SERIES)   # INPC 08/2024 = -0,14%
    assert r["valor_corrigido"] == "1000.00" and any("ORIGINAL" in a for a in r["alertas"])


def test_juros_so_depois_do_inicio_dos_juros():
    r = calcular(Decimal("1000"), D("2024-01-10"), D("2024-07-01"), "civel", SERIES, data_juros=D("2024-04-02"))
    assert r["juros_percentual"] == "3,0000%"                            # abril, maio e junho
    assert r["memoria"][0]["juros_mes"].startswith("— (antes")


def test_mes_sem_dado_publicado_diz_ate_quando_da():
    with pytest.raises(ErroCorrecao, match="não tem o mês 01/2025; o último publicado é 12/2024"):
        calcular(Decimal("1000"), D("2024-06-01"), D("2025-03-01"), "civel", SERIES)


def test_trabalhista_tres_fases():
    r = calcular(Decimal("1000"), D("2024-01-01"), D("2024-12-01"), "trabalhista", SERIES,
                 data_ajuizamento=D("2024-05-20"))
    regras = [m["regra"] for m in r["memoria"]]
    assert regras[0].startswith("IPCA-E + juros pela TR") and regras[3].startswith("IPCA-E")      # jan a abr
    assert regras[4].startswith("Selic") and regras[7].startswith("Selic")                         # mai a ago
    assert regras[8].startswith("IPCA + taxa legal")                                               # set em diante
    assert any("PJe-Calc" in a for a in r["alertas"])
    with pytest.raises(ErroCorrecao, match="ajuizamento"):
        calcular(Decimal("1000"), D("2024-01-01"), D("2024-12-01"), "trabalhista", SERIES)


@pytest.mark.parametrize("regime,de,msg", [("fazenda", "2021-06-01", "Temas 810"), ("tributario", "1995-06-01", "01/1996"),
                                           ("civel", "1994-01-01", "Plano Real")])
def test_periodos_fora_do_calculo_avisam(regime, de, msg):
    with pytest.raises(ErroCorrecao, match=msg):
        calcular(Decimal("1000"), D(de), D("2024-03-01"), regime, SERIES)


def test_regime_padrao_por_area():
    assert correcao.regime_da_area("trabalhista") == "trabalhista"
    assert correcao.regime_da_area("previdenciario") == correcao.regime_da_area("administrativo") == "fazenda"
    assert correcao.regime_da_area("tributario") == "tributario"
    assert correcao.regime_da_area("consumidor") == correcao.regime_da_area(None) == "civel"


# ---------------------------------------------------------------------------------------------- caso de uso e rotas
class Buscas:
    """As funções de busca de verdade, trocadas: contam quantas vezes "foram à rede"."""

    def __init__(self, falhar=False):
        self.feriados_pedidos: list[int] = []
        self.series_pedidas: list[tuple] = []
        self.falhar = falhar

    def feriados(self, ano):
        self.feriados_pedidos.append(ano)
        if self.falhar:
            raise FonteIndisponivel("sem resposta (URLError)")
        return [(d.isoformat(), n) for d, n in FERIADOS.items() if d.year == ano] or [(f"{ano}-01-01", "Ano novo")]

    def serie(self, codigo, de, ate):
        self.series_pedidas.append((codigo, de, ate))
        if self.falhar:
            raise FonteIndisponivel("sem resposta (URLError)")
        chave = {v: k for k, v in correcao.SERIES.items()}[codigo]
        return {f"{y:04d}-{m:02d}": str(v) for (y, m), v in SERIES[chave].items() if de <= date(y, m, 1) <= ate}


@pytest.fixture
def buscas(servicos):
    b = Buscas()
    servicos.calculos.fontes._baixar_feriados = b.feriados
    servicos.calculos.fontes._baixar_serie = b.serie
    return b


def _caso(servicos, area="consumidor"):
    return servicos.casos.criar(Ator.sistema(), cliente_no_banco(servicos), area, "nenhuma", [])


def test_prazo_fica_no_caso_cifrado_com_auditoria_sem_valores(servicos, buscas):
    adv = _usuario(servicos, "advogado", ["consumidor"])
    cid = _caso(servicos)
    r = servicos.calculos.prazo(adv, cid, rito="cpc", evento="diario", data_evento=D("2026-03-05"), dias=15,
                                descricao="contestação")
    assert r["vencimento"] == "2026-03-27" and r["descricao"] == "contestação" and r["situacao"]
    assert buscas.feriados_pedidos == [2026, 2027]
    p, a = servicos.banco.t("prazos"), servicos.banco.t("auditoria")
    with servicos.banco.leitura() as c:
        linha = c.execute(select(p)).one()
        det = c.execute(select(a.c.detalhe_json).where(a.c.acao == "prazo.calculado")).scalar()
    assert linha.vencimento == "2026-03-27" and cofre.protegido(linha.resultado_cifrado)
    assert "contestação" not in linha.resultado_cifrado and "2026-03-09" not in linha.resultado_cifrado
    assert "contestação" not in str(det) and '"dias":15' in str(det)
    servicos.calculos.prazo(adv, cid, rito="cpc", evento="diario", data_evento=D("2026-06-01"), dias=5)
    assert buscas.feriados_pedidos == [2026, 2027]                       # guardados: não busca de novo
    lista = servicos.calculos.listar(adv, cid)
    assert sorted(x["vencimento"] for x in lista["prazos"]) == ["2026-03-27", "2026-06-10"]   # 04/06 = Corpus Christi
    assert lista["prazos"][0]["por"] == "Pessoa advogado" and lista["correcoes"] == []
    ac = servicos.banco.t("acessos")
    with servicos.banco.leitura() as c:
        assert c.execute(select(ac.c.recurso).where(ac.c.caso_id == cid)).scalars().all() == ["calculos"]


def test_ano_corrente_e_renovado_depois_de_30_dias(servicos, buscas, monkeypatch):
    adv = _usuario(servicos, "advogado", ["consumidor"])
    cid = _caso(servicos)
    ano = relogio.agora().year
    servicos.calculos.prazo(adv, cid, rito="cpc", evento="ato", data_evento=date(ano, 3, 2), dias=5)
    n = len(buscas.feriados_pedidos)
    t0 = relogio.agora()
    monkeypatch.setattr(relogio, "agora", lambda: t0 + timedelta(days=31))
    servicos.calculos.prazo(adv, cid, rito="cpc", evento="ato", data_evento=date(ano, 3, 2), dias=5)
    assert len(buscas.feriados_pedidos) > n


def test_correcao_regime_da_area_e_series_guardadas(servicos, buscas):
    adv = _usuario(servicos, "advogado", ["consumidor"])
    cid = _caso(servicos)
    r = servicos.calculos.correcao(adv, cid, valor=Decimal("2500.00"), data_inicial=D("2024-02-10"),
                                   data_final=D("2024-11-05"))
    assert r["regime"] == "civel" and r["meses"] == 9
    pedidas = len(buscas.series_pedidas)
    servicos.calculos.correcao(adv, cid, valor=Decimal("10"), data_inicial=D("2024-03-01"), data_final=D("2024-10-01"))
    assert len(buscas.series_pedidas) == pedidas                         # os meses já estão no banco
    k, a = servicos.banco.t("calculos"), servicos.banco.t("auditoria")
    with servicos.banco.leitura() as c:
        guardados = c.execute(select(k.c.resultado_cifrado)).scalars().all()
        det = c.execute(select(a.c.detalhe_json).where(a.c.acao == "correcao.calculada")).scalars().all()
    assert all(cofre.protegido(g) and "2500" not in g for g in guardados)
    assert not any("2500" in str(d) for d in det)
    assert [x["valor"] for x in servicos.calculos.listar(adv, cid)["correcoes"]] in (["10.00", "2500.00"],
                                                                                    ["2500.00", "10.00"])


def test_mes_ainda_nao_publicado_nao_e_perguntado_de_novo_em_seguida(servicos, buscas):
    adv = _usuario(servicos, "advogado", ["consumidor"])
    cid = _caso(servicos)
    with pytest.raises(ErroConta, match="o último publicado é 12/2024"):
        servicos.calculos.correcao(adv, cid, valor=Decimal("10"), data_inicial=D("2024-01-01"),
                                   data_final=D("2025-03-01"))
    n = len(buscas.series_pedidas)
    with pytest.raises(ErroConta, match="12/2024"):
        servicos.calculos.correcao(adv, cid, valor=Decimal("10"), data_inicial=D("2024-01-01"),
                                   data_final=D("2025-03-01"))
    assert len(buscas.series_pedidas) == n                               # consultou há menos de 6 h


def test_trabalhista_pede_o_ajuizamento(servicos, buscas):
    adv = _usuario(servicos, "advogado", ["trabalhista"])
    cid = _caso(servicos, "trabalhista")
    assert servicos.calculos.opcoes(adv, cid)["regime_padrao"] == "trabalhista"
    assert servicos.calculos.opcoes(adv, cid)["rito_padrao"] == "clt"
    with pytest.raises(ErroConta, match="ajuizamento"):
        servicos.calculos.correcao(adv, cid, valor=Decimal("10"), data_inicial=D("2024-01-01"),
                                   data_final=D("2024-12-01"))
    r = servicos.calculos.correcao(adv, cid, valor=Decimal("10"), data_inicial=D("2024-01-01"),
                                   data_final=D("2024-12-01"), data_ajuizamento=D("2024-05-20"))
    assert r["regime"] == "trabalhista"


def test_fonte_fora_do_ar_nao_grava_nada(app, servicos):
    b = Buscas(falhar=True)
    servicos.calculos.fontes._baixar_feriados = b.feriados
    servicos.calculos.fontes._baixar_serie = b.serie
    cid = _caso(servicos)
    _usuario(servicos, "advogado", ["consumidor"], email="adv-calc@example.com")
    c = TestClient(app, headers=APP)
    entrar(c, "adv-calc@example.com", "frase longa de teste 123")
    r = c.post(f"/api/casos/{cid}/calculos/prazo", json={"rito": "cpc", "evento": "diario",
                                                         "data_evento": "2026-03-05", "dias": 15})
    assert r.status_code == 503 and "BrasilAPI" in r.json()["erro"]
    r = c.post(f"/api/casos/{cid}/calculos/correcao", json={"valor": "100", "data_inicial": "2024-01-01",
                                                            "data_final": "2024-06-01"})
    assert r.status_code == 503 and "Banco Central" in r.json()["erro"]
    with servicos.banco.leitura() as conn:
        assert conn.execute(select(servicos.banco.t("prazos"))).first() is None


def test_rotas_e_permissoes(app, servicos, buscas):
    cid = _caso(servicos)
    _usuario(servicos, "advogado", ["consumidor"], email="adv-c@example.com")
    _usuario(servicos, "advogado", ["civel"], email="adv-civel@example.com")
    _usuario(servicos, "assistente", ["consumidor"], email="assist@example.com")
    dono = TestClient(app, headers=APP)
    entrar(dono, "adv-c@example.com", "frase longa de teste 123")
    op = dono.get(f"/api/casos/{cid}/calculos/opcoes").json()
    assert [r["codigo"] for r in op["ritos"]] == ["cpc", "juizado", "clt", "cpp"] and op["evento_padrao"] == "diario"
    r = dono.post(f"/api/casos/{cid}/calculos/prazo", json={"rito": "cpp", "evento": "ato", "data_evento": "2026-12-18",
                                                            "dias": 5, "excecao_cpp": "reu_preso"})
    assert r.status_code == 200 and r.json()["vencimento"] == "2026-12-28"
    assert dono.post(f"/api/casos/{cid}/calculos/prazo", json={"rito": "cpc", "evento": "diario",
                                                               "data_evento": "2026-03-05", "dias": 0}).status_code == 422
    assert dono.post(f"/api/casos/{cid}/calculos/prazo", json={"rito": "cpc", "evento": "diario",
                                                               "data_evento": "2026-03-05", "dias": 5,
                                                               "suspensao": False}).json()["vencimento"] == "2026-03-13"
    r = dono.post(f"/api/casos/{cid}/calculos/correcao", json={"valor": "1000.00", "data_inicial": "2024-01-15",
                                                               "data_final": "2025-01-10"})
    assert r.status_code == 200 and r.json()["meses"] == 12
    assistente = TestClient(app, headers=APP)
    entrar(assistente, "assist@example.com", "frase longa de teste 123")
    assert len(assistente.get(f"/api/casos/{cid}/calculos").json()["prazos"]) == 2
    outra = TestClient(app, headers=APP)
    entrar(outra, "adv-civel@example.com", "frase longa de teste 123")
    assert outra.get(f"/api/casos/{cid}/calculos").status_code == 404           # outra área: nem sabe que existe
    assert outra.post(f"/api/casos/{cid}/calculos/prazo", json={"rito": "cpc", "evento": "diario",
                                                                "data_evento": "2026-03-05", "dias": 5}).status_code == 404
    sem_login = TestClient(app, headers=APP)
    assert sem_login.get(f"/api/casos/{cid}/calculos").status_code == 401
