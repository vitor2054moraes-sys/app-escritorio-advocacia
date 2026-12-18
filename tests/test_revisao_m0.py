"""Achados da revisão do módulo 0 (revisores de código e de segurança do ECC): cada um com o teste que o pega."""
import json
import os
import re
import sqlite3
import threading
from datetime import timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, text, update

from conftest import SO_SQLITE, APP, SENHA_ADMIN, SENHA_NOVA, cliente_no_banco, codigo_primeiro_acesso, criar_admin, \
    criar_usuario, entrar, entrar_com_senha_trocada
from juridico import config, locais
from juridico.api.app import criar_app, montar_servicos
from juridico.casos_de_uso.casos import Ator
from juridico.casos_de_uso.contas import MuitasTentativas, NaoAutorizado
from juridico.config import RAIZ
from juridico.dominio import fluxo as fx
from juridico.infra import chaves, relogio, senhas


# ------------------------------------------------------------------ sessão: cookie sozinho não basta
def test_cookie_sem_a_chave_de_pedido_nao_abre_a_sessao(app, cliente, servicos):
    criar_admin(cliente, servicos)
    assert cliente.get("/api/usuarios").status_code == 200
    so_cookie = TestClient(app, headers=APP, cookies=dict(cliente.cookies))
    assert so_cookie.get("/api/usuarios").status_code == 401
    outra = TestClient(app, headers=APP)
    entrar(outra, "admin@example.com", SENHA_ADMIN)
    trocada = TestClient(app, headers={**APP, "X-Advocacia-Chave": outra.headers["X-Advocacia-Chave"]},
                         cookies=dict(cliente.cookies))
    assert trocada.get("/api/usuarios").status_code == 401             # chave de OUTRA sessão não serve


def test_novo_login_no_mesmo_navegador_encerra_a_sessao_anterior(cliente, servicos):
    criar_admin(cliente, servicos)
    antigo = (dict(cliente.cookies), cliente.headers["X-Advocacia-Chave"])
    entrar(cliente, "admin@example.com", SENHA_ADMIN)
    velho = TestClient(cliente.app, headers={**APP, "X-Advocacia-Chave": antigo[1]}, cookies=antigo[0])
    assert velho.get("/api/usuarios").status_code == 401


def test_sessao_expira_pelo_tempo_total_mesmo_em_uso(cliente, servicos, monkeypatch):
    criar_admin(cliente, servicos)
    inicio = relogio.agora()
    for minutos in range(25, 12 * 60, 25):                                # usa a cada 25 min (menos que a inatividade)
        monkeypatch.setattr(relogio, "agora", lambda m=minutos: inicio + timedelta(minutes=m))
        assert cliente.get("/api/usuarios").status_code == 200
    monkeypatch.setattr(relogio, "agora", lambda: inicio + timedelta(hours=config.SESSAO_MAX_HORAS, minutes=5))
    assert cliente.get("/api/usuarios").status_code == 401


# ------------------------------------------------------------------ limite de tentativas sem corrida
def test_tentativas_simultaneas_nao_passam_do_limite(cliente, servicos, monkeypatch):
    criar_admin(cliente, servicos)
    conferidas = []
    original = senhas.verificar
    monkeypatch.setattr(senhas, "verificar", lambda s, g: conferidas.append(1) or original(s, g))
    erros = []

    def tentar():
        try:
            servicos.contas.entrar("admin@example.com", "errada errada errada")
        except (NaoAutorizado, MuitasTentativas) as e:
            erros.append(type(e).__name__)
    fios = [threading.Thread(target=tentar) for _ in range(20)]
    for f in fios:
        f.start()
    for f in fios:
        f.join()
    assert len(conferidas) <= config.LOGIN_MAX_FALHAS and erros.count("MuitasTentativas") >= 20 - config.LOGIN_MAX_FALHAS


def test_teto_geral_de_falhas_por_minuto(servicos, monkeypatch):
    from juridico.casos_de_uso import contas as uc
    monkeypatch.setattr(uc, "MAX_FALHAS_GLOBAL_POR_MIN", 3)
    for i in range(3):
        with pytest.raises(NaoAutorizado):
            servicos.contas.entrar(f"pessoa{i}@example.com", "x")
    with pytest.raises(MuitasTentativas):                                # outra conta, mas o teto geral bateu
        servicos.contas.entrar("outra@example.com", "x")


def test_trocar_senha_tem_limite_e_derruba_as_sessoes(cliente, servicos):
    criar_admin(cliente, servicos)
    for _ in range(config.LOGIN_MAX_FALHAS):
        assert cliente.post("/api/auth/trocar-senha", json={"atual": "chute chute chute", "nova": SENHA_NOVA}).status_code == 401
    assert cliente.post("/api/auth/trocar-senha", json={"atual": SENHA_ADMIN, "nova": SENHA_NOVA}).status_code == 429
    assert cliente.get("/api/usuarios").status_code == 401               # a sessão caiu
    with servicos.banco.leitura() as c:
        acoes = [r.acao for r in c.execute(select(servicos.banco.t("auditoria")))]
    assert acoes.count("conta.falha_troca_senha") == config.LOGIN_MAX_FALHAS and "conta.troca_senha_bloqueada" in acoes


# ------------------------------------------------------------------ senha provisória
def test_provisoria_vence_e_o_admin_gera_outra(app, cliente, servicos, monkeypatch):
    criar_admin(cliente, servicos)
    u, email, prov = criar_usuario(cliente, "assistente")
    depois = relogio.agora() + timedelta(hours=73)
    monkeypatch.setattr(relogio, "agora", lambda: depois)
    r = TestClient(app, headers=APP).post("/api/auth/entrar", json={"email": email, "senha": prov})
    assert r.status_code == 401 and r.json()["erro"] == "e-mail ou senha incorretos"   # igual a senha errada
    entrar(cliente, "admin@example.com", SENHA_ADMIN)
    nova = cliente.post(f"/api/usuarios/{u['id']}/senha-provisoria").json()["senha_provisoria"]
    c = TestClient(app, headers=APP)
    assert entrar(c, email, nova)["trocar_senha"] is True


# ------------------------------------------------------------------ primeiro acesso
def test_primeiro_acesso_simultaneo_cria_um_admin_so(servicos):
    codigo = codigo_primeiro_acesso(servicos)
    resultados = []

    def criar(i):
        try:
            servicos.contas.criar_primeiro_admin(codigo, f"Admin {i}", f"admin{i}@example.com", SENHA_ADMIN)
            resultados.append("ok")
        except Exception as e:  # noqa: BLE001
            resultados.append(type(e).__name__)
    fios = [threading.Thread(target=criar, args=(i,)) for i in range(4)]
    for f in fios:
        f.start()
    for f in fios:
        f.join()
    assert resultados.count("ok") == 1
    with servicos.banco.leitura() as c:
        assert c.execute(text("SELECT COUNT(*) FROM usuarios WHERE papel = 'admin'")).scalar() == 1


def test_codigo_com_acento_nao_vira_erro_interno(cliente, servicos):
    r = cliente.post("/api/auth/primeiro-acesso", json={"codigo": "ÁÁÁÁÁÁ-ÁÁÁÁÁÁ-ÁÁÁÁÁÁ", "nome": "X",
                                                        "email": "x@example.com", "senha": SENHA_ADMIN})
    assert r.status_code == 422
    with pytest.raises(NaoAutorizado):
        servicos.contas.criar_primeiro_admin("ÁÁÁÁÁÁ-ÁÁÁÁÁÁ-ÁÁÁÁÁÁ", "X", "x@example.com", SENHA_ADMIN)


# ------------------------------------------------------------------ auditoria: âncora e chave
def test_apagar_o_fim_da_auditoria_e_detectado(servicos):
    a, t = servicos.auditoria, servicos.banco.t("auditoria")
    with servicos.banco.transacao() as c:
        for i in range(5):
            a.registrar(c, ator_tipo="sistema", ator_id=None, acao="teste", detalhe={"i": i})
    assert a.verificar()["ok"]
    with servicos.banco.transacao() as c:
        c.execute(t.delete().where(t.c.seq >= 4))
    v = a.verificar()
    assert not v["ok"] and "fim da cadeia faltando" in v["motivo"] and v["quebra_em"] == 4


def test_elo_quebrado_e_ancora_ausente(servicos):
    a, t = servicos.auditoria, servicos.banco.t("auditoria")
    with servicos.banco.transacao() as c:
        for i in range(3):
            a.registrar(c, ator_tipo="sistema", ator_id=None, acao="teste")
    with servicos.banco.transacao() as c:
        c.execute(update(t).where(t.c.seq == 2).values(hash_anterior="f" * 64))
    assert a.verificar()["motivo"] == "elo com o anterior quebrado"
    with servicos.banco.transacao() as c:
        c.execute(t.delete())
        for i in range(2):
            a.registrar(c, ator_tipo="sistema", ator_id=None, acao="teste")
    servicos.local.ancora_auditoria.unlink()
    assert a.verificar()["motivo"] == "âncora da auditoria ausente"


def test_rollback_nao_adianta_a_ancora(servicos):
    a = servicos.auditoria
    with servicos.banco.transacao() as c:
        a.registrar(c, ator_tipo="sistema", ator_id=None, acao="teste")
    with pytest.raises(RuntimeError), servicos.banco.transacao() as c:
        a.registrar(c, ator_tipo="sistema", ator_id=None, acao="teste")
        raise RuntimeError("falhou depois")
    assert a.verificar()["ok"]                                            # a âncora não foi para o 2


def test_chave_sumida_com_banco_cheio_o_app_nao_sobe(tmp_path, cliente, servicos):
    criar_admin(cliente, servicos)
    servicos.banco.fechar()
    (servicos.local.chaves / "auditoria.chave").unlink()
    with pytest.raises(chaves.ChaveAusente, match="restaure"):
        montar_servicos(servicos.local)


# ------------------------------------------------------------------ banco
def _esquema(conn):
    # por símbolos: o ALTER TABLE do SQLite reescreve o CREATE com outro espaçamento em volta de vírgulas e parênteses
    # e o RENAME (migração 0014) grava o nome da tabela entre aspas: CREATE TABLE "x" = CREATE TABLE x
    normal = lambda s: re.sub(r'^CREATE TABLE "(\w+)"', r"CREATE TABLE \1", re.sub(r"\s*([,()])\s*", r"\1", re.sub(   # noqa: E731
        r"\s+", " ", re.sub(r"--[^\n]*", "", s or ""))).strip())
    objetos = sorted((r[0], r[1], normal(r[2])) for r in conn.execute(
        "SELECT type, name, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' AND name <> 'alembic_version'"))
    dados = {t: conn.execute(f"SELECT * FROM {t} ORDER BY 1, 2").fetchall() for t in ("status_caso", "transicoes_status")}
    return objetos, dados


@SO_SQLITE
def test_migracoes_dao_as_mesmas_regras_e_dados_que_o_schema(servicos):
    direto = sqlite3.connect(":memory:")
    direto.executescript((RAIZ / "db" / "schema.sql").read_text(encoding="utf-8"))
    assert _esquema(sqlite3.connect(servicos.local.banco)) == _esquema(direto)


def test_leitura_nao_trava_quem_escreve(servicos):
    t = servicos.banco.t("areas")
    feito = []
    with servicos.banco.leitura() as c:
        c.execute(select(t)).all()

        def escrever():
            with servicos.banco.transacao() as w:
                w.execute(update(t).where(t.c.codigo == "civel").values(nome="Cível"))
            feito.append(True)
        f = threading.Thread(target=escrever)
        f.start()
        f.join(timeout=5)
    assert feito == [True]


def test_erro_do_banco_nao_leva_os_valores_para_o_log(servicos):
    assert servicos.banco.engine.hide_parameters is True


def test_sem_localappdata_o_app_recusa_em_vez_de_usar_o_onedrive(monkeypatch, tmp_path):
    monkeypatch.delenv("LOCALAPPDATA", raising=False)
    monkeypatch.delenv("JURIDICO_PASTA_DADOS", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    if os.name == "nt":
        with pytest.raises(RuntimeError, match="LOCALAPPDATA"):
            locais.padrao()
    else:                                                    # sessão 10: no Linux, a pasta de dados do usuário
        assert locais.padrao().raiz == Path.home() / ".local" / "share" / "AppAdvocacia"
    monkeypatch.setenv("JURIDICO_PASTA_DADOS", str(tmp_path / "volume"))   # contêiner/servidor: o volume próprio
    assert locais.padrao().raiz == tmp_path / "volume"


# ------------------------------------------------------------------ API: erro 500 com os cabeçalhos
def test_erro_interno_tem_os_cabecalhos_de_seguranca(cliente, servicos, monkeypatch):
    monkeypatch.setattr(servicos.contas, "primeiro_acesso_pendente", lambda: 1 / 0)
    r = TestClient(cliente.app, headers=APP, raise_server_exceptions=False).get("/api/auth/estado")
    assert r.status_code == 500 and r.headers["cache-control"] == "no-store" and "default-src" in r.headers["content-security-policy"]


def test_host_de_teste_so_com_hosts_extra(servicos):
    assert TestClient(criar_app(servicos)).get("/api/saude").status_code == 400


# ------------------------------------------------------------------ fluxo e casos
def test_analise_so_conclui_com_fontes_verificadas_ou_recusa(servicos):
    cid = servicos.casos.criar(Ator.sistema(), cliente_no_banco(servicos), "consumidor")
    t, an, af = servicos.banco.t("casos"), servicos.banco.t("analises"), servicos.banco.t("afirmacoes")
    with servicos.banco.transacao() as c:
        c.execute(update(t).where(t.c.id == cid).values(status="em_analise"))
        c.execute(insert(an).values(id="a1", caso_id=cid, versao=1, modelo="m", modelo_resposta="v", schema_valido=1,
                                    resposta_json=json.dumps({"recusa": None}), iniciada_em=relogio.iso(relogio.agora())))
        c.execute(insert(af).values(id="f1", analise_id="a1", codigo="A1", texto="t", fonte_id="cdc", artigo="art. 26"))
    with pytest.raises(fx.CondicaoNaoAtendida, match="pendente"):
        servicos.casos.mudar_status(Ator.sistema(), cid, "analise_concluida")
    assert servicos.casos.mudar_status(Ator.sistema(), cid, "pendente")["status"] == "pendente"
    with servicos.banco.transacao() as c:
        c.execute(update(t).where(t.c.id == cid).values(status="em_analise"))
        c.execute(update(an).where(an.c.id == "a1").values(resposta_json=json.dumps({"recusa": {"motivo": "fraude"}})))
    assert servicos.casos.mudar_status(Ator.sistema(), cid, "analise_concluida")["status"] == "analise_concluida"


def test_numero_do_caso_usa_o_ano_de_brasilia_e_o_maior_numero(servicos, monkeypatch):
    from datetime import datetime, timezone
    monkeypatch.setattr(relogio, "agora", lambda: datetime(2027, 1, 1, 1, 30, tzinfo=timezone.utc))   # 31/12 22h30 em Brasília
    cl = cliente_no_banco(servicos)
    a = servicos.casos.criar(Ator.sistema(), cl)
    with servicos.banco.leitura() as c:
        assert c.execute(select(servicos.banco.t("casos").c.numero_interno).where(servicos.banco.t("casos").c.id == a)).scalar() == "2026-000001"
    t = servicos.banco.t("casos")
    with servicos.banco.transacao() as c:
        c.execute(insert(t).values(id="x", numero_interno="2026-000010", cliente_id=cl, criado_em="2026-12-31T00:00:00Z",
                                   atualizado_em="2026-12-31T00:00:00Z"))
    b = servicos.casos.criar(Ator.sistema(), cl)
    with servicos.banco.leitura() as c:
        assert c.execute(select(t.c.numero_interno).where(t.c.id == b)).scalar() == "2026-000011"


def test_mudar_areas_muda_o_que_o_advogado_ve_e_editar_fica_registrado(app, cliente, servicos):
    criar_admin(cliente, servicos)
    u, email, prov = criar_usuario(cliente, "advogado", areas=("penal",))
    adv = entrar_com_senha_trocada(app, email, prov)
    cid = servicos.casos.criar(Ator.sistema(), cliente_no_banco(servicos), "consumidor")
    assert adv.get(f"/api/casos/{cid}").status_code == 404
    assert cliente.put(f"/api/usuarios/{u['id']}/areas", json={"areas": ["consumidor"]}).status_code == 200
    assert adv.get(f"/api/casos/{cid}").status_code == 200
    assert adv.post(f"/api/casos/{cid}/status", json={"para": "triagem"}).status_code == 200
    t = servicos.banco.t("acessos")
    with servicos.banco.leitura() as c:
        assert {r.acao for r in c.execute(select(t).where(t.c.caso_id == cid))} == {"ver", "editar"}
    assert cliente.put(f"/api/usuarios/{u['id']}/areas", json={"areas": []}).status_code == 200
    assert adv.get(f"/api/casos/{cid}").status_code == 404
