"""Banco, migrações, domínio do fluxo, papéis e auditoria."""
import sqlite3

import pytest
from sqlalchemy import insert, select, text, update

from conftest import SO_SQLITE
from juridico.config import RAIZ
from juridico.dominio import fluxo as fx
from juridico.dominio.papeis import pode_ver_caso
from juridico.infra import chaves
from juridico.infra.auditoria import Auditoria, DadoPessoalNaAuditoria
from juridico.infra.banco import Banco, instrucoes
from validar_rascunhos import Rascunhos  # noqa: F401  (os testes dos rascunhos rodam também no pytest)


# ------------------------------------------------------------------ banco e migrações
def _colunas(conn_sqlite) -> dict:
    tabelas = [r[0] for r in conn_sqlite.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name <> 'alembic_version'")]
    return {t: [(c[1], c[2], c[3], c[5]) for c in conn_sqlite.execute(f"PRAGMA table_info({t})")] for t in sorted(tabelas)}


@SO_SQLITE
def test_migracoes_dao_o_mesmo_banco_que_o_schema(servicos):
    direto = sqlite3.connect(":memory:")
    direto.executescript((RAIZ / "db" / "schema.sql").read_text(encoding="utf-8"))
    migrado = sqlite3.connect(servicos.local.banco)
    assert _colunas(migrado) == _colunas(direto)
    assert migrado.execute("SELECT version_num FROM alembic_version").fetchone()[0] == "0015"
    assert migrado.execute("SELECT COUNT(*) FROM transicoes_status").fetchone()[0] == \
        direto.execute("SELECT COUNT(*) FROM transicoes_status").fetchone()[0]


def test_migrar_duas_vezes_nao_muda_nada(servicos):
    servicos.banco.migrar()
    with servicos.banco.leitura() as c:
        assert c.execute(text("SELECT COUNT(*) FROM status_caso")).scalar() == 15


def test_chaves_estrangeiras_ligadas_e_instrucoes(servicos):
    if servicos.banco.engine.dialect.name == "sqlite":       # no PostgreSQL a chave estrangeira está sempre ligada
        with servicos.banco.leitura() as c:
            assert c.execute(text("PRAGMA foreign_keys")).scalar() == 1
    assert instrucoes("-- comentário; com ponto e vírgula\nCREATE TABLE a (x TEXT); INSERT INTO a VALUES ('1');\n") == \
        ["CREATE TABLE a (x TEXT)", "INSERT INTO a VALUES ('1')"]


def test_areas_sincronizadas_do_catalogo(servicos):
    from juridico.casos_de_uso import areas
    assert len(areas.listar(servicos.banco)) == 12
    with servicos.banco.transacao() as c:
        c.execute(insert(servicos.banco.t("areas")).values(codigo="extinta", nome="Área que saiu", ativa=1))
    r = areas.sincronizar(servicos.banco)
    assert r["inativadas"] == ["extinta"] and "extinta" not in [a["codigo"] for a in areas.listar(servicos.banco)]


# ------------------------------------------------------------------ fluxo (puro)
@pytest.fixture
def fluxo(servicos):
    return servicos.casos.fluxo


def test_fluxo_valida_transicao_papel_e_motivo(fluxo):
    assert fluxo.validar("rascunho", "triagem", "cliente", None).para == "triagem"
    with pytest.raises(fx.TransicaoProibida):
        fluxo.validar("triagem", "aprovado", "advogado", None)           # pular etapa
    with pytest.raises(fx.SemPermissao):
        fluxo.validar("em_revisao", "aprovado", "assistente", None)      # assistente não aprova
    assert fluxo.validar("rascunho", "triagem", "admin", None)           # operacional: o admin pode
    with pytest.raises(fx.SemPermissao):
        fluxo.validar("em_revisao", "aprovado", "admin", None)          # ato de advogado: o admin não
    with pytest.raises(fx.MotivoObrigatorio):
        fluxo.validar("em_revisao", "correcao_solicitada", "advogado", "  ")
    assert fluxo.validar("rascunho", "triagem", "assistente", None)       # 'usuario' vale para assistente
    assert {t.para for t in fluxo.permitidas("em_revisao", "advogado")} == {"aprovado", "correcao_solicitada", "recusado", "encerrado"}
    assert fluxo.permitidas("em_revisao", "assistente") == []


def test_condicoes_de_etapa():
    assert fx.condicoes_documentos([]) == ["o caso ainda não tem o checklist de documentos"]
    assert fx.condicoes_documentos([(True, "validado"), (True, "dispensado"), (False, "pendente")]) == []
    assert "1 documento" in fx.condicoes_documentos([(True, "validado"), (True, "recebido")])[0]
    assert fx.condicoes_aprovacao(None)
    assert fx.condicoes_aprovacao({"schema_valido": True, "afirmacoes_nao_verificadas": 0}) == []
    assert len(fx.condicoes_aprovacao({"schema_valido": False, "afirmacoes_nao_verificadas": 2})) == 2
    assert fx.condicoes_envio(False) and fx.condicoes_envio(True) == []


def test_sigilo_por_area():
    assert pode_ver_caso("admin", "u1", set(), "consumidor", None)       # acesso total (decisão do usuário)
    assert pode_ver_caso("assistente", "u1", {"consumidor"}, "consumidor", None)
    assert not pode_ver_caso("advogado", "u1", {"penal"}, "consumidor", None)
    assert pode_ver_caso("advogado", "u1", set(), "consumidor", "u1")    # atribuído a ele
    assert pode_ver_caso("advogado", "u1", set(), None, None) and not pode_ver_caso("assistente", "u1", set(), None, None)
    assert not pode_ver_caso("contador", "u1", {"consumidor"}, "consumidor", None)


# ------------------------------------------------------------------ auditoria
def test_auditoria_encadeada_detecta_alteracao_e_buraco(servicos):
    a, t = servicos.auditoria, servicos.banco.t("auditoria")
    with servicos.banco.transacao() as c:
        for i in range(4):
            a.registrar(c, ator_tipo="sistema", ator_id=None, acao="teste", detalhe={"i": i})
    assert a.verificar() == {"ok": True, "total": 4, "quebra_em": None, "motivo": None}
    with servicos.banco.transacao() as c:
        c.execute(update(t).where(t.c.seq == 2).values(detalhe_json='{"i":99}'))
    assert a.verificar()["quebra_em"] == 2 and a.verificar()["motivo"] == "registro alterado"
    with servicos.banco.transacao() as c:
        c.execute(update(t).where(t.c.seq == 2).values(detalhe_json='{"i":1}'))
        c.execute(t.delete().where(t.c.seq == 3))
    assert a.verificar()["quebra_em"] == 3 and a.verificar()["motivo"] == "registro faltando"


def test_auditoria_com_outra_chave_nao_confere(servicos):
    with servicos.banco.transacao() as c:
        servicos.auditoria.registrar(c, ator_tipo="sistema", ator_id=None, acao="teste")
    assert Auditoria(servicos.banco, b"x" * 32).verificar()["motivo"] == "registro alterado"


def test_auditoria_recusa_dado_pessoal_e_vai_junto_com_a_transacao(servicos):
    a, t = servicos.auditoria, servicos.banco.t("auditoria")
    for ruim in ({"cpf": "123.456.789-09"}, {"x": "fulano" + "@" + "example.com"}, {"c": "12.345.678/0001-90"}):
        with pytest.raises(DadoPessoalNaAuditoria), servicos.banco.transacao() as c:
            a.registrar(c, ator_tipo="sistema", ator_id=None, acao="teste", detalhe=ruim)
    with pytest.raises(RuntimeError), servicos.banco.transacao() as c:
        a.registrar(c, ator_tipo="sistema", ator_id=None, acao="teste")
        raise RuntimeError("a ação falhou depois")
    with servicos.banco.leitura() as c:
        assert c.execute(select(t)).first() is None                     # nada ficou registrado
    with pytest.raises(ValueError):
        with servicos.banco.transacao() as c:
            a.registrar(c, ator_tipo="hacker", ator_id=None, acao="x")


def test_chaves_ficam_cifradas_e_estaveis(tmp_path):
    k1 = chaves.carregar(tmp_path, "auditoria")
    assert chaves.carregar(tmp_path, "auditoria") == k1 and len(k1) == 32
    assert k1 not in (tmp_path / "auditoria.chave").read_bytes()         # o arquivo não tem a chave em claro
    assert chaves.carregar(tmp_path, "dados") != k1
    with pytest.raises(ValueError):
        chaves.carregar(tmp_path, "outra")
    assert chaves.hmac_hex(k1, "a") == chaves.hmac_hex(k1, "a") != chaves.hmac_hex(k1, "b")


def test_banco_em_memoria_tambem_migra():
    b = Banco("sqlite:///:memory:")
    b.migrar()
    assert "casos" in b.meta.tables


def test_migracao_0014_guarda_os_pedidos_que_ja_existiam(tmp_path):
    """A 0014 refaz a tabela pedidos_titular (CHECK novo): o pedido gravado antes dela continua lá, igual."""
    from alembic import command
    from alembic.config import Config
    from juridico.infra.banco import MIGRACOES
    b = Banco(f"sqlite:///{(tmp_path / 'antes.db').as_posix()}")
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRACOES))
    with b.engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0013")
    with b.engine.begin() as conn:
        conn.exec_driver_sql("INSERT INTO clientes (id, tipo, nome_cifrado, documento_hmac, documento_cifrado, "
                             "documento_final, criado_em) VALUES ('c1', 'pf', 'x', 'h1', 'x', '12', '2026-12-01T00:00:00Z')")
        conn.exec_driver_sql("INSERT INTO pedidos_titular (id, cliente_id, tipo, recebido_em, responder_ate, status, "
                             "motivo, concluido_em, detalhe_cifrado) VALUES ('p1', 'c1', 'portabilidade', "
                             "'2026-12-01T00:00:00Z', '2026-12-16T00:00:00Z', 'negado_com_motivo', 'm', "
                             "'2026-12-02T00:00:00Z', 'd')")
    b.migrar()
    with b.leitura() as c:
        linhas = [tuple(r) for r in c.execute(select(b.t("pedidos_titular")))]
        assert c.execute(text("SELECT version_num FROM alembic_version")).scalar() == "0015"
    assert linhas == [("p1", "c1", "portabilidade", "2026-12-01T00:00:00Z", "2026-12-16T00:00:00Z",
                       "negado_com_motivo", "m", "2026-12-02T00:00:00Z", "d")]
    with b.transacao() as c:                                        # e o tipo novo passa no CHECK refeito
        c.execute(insert(b.t("pedidos_titular")).values(id="p2", cliente_id="c1", tipo="bloqueio",
                  recebido_em="2026-12-18T00:00:00Z", responder_ate="2027-01-02T00:00:00Z"))
    b.fechar()
