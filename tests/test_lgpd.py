"""LGPD: o titular vê, exporta, consente/revoga e pede; o escritório atende (e a exclusão anonimiza a conta)."""
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from conftest import APP, criar_admin, entrar
from juridico.casos_de_uso import privacidade as uc
from juridico.infra import relogio
from test_cadastro_e_segundo_fator import SENHA_CLIENTE, caixa, cadastrar, cpf

EMAIL = "titular@example.com"


def cliente_logado(app, doc=None):
    c = TestClient(app, headers=APP)
    assert cadastrar(c, email=EMAIL, documento=doc or cpf(), aceite_ia=True, telefone="41 3333-0000").status_code == 202
    entrar(c, EMAIL, SENHA_CLIENTE)
    return c


def test_titular_ve_e_exporta_os_proprios_dados(app, cliente, servicos):
    doc = cpf()
    c = cliente_logado(app, doc)
    d = c.get("/api/eu/dados").json()
    assert d["nome"] == "Cliente Teste" and d["email"] == EMAIL and d["telefone"] == "41 3333-0000"
    assert d["documento"].endswith(doc[-2:]) and doc not in d["documento"]           # mascarado na tela
    assert {x["finalidade"] for x in d["consentimentos"]} == {"atendimento_juridico", "analise_por_ia"}
    r = c.get("/api/eu/exportar")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"] and r.json()["documento"] == doc
    assert r.headers["cache-control"] == "no-store"
    with servicos.banco.leitura() as cx:
        acoes = [x.acao for x in cx.execute(select(servicos.banco.t("auditoria")))]
    assert "lgpd.viu_dados" in acoes and "lgpd.exportou_dados" in acoes
    criar_admin(cliente, servicos)
    assert cliente.get("/api/eu/dados").json()["codigo"] == "papel"                   # a equipe não usa isto


def test_consentimento_de_ia_se_retira_e_se_da_de_novo(app, servicos):
    c = cliente_logado(app)
    cid = c.get("/api/auth/estado").json()["usuario"]["id"]
    assert servicos.privacidade.consentimento_ativo(cid, "analise_por_ia")
    r = c.post("/api/eu/consentimentos", json={"finalidade": "analise_por_ia", "aceito": False})
    assert r.status_code == 200 and not servicos.privacidade.consentimento_ativo(cid, "analise_por_ia")
    assert any(x["revogado_em"] for x in r.json()["consentimentos"] if x["finalidade"] == "analise_por_ia")
    c.post("/api/eu/consentimentos", json={"finalidade": "analise_por_ia", "aceito": True})
    assert servicos.privacidade.consentimento_ativo(cid, "analise_por_ia")
    assert c.post("/api/eu/consentimentos", json={"finalidade": "atendimento_juridico", "aceito": False}).status_code == 422


def test_pedido_tem_prazo_de_15_dias_e_o_admin_atende_ou_nega_com_motivo(app, cliente, servicos):
    c = cliente_logado(app)
    assert c.post("/api/eu/pedidos", json={"tipo": "correcao"}).status_code == 422        # correção diz o quê
    assert c.post("/api/eu/pedidos", json={"tipo": "apagar tudo"}).status_code == 422
    p = c.post("/api/eu/pedidos", json={"tipo": "correcao", "detalhe": "o telefone mudou"}).json()
    dias = relogio.de_iso(p["responder_ate"]) - relogio.de_iso(p["recebido_em"])
    assert dias == timedelta(days=uc.PRAZO_DIAS) and p["status"] == "aberto"
    assert c.get("/api/lgpd/pedidos").status_code == 403
    criar_admin(cliente, servicos)
    abertos = cliente.get("/api/lgpd/pedidos").json()["pedidos"]
    assert len(abertos) == 1 and abertos[0]["detalhe"] == "o telefone mudou" and abertos[0]["atrasado"] is False
    url = f"/api/lgpd/pedidos/{p['id']}/concluir"
    assert cliente.post(url, json={"status": "negado_com_motivo"}).status_code == 422       # negar exige motivo
    assert cliente.post(url, json={"status": "negado_com_motivo", "motivo": "faltou o número novo"}).status_code == 200
    assert cliente.post(url, json={"status": "atendido"}).status_code == 422              # já concluído
    assert any("faltou o número novo" in m for m in caixa(servicos))
    assert c.get("/api/eu/dados").json()["pedidos"][0]["status"] == "negado_com_motivo"


def test_exclusao_atendida_anonimiza_a_conta(app, cliente, servicos):
    doc = cpf()
    c = cliente_logado(app, doc)
    cid = c.get("/api/auth/estado").json()["usuario"]["id"]
    p = c.post("/api/eu/pedidos", json={"tipo": "exclusao"}).json()
    criar_admin(cliente, servicos)
    r = cliente.post(f"/api/lgpd/pedidos/{p['id']}/concluir", json={"status": "atendido"})
    assert r.status_code == 200 and r.json()["anonimizado"] is True
    assert c.get("/api/auth/estado").json()["logado"] is False                           # a sessão caiu
    anon = TestClient(app, headers=APP)
    assert anon.post("/api/auth/entrar", json={"email": EMAIL, "senha": SENHA_CLIENTE}).status_code == 401
    cl = servicos.banco.t("clientes")
    with servicos.banco.leitura() as cx:
        linha = cx.execute(select(cl).where(cl.c.id == cid)).one()
        fatores = cx.execute(select(servicos.banco.t("segundos_fatores"))
                             .where(servicos.banco.t("segundos_fatores").c.titular_id == cid)).all()
    assert linha.anonimizado_em and linha.email_hmac is None and linha.senha_hash is None and linha.telefone_cifrado is None
    assert linha.documento_final == "--" and not fatores
    assert any("exclusao foi atendido" in m for m in caixa(servicos))                    # avisado antes de apagar o e-mail
    assert cadastrar(anon, email=EMAIL, documento=doc).status_code == 202                 # pode voltar a ser cliente
    with servicos.banco.leitura() as cx:
        assert len(cx.execute(select(cl).where(cl.c.anonimizado_em.is_(None))).all()) == 1


def test_bloqueio_e_compartilhamento_sao_pedidos_do_titular(app, cliente, servicos):
    """Sessão 18: LGPD art. 18, IV (bloqueio) e VII (com quem os dados foram compartilhados), que o termo já promete.
    O escritório decide e responde como nos outros pedidos; na resposta sobre compartilhamento, dizer com quem é
    obrigatório, e o texto vai para o titular."""
    c = cliente_logado(app)
    b = c.post("/api/eu/pedidos", json={"tipo": "bloqueio", "detalhe": "suspender o uso do meu telefone"})
    s = c.post("/api/eu/pedidos", json={"tipo": "compartilhamento"})
    assert b.status_code == 201 and s.status_code == 201
    assert {p["tipo"] for p in c.get("/api/eu/dados").json()["pedidos"]} == {"bloqueio", "compartilhamento"}
    criar_admin(cliente, servicos)
    url = f"/api/lgpd/pedidos/{s.json()['id']}/concluir"
    assert cliente.post(url, json={"status": "atendido"}).status_code == 422             # atender = dizer com quem
    resposta = "Só com o cartório do 1º ofício, para o registro do imóvel"
    assert cliente.post(url, json={"status": "atendido", "motivo": resposta}).status_code == 200
    assert any(resposta in m for m in caixa(servicos))
    r = cliente.post(f"/api/lgpd/pedidos/{b.json()['id']}/concluir", json={"status": "atendido"})
    assert r.status_code == 200 and r.json()["anonimizado"] is False                      # bloqueio não anonimiza
    pedidos = {p["tipo"]: p for p in c.get("/api/eu/dados").json()["pedidos"]}
    assert pedidos["compartilhamento"]["motivo"] == resposta and pedidos["bloqueio"]["status"] == "atendido"
