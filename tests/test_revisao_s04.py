"""Achados da revisão ECC da sessão 04 (segurança e código): cada teste prende uma correção."""
import os
import re
import time

from fastapi.testclient import TestClient
from sqlalchemy import select, update

from conftest import APP, SEGREDOS, SENHA_ADMIN, codigo_totp, criar_admin, criar_usuario, entrar
from juridico.casos_de_uso import segundo_fator as uc_fator
from juridico.dominio import documentos
from test_cadastro_e_segundo_fator import SENHA_CLIENTE, caixa, cadastrar, cpf, link_de_cadastro


# ------------------------------------------------------------------ cadastro confirmado pelo e-mail
def test_conta_so_nasce_pelo_link_e_o_link_vale_uma_vez(cliente, servicos):
    r = cadastrar(cliente, confirmar=False)
    assert r.status_code == 202
    assert cliente.post("/api/auth/entrar", json={"email": "cliente@example.com", "senha": SENHA_CLIENTE}).status_code == 401
    token = link_de_cadastro(servicos, "cliente@example.com")
    assert cliente.post("/api/auth/cadastro/confirmar", json={"token": token}).status_code == 200
    assert cliente.post("/api/auth/cadastro/confirmar", json={"token": token}).status_code == 401      # uso único
    assert cliente.post("/api/auth/entrar", json={"email": "cliente@example.com", "senha": SENHA_CLIENTE}).status_code == 200
    with servicos.banco.leitura() as c:
        assert c.execute(select(servicos.banco.t("cadastros_pendentes"))).first() is None   # os dados saem dali


def test_documento_de_outro_nao_cria_conta_e_quem_e_avisado_e_o_dono(cliente, servicos):
    doc = cpf()
    cadastrar(cliente, email="dono@example.com", documento=doc)
    cadastrar(cliente, email="intruso@example.com", documento=doc, confirmar=False)
    token = link_de_cadastro(servicos, "intruso@example.com")
    r = cliente.post("/api/auth/cadastro/confirmar", json={"token": token})
    assert r.status_code == 422 and "escritório" in r.json()["erro"]
    msgs = caixa(servicos)
    assert any(m.startswith("Para: dono@example.com") and "com o seu documento" in m for m in msgs)
    assert not any(m.startswith("Para: intruso@example.com") and "Tentativa" in m for m in msgs)


def test_email_que_ja_tem_conta_recebe_aviso_e_nao_link(cliente, servicos):
    cadastrar(cliente)
    antes = len(caixa(servicos))
    assert cadastrar(cliente, documento=cpf(), confirmar=False).status_code == 202
    nova = caixa(servicos)[antes:]
    assert len(nova) == 1 and "Tentativa de cadastro" in nova[0] and "#/confirmar-cadastro/" not in nova[0]


def test_cpf_com_digito_unicode_nao_passa():
    arabe = "".join(chr(0x0660 + int(d)) for d in "529982247") + "25"
    assert not documentos.cpf_valido(arabe)


# ------------------------------------------------------------------ link com endereço FIXO
def test_link_do_email_nao_usa_a_porta_do_cabecalho_host(cliente, servicos):
    cadastrar(cliente)
    cliente.post("/api/auth/esqueci", json={"email": "cliente@example.com"}, headers={"host": "127.0.0.1:9999"})
    link = [m for m in caixa(servicos) if "#/redefinir/" in m][-1]
    assert "127.0.0.1:9999" not in link and cliente.app.state.url_publica + "/#/redefinir/" in link


# ------------------------------------------------------------------ segundo fator: falhas seguidas e avisos
def test_dez_codigos_errados_seguidos_bloqueiam_o_totp_e_a_recuperacao_desbloqueia(app, cliente, servicos):
    criar_admin(cliente, servicos)
    t = servicos.banco.t("segundos_fatores")
    with servicos.banco.transacao() as c:
        c.execute(update(t).values(falhas=uc_fator.BLOQUEIO_TOTP - 1))
    c = TestClient(app, headers=APP)
    d = c.post("/api/auth/entrar", json={"email": "admin@example.com", "senha": SENHA_ADMIN}).json()["desafio"]
    r = c.post("/api/auth/segundo-fator", json={"desafio": d, "codigo": "000000"})
    assert r.status_code == 401 and "bloqueado" in r.json()["erro"]
    assert any("Código do aplicativo bloqueado" in m for m in caixa(servicos))
    r = c.post("/api/auth/segundo-fator", json={"desafio": d, "codigo": codigo_totp("admin@example.com")})
    assert r.status_code == 401                                   # nem o código certo do aplicativo entra
    rec = SEGREDOS["admin@example.com"]["codigos"][0]
    assert c.post("/api/auth/segundo-fator", json={"desafio": d, "codigo": rec}).status_code == 200
    with servicos.banco.leitura() as cx:
        assert cx.execute(select(t.c.falhas)).scalar() == 0         # a recuperação zera o contador


def test_senha_certa_e_codigo_errado_avisa_uma_vez_por_janela(app, cliente, servicos):
    criar_admin(cliente, servicos)
    c = TestClient(app, headers=APP)
    for _ in range(2):
        d = c.post("/api/auth/entrar", json={"email": "admin@example.com", "senha": SENHA_ADMIN}).json()["desafio"]
        c.post("/api/auth/segundo-fator", json={"desafio": d, "codigo": "000000"})
    assert sum("Código do aplicativo errado" in m for m in caixa(servicos)) == 1


def test_codigo_com_digito_unicode_nao_derruba_o_servidor(app, cliente, servicos):
    criar_admin(cliente, servicos)
    c = TestClient(app, headers=APP)
    d = c.post("/api/auth/entrar", json={"email": "admin@example.com", "senha": SENHA_ADMIN}).json()["desafio"]
    assert c.post("/api/auth/segundo-fator", json={"desafio": d, "codigo": "١٢٣٤٥٦"}).status_code == 401


def test_desafio_morre_quando_a_senha_e_redefinida(app, cliente, servicos):
    criar_admin(cliente, servicos)
    atacante = TestClient(app, headers=APP)
    d = atacante.post("/api/auth/entrar", json={"email": "admin@example.com", "senha": SENHA_ADMIN}).json()["desafio"]
    cliente.post("/api/auth/esqueci", json={"email": "admin@example.com"})
    token = re.search(r"#/redefinir/([\w-]+)", [m for m in caixa(servicos) if "#/redefinir/" in m][-1]).group(1)
    assert cliente.post("/api/auth/redefinir", json={"token": token, "nova": "outra frase longa e bem nova"}).status_code == 200
    r = atacante.post("/api/auth/segundo-fator", json={"desafio": d, "codigo": codigo_totp("admin@example.com")})
    assert r.status_code == 401


def test_admin_nao_zera_o_fator_de_outro_admin_pela_tela(app, cliente, servicos):
    criar_admin(cliente, servicos)
    u, email, prov = criar_usuario(cliente, "admin", areas=())
    assert cliente.post(f"/api/usuarios/{u['id']}/zerar-segundo-fator").status_code == 403


# ------------------------------------------------------------------ limites que não travam todo mundo
def test_enxurrada_de_esqueci_nao_trava_o_login(app, cliente, servicos):
    criar_admin(cliente, servicos)
    anon = TestClient(app, headers=APP)
    for i in range(31):
        anon.post("/api/auth/esqueci", json={"email": f"x{i}@example.com"})
    r = anon.post("/api/auth/entrar", json={"email": "admin@example.com", "senha": SENHA_ADMIN})
    assert r.status_code == 200


def test_links_invalidos_nao_travam_a_redefinicao_dos_outros(cliente, servicos):
    cadastrar(cliente)
    for _ in range(6):
        assert cliente.post("/api/auth/redefinir", json={"token": "x" * 43, "nova": "y" * 20}).status_code == 401
    cliente.post("/api/auth/esqueci", json={"email": "cliente@example.com"})
    token = re.search(r"#/redefinir/([\w-]+)", [m for m in caixa(servicos) if "#/redefinir/" in m][-1]).group(1)
    assert cliente.post("/api/auth/redefinir", json={"token": token, "nova": "frase nova e comprida aqui"}).status_code == 200


def test_equipe_nao_usa_o_email_de_um_cliente(cliente, servicos):
    cadastrar(TestClient(cliente.app, headers=APP), email="ana@example.com")
    criar_admin(cliente, servicos)
    r = cliente.post("/api/usuarios", json={"nome": "Ana", "email": "ana@example.com", "papel": "assistente"})
    assert r.status_code == 422 and "cliente" in r.json()["erro"]


# ------------------------------------------------------------------ caixa de saída local
def test_caixa_de_saida_guarda_por_7_dias_e_esquece_um_email(servicos):
    pasta = servicos.local.raiz / "caixa-de-saida"
    pasta.mkdir(parents=True, exist_ok=True)
    velha = pasta / "19990101-000000-000000-000000-aaaaaa.txt"
    velha.write_text("Para: velho@example.com\nAssunto: x\n\ny\n", encoding="utf-8")
    antigo = time.time() - 8 * 86400
    os.utime(velha, (antigo, antigo))
    servicos.contas.enviar("a@example.com", "teste", "corpo")
    servicos.contas.enviar("b@example.com", "teste", "corpo")
    servicos.contas.aguardar_mensagens()
    assert not velha.exists()
    servicos.contas.esquecer_mensagens("a@example.com")
    assert [m.splitlines()[0] for m in caixa(servicos)] == ["Para: b@example.com"]


def test_anonimizar_tira_as_copias_antigas_da_caixa_de_saida(app, cliente, servicos):
    c = TestClient(app, headers=APP)
    cadastrar(c, email="sai@example.com")
    entrar(c, "sai@example.com", SENHA_CLIENTE)
    p = c.post("/api/eu/pedidos", json={"tipo": "exclusao"}).json()
    criar_admin(cliente, servicos)
    assert cliente.post(f"/api/lgpd/pedidos/{p['id']}/concluir", json={"status": "atendido"}).status_code == 200
    para_ela = [m for m in caixa(servicos) if m.startswith("Para: sai@example.com")]
    assert len(para_ela) == 1 and "art. 16" in para_ela[0]           # só o aviso final, que diz o que ficou retido
