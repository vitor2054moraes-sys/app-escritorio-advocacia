"""Contas, sessões, segurança da API, política de acesso, sigilo por área e o fluxo pela API."""
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select

from conftest import (APP, SENHA_ADMIN, SENHA_NOVA, cadastrar_fator, cliente_no_banco, codigo_primeiro_acesso, criar_admin,
                      criar_usuario, entrar, entrar_com_senha_trocada)
from juridico import config
from juridico.api import app as modulo_app, politica
from juridico.casos_de_uso.casos import Ator
from juridico.dominio import fluxo as fx
from juridico.infra import relogio


# ------------------------------------------------------------------ segurança da API
def test_cabecalhos_host_outro_site_e_csrf(app, cliente):
    r = cliente.get("/api/saude")
    assert r.status_code == 200 and r.headers["x-frame-options"] == "DENY" and r.headers["cache-control"] == "no-store"
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert TestClient(app, base_url="http://site-malicioso.example").get("/api/saude").status_code == 400
    assert cliente.get("/api/saude", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    sem_cabecalho = TestClient(app)
    assert sem_cabecalho.post("/api/auth/entrar", json={"email": "a@example.com", "senha": "x"}).status_code == 403
    assert cliente.get("/api/nao-existe").status_code == 404


def test_erro_de_validacao_nao_devolve_o_que_foi_enviado(cliente):
    r = cliente.post("/api/auth/entrar", json={"email": "a@example.com", "senha": "segredo-" * 40})
    assert r.status_code == 422 and "segredo" not in r.text and r.json()["campos"] == ["senha"]


def test_toda_rota_tem_politica_e_a_checagem_nao_e_vazia(app):
    rotas = politica.rotas_api(app, modulo_app.ROTEADORES)
    assert len(rotas) >= 18
    assert politica.conferir(app, modulo_app.ROTEADORES) == []


def test_app_nao_sobe_com_rota_sem_politica(servicos, monkeypatch):
    from fastapi import APIRouter
    solta = APIRouter(prefix="/api")

    @solta.get("/esquecida")
    def esquecida():
        return {}
    monkeypatch.setattr(modulo_app, "ROTEADORES", modulo_app.ROTEADORES + (solta,))
    with pytest.raises(RuntimeError, match="esquecida"):
        modulo_app.criar_app(servicos)


def test_sem_login_tudo_que_nao_e_publico_responde_401(app, cliente):
    for r in politica.rotas_api(app, modulo_app.ROTEADORES):
        p = politica.politica_da_rota(r)
        if p.publica or "{resto:path}" in r.path:
            continue
        caminho = r.path.replace("{uid}", "x").replace("{cid}", "x")
        metodo = sorted(r.methods)[0]
        resp = cliente.request(metodo, caminho, json={})
        assert resp.status_code == 401, (metodo, caminho, resp.status_code)


# ------------------------------------------------------------------ primeiro acesso e contas
def test_primeiro_acesso_uso_unico_e_com_limite(cliente, servicos):
    assert cliente.get("/api/auth/estado").json()["primeiro_acesso_pendente"] is True
    ruim = {"codigo": "000000-000000-000000", "nome": "X", "email": "x@example.com", "senha": SENHA_ADMIN}
    assert cliente.post("/api/auth/primeiro-acesso", json=ruim).status_code == 401
    criar_admin(cliente, servicos)
    assert not servicos.local.primeiro_acesso.exists()
    assert cliente.get("/api/auth/estado").json()["primeiro_acesso_pendente"] is False
    de_novo = {**ruim, "codigo": "ABCDEF-ABCDEF-ABCDEF"}
    assert cliente.post("/api/auth/primeiro-acesso", json=de_novo).status_code == 401


def test_primeiro_acesso_bloqueia_depois_de_muitas_tentativas(cliente, servicos):
    ruim = {"codigo": "000000-000000-000000", "nome": "X", "email": "x@example.com", "senha": SENHA_ADMIN}
    for _ in range(config.LOGIN_MAX_FALHAS):
        assert cliente.post("/api/auth/primeiro-acesso", json=ruim).status_code == 401
    certo = {**ruim, "codigo": codigo_primeiro_acesso(servicos)}
    assert cliente.post("/api/auth/primeiro-acesso", json=certo).status_code == 429   # nem o certo passa agora


def test_senha_fraca_recusada_no_primeiro_acesso(cliente, servicos):
    r = cliente.post("/api/auth/primeiro-acesso", json={"codigo": codigo_primeiro_acesso(servicos), "nome": "Admin",
                                                        "email": "admin@example.com", "senha": "curta"})
    assert r.status_code == 422 and "caracteres" in r.json()["erro"]


def test_entrar_nao_revela_quem_tem_conta(app, cliente, servicos):
    criar_admin(cliente, servicos)
    anonimo = TestClient(app, headers=APP)
    a = anonimo.post("/api/auth/entrar", json={"email": "admin@example.com", "senha": "errada errada errada"})
    b = anonimo.post("/api/auth/entrar", json={"email": "ninguem@example.com", "senha": "errada errada errada"})
    assert a.status_code == b.status_code == 401 and a.json() == b.json()
    for email in ("admin@example.com", "ninguem@example.com"):
        for _ in range(config.LOGIN_MAX_FALHAS - 1):
            anonimo.post("/api/auth/entrar", json={"email": email, "senha": "errada errada errada"})
    a = anonimo.post("/api/auth/entrar", json={"email": "admin@example.com", "senha": SENHA_ADMIN})   # até a certa
    b = anonimo.post("/api/auth/entrar", json={"email": "ninguem@example.com", "senha": "x"})
    assert a.status_code == b.status_code == 429 and a.json() == b.json()


def test_usuario_novo_troca_a_senha_provisoria_antes_de_tudo(app, cliente, servicos):
    criar_admin(cliente, servicos)
    u, email, provisoria = criar_usuario(cliente, "advogado")
    assert u["trocar_senha"] is True
    c = TestClient(app, headers=APP)
    entrar(c, email, provisoria)
    assert c.get("/api/areas").json()["codigo"] == "trocar_senha"
    assert c.post("/api/auth/trocar-senha", json={"atual": provisoria, "nova": "curta"}).status_code == 422
    assert c.post("/api/auth/trocar-senha", json={"atual": "errada", "nova": SENHA_NOVA}).status_code == 401
    assert c.post("/api/auth/trocar-senha", json={"atual": provisoria, "nova": SENHA_NOVA}).status_code == 200
    assert c.get("/api/areas").json()["codigo"] == "cadastrar_segundo_fator"     # e depois, o segundo fator
    cadastrar_fator(c, email)
    assert c.get("/api/areas").status_code == 200


def test_so_admin_gerencia_e_advogado_precisa_de_oab(app, cliente, servicos):
    criar_admin(cliente, servicos)
    r = cliente.post("/api/usuarios", json={"nome": "Sem OAB", "email": "s@example.com", "papel": "advogado"})
    assert r.status_code == 422 and "OAB" in r.json()["erro"]
    assert cliente.post("/api/usuarios", json={"nome": "X", "email": "s@example.com", "papel": "assistente",
                                               "areas": ["astrologia"]}).status_code == 422
    _, email, prov = criar_usuario(cliente, "advogado")
    adv = entrar_com_senha_trocada(app, email, prov)
    assert adv.get("/api/usuarios").status_code == 403
    assert adv.post("/api/usuarios", json={"nome": "X", "email": "y@example.com", "papel": "admin"}).status_code == 403
    assert cliente.post("/api/usuarios", json={"nome": "Dup", "email": email, "papel": "assistente"}).status_code == 422
    lista = cliente.get("/api/usuarios").json()["usuarios"]
    assert {x["papel"] for x in lista} == {"admin", "advogado"}
    assert all("senha_hash" not in x for x in lista) and prov not in str(lista)


def test_desativar_derruba_a_sessao(app, cliente, servicos):
    criar_admin(cliente, servicos)
    u, email, prov = criar_usuario(cliente, "assistente")
    c = entrar_com_senha_trocada(app, email, prov)
    assert cliente.post(f"/api/usuarios/{u['id']}/desativar").status_code == 200
    assert c.get("/api/areas").status_code == 401
    assert TestClient(app, headers=APP).post("/api/auth/entrar", json={"email": email, "senha": SENHA_NOVA}).status_code == 401
    eu = cliente.get("/api/auth/estado").json()["usuario"]["id"]
    assert cliente.post(f"/api/usuarios/{eu}/desativar").status_code == 422


def test_sessao_expira_por_inatividade(app, cliente, servicos, monkeypatch):
    criar_admin(cliente, servicos)
    assert cliente.get("/api/usuarios").status_code == 200
    depois = relogio.agora() + timedelta(minutes=config.SESSAO_INATIVIDADE_MIN + 1)
    monkeypatch.setattr(relogio, "agora", lambda: depois)
    assert cliente.get("/api/usuarios").status_code == 401


def test_sair_encerra_e_trocar_senha_derruba_as_outras_sessoes(app, cliente, servicos):
    criar_admin(cliente, servicos)
    outra = TestClient(app, headers=APP)
    entrar(outra, "admin@example.com", SENHA_ADMIN)
    r = cliente.post("/api/auth/trocar-senha", json={"atual": SENHA_ADMIN, "nova": SENHA_NOVA})
    assert r.status_code == 200
    assert outra.get("/api/usuarios").status_code == 401                    # a outra sessão caiu
    assert cliente.get("/api/usuarios").status_code == 200                  # a de quem trocou continua
    assert cliente.post("/api/auth/sair").status_code == 200
    assert cliente.get("/api/usuarios").status_code == 401


# ------------------------------------------------------------------ casos: sigilo e fluxo
@pytest.fixture
def equipe(app, cliente, servicos):
    criar_admin(cliente, servicos)
    _, e1, p1 = criar_usuario(cliente, "advogado", areas=("consumidor",))
    _, e2, p2 = criar_usuario(cliente, "advogado", areas=("penal",))
    _, e3, p3 = criar_usuario(cliente, "assistente", areas=("consumidor",))
    return {"admin": cliente, "adv_consumidor": entrar_com_senha_trocada(app, e1, p1),
            "adv_penal": entrar_com_senha_trocada(app, e2, p2), "assistente": entrar_com_senha_trocada(app, e3, p3)}


def _caso(servicos, area="consumidor", status=None):
    cid = servicos.casos.criar(Ator.sistema(), cliente_no_banco(servicos), area)
    if status:
        from sqlalchemy import update
        t = servicos.banco.t("casos")
        with servicos.banco.transacao() as c:
            c.execute(update(t).where(t.c.id == cid).values(status=status))
    return cid


def test_sigilo_outra_area_nao_ve_admin_ve_tudo_e_tudo_fica_registrado(equipe, servicos):
    cid = _caso(servicos)
    assert equipe["adv_penal"].get(f"/api/casos/{cid}").status_code == 404     # outra área: nem sabe que existe
    assert equipe["admin"].get(f"/api/casos/{cid}").status_code == 200         # acesso total (decisão do usuário)
    r = equipe["assistente"].get(f"/api/casos/{cid}")
    assert r.status_code == 200 and r.json()["status"] == "rascunho"
    assert [c["id"] for c in equipe["admin"].get("/api/casos").json()["casos"]] == [cid]
    assert equipe["adv_penal"].get("/api/casos").json()["casos"] == []
    t_ac, t_au = servicos.banco.t("acessos"), servicos.banco.t("auditoria")
    with servicos.banco.leitura() as c:
        acessos = c.execute(select(t_ac).where(t_ac.c.caso_id == cid)).all()
        negados = c.execute(select(t_au).where(t_au.c.acao == "caso.acesso_negado")).all()
    assert len(acessos) == 2 and {a.acao for a in acessos} == {"ver"}
    assert len(negados) == 1 and negados[0].caso_id == cid


def test_fluxo_pela_api_nao_pula_etapa_e_exige_condicoes(equipe, servicos):
    adv = equipe["adv_consumidor"]
    cid = _caso(servicos)
    assert adv.post(f"/api/casos/{cid}/status", json={"para": "aprovado"}).status_code == 409      # pulo
    assert adv.post(f"/api/casos/{cid}/status", json={"para": "triagem"}).json()["status"] == "triagem"
    servicos.casos.mudar_status(Ator.sistema(), cid, "aguardando_documentos")
    with pytest.raises(fx.CondicaoNaoAtendida) as e:
        servicos.casos.mudar_status(Ator.sistema(), cid, "documentos_completos")
    assert "checklist" in str(e.value)
    d = servicos.banco.t("documentos_exigidos")
    with servicos.banco.transacao() as c:
        for cod, st in (("identidade", "validado"), ("comprovante_residencia", "recebido")):
            c.execute(insert(d).values(id=str(uuid.uuid4()), caso_id=cid, codigo=cod, obrigatorio=1, origem="area",
                                       status=st, atualizado_em=relogio.iso(relogio.agora())))
    with pytest.raises(fx.CondicaoNaoAtendida) as e:
        servicos.casos.mudar_status(Ator.sistema(), cid, "documentos_completos")
    assert "1 documento" in str(e.value)
    assert adv.post(f"/api/casos/{cid}/status", json={"para": "encerrado"}).status_code == 422     # exige motivo
    fim = adv.post(f"/api/casos/{cid}/status", json={"para": "encerrado", "motivo": "cliente desistiu"})
    assert fim.status_code == 200
    historico = adv.get(f"/api/casos/{cid}").json()["historico"]
    assert [(h["de"], h["para"]) for h in historico] == [("rascunho", "triagem"), ("triagem", "aguardando_documentos"),
                                                         ("aguardando_documentos", "encerrado")]
    assert equipe["admin"].get("/api/auditoria/verificar").json()["ok"] is True


def test_aprovar_exige_fontes_verificadas_e_enviar_exige_revisao(equipe, servicos):
    """Desde a sessão 11 (módulo 4) aprovar e enviar são passos da REVISÃO (registram quem decidiu); a rota genérica
    recusa. As condições do domínio continuam: sem análise não aprova, com fonte pendente não aprova, sem revisão
    aprovada nada vai ao cliente."""
    adv, assistente = equipe["adv_consumidor"], equipe["assistente"]
    cid = _caso(servicos, status="em_revisao")
    r = adv.post(f"/api/casos/{cid}/status", json={"para": "aprovado"})
    assert r.status_code == 409 and "revisão" in r.json()["erro"]
    r = adv.post(f"/api/casos/{cid}/revisao/aprovar", json={})
    assert r.status_code == 422 and "não há análise" in r.json()["erro"]
    an, af = servicos.banco.t("analises"), servicos.banco.t("afirmacoes")
    with servicos.banco.transacao() as c:
        c.execute(insert(an).values(id="an1", caso_id=cid, versao=1, modelo="m", modelo_resposta="v", schema_valido=1,
                                    resposta_json="{}", iniciada_em=relogio.iso(relogio.agora())))
        c.execute(insert(af).values(id="af1", analise_id="an1", codigo="A1", texto="t", fonte_id="cdc", artigo="art. 26",
                                    verificacao="pendente"))
    r = adv.post(f"/api/casos/{cid}/revisao/aprovar", json={})
    assert r.status_code == 409 and r.json()["problemas"] == ["1 afirmação(ões) sem fonte verificada"]
    assert assistente.post(f"/api/casos/{cid}/revisao/aprovar", json={}).status_code == 403
    assert equipe["admin"].post(f"/api/casos/{cid}/revisao/aprovar", json={}).status_code == 403   # ato de advogado
    r = adv.post(f"/api/casos/{cid}/afirmacoes/A1/conferencia",
                 json={"decisao": "verificada", "url": "https://www.planalto.gov.br/ccivil_03/leis/l8078compilado.htm"})
    assert r.status_code == 200 and r.json()["analise"]["afirmacoes"][0]["verificacao"] == "verificada"
    assert adv.post(f"/api/casos/{cid}/revisao/aprovar", json={}).json()["status"] == "aprovado"
    r = adv.post(f"/api/casos/{cid}/status", json={"para": "enviado_cliente"})
    assert r.status_code == 409 and "revisão" in r.json()["erro"]
    r = adv.post(f"/api/casos/{cid}/enviar", json={"texto": "Olá. Concluímos a análise do seu caso."})
    assert r.status_code == 200 and r.json()["status"] == "enviado_cliente"


def test_fluxo_e_areas_pela_api(equipe):
    f = equipe["assistente"].get("/api/fluxo").json()["transicoes"]
    assert {"de": "em_revisao", "para": "aprovado"}.items() <= next(t for t in f if t["para"] == "aprovado").items()
    assert len(equipe["assistente"].get("/api/areas").json()["areas"]) == 12


def test_linha_de_comando_auditoria(tmp_path, monkeypatch, capsys):
    from juridico import __main__ as cli, locais
    monkeypatch.setattr(locais, "padrao", lambda: locais.Local(tmp_path / "cli"))
    assert cli.main(["auditoria"]) == 0
    assert '"ok": true' in capsys.readouterr().out


# ------------------------------------------------------------------ guia de primeiro acesso (sessão 17)
def test_guia_marcado_na_conta_e_nao_no_navegador(app, cliente, servicos):
    criar_admin(cliente, servicos)
    estado = lambda c: c.get("/api/auth/estado").json()["usuario"]["guia_visto"]
    assert estado(cliente) is False
    assert cliente.post("/api/auth/guia-visto").status_code == 200
    assert estado(cliente) is True
    outro = TestClient(app, headers=APP)                       # outro navegador, mesma conta: já viu
    entrar(outro, "admin@example.com", SENHA_ADMIN)
    assert estado(outro) is True
    g = servicos.banco.t("guias_vistos")
    with servicos.banco.leitura() as c:
        antes = c.execute(select(g)).all()
    assert outro.post("/api/auth/guia-visto").status_code == 200   # repetir não muda a data nem duplica
    with servicos.banco.leitura() as c:
        assert c.execute(select(g)).all() == antes and len(antes) == 1
    assert antes[0].titular_tipo == "usuario" and set(antes[0]._mapping) == {"titular_tipo", "titular_id", "visto_em"}
    _, email, prov = criar_usuario(cliente)                    # outra conta continua sem
    c2 = entrar_com_senha_trocada(app, email, prov)
    assert estado(c2) is False
    _, email3, prov3 = criar_usuario(cliente, papel="assistente")   # com pendência (senha provisória) não marca
    c3 = TestClient(app, headers=APP)
    entrar(c3, email3, prov3)
    assert c3.post("/api/auth/guia-visto").status_code == 403
    sem_chave = TestClient(app, headers=APP)                   # sem sessão: 401
    assert sem_chave.post("/api/auth/guia-visto").status_code == 401


def test_guia_do_usuario_nao_vale_para_cliente_com_o_mesmo_id(servicos):
    from juridico.casos_de_uso.contas import Usuario
    u = Usuario("mesmo-id", "x", "admin", False, frozenset(), False)
    cli = Usuario("mesmo-id", "x", "cliente", False, frozenset(), False)
    servicos.contas.marcar_guia(u)
    with servicos.banco.leitura() as c:
        assert servicos.contas._guia_visto(c, "usuario", "mesmo-id") is True
        assert servicos.contas._guia_visto(c, "cliente", "mesmo-id") is False
    servicos.contas.marcar_guia(cli)
    with servicos.banco.leitura() as c:
        assert servicos.contas._guia_visto(c, "cliente", "mesmo-id") is True
