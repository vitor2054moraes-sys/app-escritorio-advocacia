"""Medidas do piloto (sessão 25): as contas, a leitura sem dado pessoal e a linha de comando."""
import json
import shutil

import pytest
from sqlalchemy import insert, select

from juridico import config, demo, locais
from juridico.__main__ import main
from juridico.casos_de_uso.piloto import Piloto, relatorio
from juridico.dominio import piloto as dp
from juridico.infra.banco import Banco


def h(caso, ordem, para, em):
    return {"caso_id": caso, "ordem": ordem, "para": para, "em": f"2026-12-01T{em}:00Z"}


# ------------------------------------------------------------------ as contas (domínio puro)
def test_tempo_de_cada_etapa_conta_a_primeira_passagem():
    casos = {"A": "2026-12-01T10:00:00Z", "B": "2026-12-01T10:00:00Z"}
    hist = [h("A", 1, "triagem", "10:05"), h("A", 2, "em_analise", "11:00"), h("A", 3, "pendente", "11:02"),
            h("A", 4, "em_revisao", "12:00"), h("A", 5, "correcao_solicitada", "12:30"),
            h("A", 6, "em_analise", "13:00"), h("A", 7, "analise_concluida", "13:01"),
            h("A", 8, "em_revisao", "14:00"), h("A", 9, "aprovado", "14:10"), h("A", 10, "enviado_cliente", "14:20"),
            h("B", 1, "triagem", "10:10")]
    d = dp.duracoes(casos, hist)
    assert d == {"ia": [2.0], "espera": [58.0], "revisao": [30.0], "envio": [10.0], "total": [260.0]}
    assert dp.rodadas(hist) == {"casos_com_analise": 1, "com_nova_analise": 1}
    por_etapa = {t["etapa"]: t for t in dp.tempos(d)}
    assert por_etapa["total"]["casos"] == 1 and por_etapa["total"]["mediana_min"] == 260.0


def test_etapa_sem_fim_nao_entra_na_conta():
    d = dp.duracoes({"A": "2026-12-01T10:00:00Z"}, [h("A", 1, "em_analise", "10:00")])
    assert all(v == [] for v in d.values())
    assert all(t["mediana_min"] is None for t in dp.tempos(d))


def test_afirmacoes_separam_ferramenta_advogado_e_divergencia():
    linhas = ([{"verificacao": "verificada", "verificada_por": "mcp_leis"}] * 3
              + [{"verificacao": "verificada", "verificada_por": "advogado"},
                 {"verificacao": "divergente", "verificada_por": None},
                 {"verificacao": "pendente", "verificada_por": None}])
    assert dp.afirmacoes(linhas) == {"total": 6, "ferramenta": 3, "advogado": 1, "divergentes": 1, "pendentes": 1}


def test_revisoes_contam_a_decisao_e_a_edicao():
    linhas = [{"decisao": "aprovar", "editada": False}, {"decisao": "aprovar", "editada": True},
              {"decisao": "corrigir", "editada": False}]
    assert dp.revisoes(linhas) == {"aprovar": 2, "corrigir": 1, "recusar": 0, "total": 3, "editadas": 1}


def test_custo_so_com_os_dois_precos_informados():
    an = [{"schema_valido": 1, "erro": False, "concluida": True, "modelo": "m", "tokens_entrada": 2_000_000,
           "tokens_saida": 100_000},
          {"schema_valido": 0, "erro": True, "concluida": False, "modelo": "m", "tokens_entrada": None,
           "tokens_saida": None}]
    sem = dp.analises(an)
    assert sem["custo_total"] is None and sem["tokens_entrada"] == {"analises": 1, "soma": 2_000_000, "mediana": 2_000_000}
    assert (sem["total"], sem["concluidas"], sem["schema_valido"], sem["com_erro"]) == (2, 1, 1, 1)
    com = dp.analises(an, preco_entrada=1.0, preco_saida=10.0)      # preços do teste, não da tabela da Anthropic
    assert com["custo_total"] == pytest.approx(3.0) and com["custo_analises"] == 1


# ------------------------------------------------------------------ a leitura no banco, sobre a demonstração
@pytest.fixture
def demo_montada(tmp_path, monkeypatch):
    """A demonstração com dois casos (como em test_demo_e_tela): o de consumidor analisado e em revisão; o cível
    esperando documentos."""
    pasta = tmp_path / "casos"
    (pasta / "respostas").mkdir(parents=True)
    for area in ("consumidor", "civel"):
        shutil.copy(config.RAIZ / "casos_ficticios" / f"{area}.json", pasta / f"{area}.json")
    exemplo = json.loads((config.RAIZ / "docs" / "exemplo_resposta.json").read_text(encoding="utf-8"))
    (pasta / "respostas" / "consumidor.json").write_text(json.dumps(exemplo, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(demo, "CASOS", pasta)
    monkeypatch.setattr(demo, "AREA_PRONTA_PARA_IA", "nenhuma")
    local = locais.Local(tmp_path / "AppAdvocacia-demo")
    demo.carregar(local)
    monkeypatch.setattr(demo, "pasta_demo", lambda: local)
    return local, len(exemplo["afirmacoes"])


def _banco(local):
    url = config.banco_url()
    b = Banco(url) if url else Banco.em_arquivo(local.banco)
    b.meta.reflect(bind=b.engine)
    return b


def test_mede_a_demonstracao_sem_dado_pessoal(demo_montada):
    local, n_afirmacoes = demo_montada
    b = _banco(local)
    try:
        m = Piloto(b).medir()
    finally:
        b.fechar()
    assert m["casos"] == 2
    assert m["analises"]["total"] == 1 and m["analises"]["schema_valido"] == 1
    assert m["afirmacoes"]["total"] == n_afirmacoes == m["afirmacoes"]["pendentes"]
    por_etapa = {t["etapa"]: t["casos"] for t in m["tempos"]}
    assert por_etapa["ia"] == 1 and por_etapa["espera"] == 1 and por_etapa["total"] == 0
    texto = relatorio(m)
    assert "Análise pela IA" in texto and "Casos medidos: 2" in texto
    assert "@" not in texto and "Fictício" not in texto and "fictício" not in texto
    texto.encode("cp1252")          # o console do Windows: nada fora do Latin-1


def test_filtro_dos_exemplos_apagaveis(demo_montada):
    local, _ = demo_montada
    b = _banco(local)
    try:
        t_ca, t_ex = b.t("casos"), b.t("dados_exemplo")
        with b.leitura() as c:
            um = c.execute(select(t_ca.c.id).where(t_ca.c.area_codigo == "consumidor")).scalar()
        with b.transacao() as c:
            c.execute(insert(t_ex).values(tabela="casos", id=um, criado_em="2026-12-21T00:00:00Z"))
        p = Piloto(b)
        assert p.medir(exemplos="so")["casos"] == 1 and p.medir(exemplos="so")["analises"]["total"] == 1
        assert p.medir(exemplos="excluir")["casos"] == 1 and p.medir(exemplos="excluir")["analises"]["total"] == 0
        assert p.medir(area="civel")["casos"] == 1
        assert p.medir(desde="2999-01-01")["casos"] == 0
        with pytest.raises(ValueError):
            p.medir(exemplos="todos")
        with pytest.raises(ValueError):
            p.medir(desde="21/12/2026")
    finally:
        b.fechar()


# ------------------------------------------------------------------ a linha de comando
def test_linha_de_comando_mede_a_demonstracao_e_grava_o_arquivo(demo_montada, tmp_path, capsys):
    saida = tmp_path / "piloto.md"
    assert main(["piloto", "--demo", "--preco-entrada", "1", "--preco-saida", "10", "--saida", str(saida)]) == 0
    mostrado = capsys.readouterr().out
    assert mostrado.startswith("# Medidas do piloto") and saida.read_text(encoding="utf-8") == mostrado
    assert "nenhuma das análises tem tokens gravados" in mostrado   # a resposta gravada não tem tokens


def test_linha_de_comando_recusa_um_preco_so_e_banco_que_nao_existe(tmp_path, monkeypatch, capsys):
    assert main(["piloto", "--demo", "--preco-entrada", "1"]) == 2
    if config.banco_url():
        return                          # no PostgreSQL o banco sempre existe (o schema do teste)
    monkeypatch.setattr(demo, "pasta_demo", lambda: locais.Local(tmp_path / "nada-demo"))
    assert main(["piloto", "--demo"]) == 1
    assert "Não há banco" in capsys.readouterr().err
    assert not (tmp_path / "nada-demo").exists()       # só lê: não cria a pasta
