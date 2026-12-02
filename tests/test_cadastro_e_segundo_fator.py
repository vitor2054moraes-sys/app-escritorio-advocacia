"""Cadastro do cliente, "esqueci a senha" e o segundo fator (TOTP + códigos de recuperação)."""
import re
import secrets
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from conftest import (APP, SEGREDOS, SENHA_ADMIN, cadastrar_fator, codigo_totp, criar_admin, criar_usuario, entrar,
                      entrar_com_senha_trocada)
from juridico import __main__ as cli
from juridico import config
from juridico.casos_de_uso import contas as uc
from juridico.dominio import documentos
from juridico.infra import relogio, totp

SENHA_CLIENTE = "pipoca doce na janela do vizinho"


def cpf() -> str:
    base = "".join(str(secrets.randbelow(10)) for _ in range(9))
    d1 = documentos._dv(base, list(range(10, 1, -1)))
    return base + str(d1) + str(documentos._dv(base + str(d1), list(range(11, 1, -1))))


def caixa(servicos) -> list[str]:
    servicos.contas.aguardar_mensagens()          # as mensagens saem por uma fila em segundo plano
    pasta = servicos.local.raiz / "caixa-de-saida"
    return [a.read_text(encoding="utf-8") for a in sorted(pasta.glob("*.txt"))] if pasta.exists() else []


def link_de_cadastro(servicos, email) -> str | None:
    """O token do último link de confirmação mandado para este e-mail (None se não houve)."""
    tokens = [re.search(r"#/confirmar-cadastro/([\w-]+)", m).group(1) for m in caixa(servicos)
              if m.startswith(f"Para: {email}") and "#/confirmar-cadastro/" in m]
    return tokens[-1] if tokens else None


def cadastrar(cliente, email="cliente@example.com", documento=None, confirmar=True, **extra):
    """Cadastro como a pessoa faz: o formulário e, com `confirmar`, o link que chegou no e-mail."""
    corpo = {"tipo": "pf", "nome": "Cliente Teste", "email": email, "documento": documento or cpf(),
             "senha": SENHA_CLIENTE, "aceite_atendimento": True, "aceite_ia": False, **extra}
    r = cliente.post("/api/auth/cadastro", json=corpo)
    if confirmar and r.status_code == 202:
        token = link_de_cadastro(cliente.app.state.servicos, email)
        if token:
            cliente.post("/api/auth/cadastro/confirmar", json={"token": token})
    return r


# ------------------------------------------------------------------ peças puras
def test_cpf_e_cnpj_pelos_digitos():
    assert documentos.cpf_valido("529.982.247-25") and not documentos.cpf_valido("529.982.247-24")
    assert not documentos.cpf_valido("111.111.111-11") and not documentos.cpf_valido("123")
    assert documentos.cnpj_valido("11.222.333/0001-81") and not documentos.cnpj_valido("11.222.333/0001-80")
    assert documentos.validar("pf", "529.982.247-25") == "52998224725"
    with pytest.raises(ValueError, match="CNPJ"):
        documentos.validar("pj", "00.000.000/0000-00")
    with pytest.raises(ValueError):
        documentos.validar("xx", "1")


def test_totp_bate_com_a_rfc_6238_e_nao_repete():
    segredo = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"          # "12345678901234567890" (vetor de teste da RFC)
    assert totp.codigo(segredo, totp.passo_de(59)) == "287082"
    assert totp.codigo(segredo, totp.passo_de(1111111109)) == "081804"
    passo = totp.verificar(segredo, "081 804", 1111111109)
    assert passo == totp.passo_de(1111111109)
    assert totp.verificar(segredo, "081804", 1111111109, ultimo_passo=passo) is None      # uso único
    assert totp.verificar(segredo, "081804", 1111111109 + 25) is not None                 # ±1 passo (relógio)
    assert totp.verificar(segredo, "081804", 1111111109 + 95) is None
    assert totp.verificar(segredo, "abc", 1111111109) is None
    assert "issuer=App%20de%20Advocacia" in totp.uri(segredo, "Ana") and "secret=" + segredo in totp.uri(segredo, "Ana")
    assert totp.qr_svg_data_uri("otpauth://totp/x").startswith("data:image/svg+xml;base64,")


def test_codigo_de_recuperacao_tem_120_bits_e_normaliza():
    c = totp.novo_codigo_recuperacao()
    assert re.fullmatch(r"([a-z2-7]{4}-){5}[a-z2-7]{4}", c)
    assert totp.normalizar_recuperacao(c.upper().replace("-", " ")) == c.replace("-", "")
    assert totp.normalizar_recuperacao("curto") is None and totp.normalizar_recuperacao("1" * 24) is None


# ------------------------------------------------------------------ cadastro do cliente
def test_cadastro_cria_o_cliente_cifrado_com_consentimento(cliente, servicos):
    r = cadastrar(cliente, aceite_ia=True, telefone="(41) 99999-0000")
    assert r.status_code == 202, r.text
    cl, cs = servicos.banco.t("clientes"), servicos.banco.t("consentimentos")
    with servicos.banco.leitura() as c:
        linha = c.execute(select(cl)).one()
        finalidades = sorted(x.finalidade for x in c.execute(select(cs)))
    assert linha.nome_cifrado != "Cliente Teste" and "example.com" not in (linha.email_cifrado or "")
    assert linha.documento_final and len(linha.documento_final) == 2 and linha.telefone_cifrado
    assert finalidades == ["analise_por_ia", "atendimento_juridico"]
    c = TestClient(cliente.app, headers=APP)
    u = entrar(c, "cliente@example.com", SENHA_CLIENTE, fator=False)
    assert u["papel"] == "cliente" and u["cadastrar_segundo_fator"] is True
    assert c.get("/api/areas").json()["codigo"] == "cadastrar_segundo_fator"   # antes do fator, nada
    cadastrar_fator(c, "cliente@example.com")
    assert c.get("/api/casos").status_code == 403                               # a área da equipe não é do cliente
    assert c.post("/api/auth/trocar-senha", json={"atual": SENHA_CLIENTE, "nova": "x" * 20}).status_code == 422


def test_cadastro_exige_aceite_documento_valido_e_senha_boa(cliente):
    assert cadastrar(cliente, aceite_atendimento=False).status_code == 422
    assert "CPF" in cadastrar(cliente, documento="123.456.789-00").json()["erro"]
    assert cadastrar(cliente, senha="curta").status_code == 422
    assert cadastrar(cliente, email="sem-arroba").status_code == 422
    assert cadastrar(cliente, tipo="xx").status_code == 422


def test_cadastro_repetido_responde_igual_e_avisa_o_dono(cliente, servicos):
    doc = cpf()
    a = cadastrar(cliente, documento=doc)
    b = cadastrar(cliente, documento=cpf())                         # e-mail repetido
    d = cadastrar(cliente, email="outro@example.com", documento=doc)   # documento repetido
    assert a.status_code == b.status_code == d.status_code == 202 and a.json() == b.json() == d.json()
    with servicos.banco.leitura() as c:
        assert c.execute(select(func.count()).select_from(servicos.banco.t("clientes"))).scalar() == 1
    avisos = [m for m in caixa(servicos) if "Tentativa de cadastro" in m]
    assert len(avisos) == 2 and "#/esqueci" in avisos[0]


def test_email_da_equipe_nao_vira_cliente(cliente, servicos):
    criar_admin(cliente, servicos)
    assert cadastrar(TestClient(cliente.app, headers=APP), email="admin@example.com").status_code == 202
    with servicos.banco.leitura() as c:
        assert c.execute(select(func.count()).select_from(servicos.banco.t("clientes"))).scalar() == 0


# ------------------------------------------------------------------ esqueci a senha
def test_esqueci_nao_revela_e_o_link_vale_uma_vez(cliente, servicos):
    cadastrar(cliente)
    c = TestClient(cliente.app, headers=APP)
    entrar(c, "cliente@example.com", SENHA_CLIENTE)              # cadastra o fator e fica com uma sessão aberta
    a = cliente.post("/api/auth/esqueci", json={"email": "cliente@example.com"})
    b = cliente.post("/api/auth/esqueci", json={"email": "ninguem@example.com"})
    assert a.status_code == b.status_code == 202 and a.json() == b.json()
    links = [m for m in caixa(servicos) if "#/redefinir/" in m]
    assert len(links) == 1 and "Para: cliente@example.com" in links[0]
    token = re.search(r"#/redefinir/([\w-]+)", links[0]).group(1)
    nova = "uma senha nova bem diferente da outra"
    assert cliente.post("/api/auth/redefinir", json={"token": token, "nova": "curta"}).status_code == 422
    assert cliente.post("/api/auth/redefinir", json={"token": token, "nova": nova}).status_code == 200
    assert cliente.post("/api/auth/redefinir", json={"token": token, "nova": nova}).status_code == 401   # uso único
    assert c.get("/api/auth/estado").json()["logado"] is False                                         # sessões caíram
    r = cliente.post("/api/auth/entrar", json={"email": "cliente@example.com", "senha": nova})
    assert r.json()["etapa"] == "segundo_fator"                    # redefinir NÃO desliga o segundo fator
    assert any("Senha redefinida" in m for m in caixa(servicos))


def test_link_de_redefinicao_vence_e_o_pedido_novo_anula_o_velho(cliente, servicos, monkeypatch):
    cadastrar(cliente)
    for _ in range(2):
        cliente.post("/api/auth/esqueci", json={"email": "cliente@example.com"})
    t1, t2 = [re.search(r"#/redefinir/([\w-]+)", m).group(1) for m in caixa(servicos) if "#/redefinir/" in m]
    nova = "uma senha nova bem diferente da outra"
    assert cliente.post("/api/auth/redefinir", json={"token": t1, "nova": nova}).status_code == 401
    depois = relogio.agora() + timedelta(minutes=uc.REDEFINICAO_MINUTOS + 1)
    monkeypatch.setattr(relogio, "agora", lambda: depois)
    assert cliente.post("/api/auth/redefinir", json={"token": t2, "nova": nova}).status_code == 401


# ------------------------------------------------------------------ segundo fator no login
def test_login_em_duas_etapas_codigo_errado_e_reuso(app, cliente, servicos):
    criar_admin(cliente, servicos)                                  # o ajudante já cadastrou o fator
    c = TestClient(app, headers=APP)
    r = c.post("/api/auth/entrar", json={"email": "admin@example.com", "senha": SENHA_ADMIN})
    assert r.json()["etapa"] == "segundo_fator" and "chave_sessao" not in r.json() and "jm_sessao" not in r.cookies
    desafio = r.json()["desafio"]
    assert c.post("/api/auth/segundo-fator", json={"desafio": desafio, "codigo": "000000"}).status_code == 401
    codigo = codigo_totp("admin@example.com")
    ok = c.post("/api/auth/segundo-fator", json={"desafio": desafio, "codigo": codigo})
    assert ok.status_code == 200 and ok.json()["chave_sessao"]
    assert c.post("/api/auth/segundo-fator", json={"desafio": desafio, "codigo": codigo}).status_code == 401  # desafio usado
    r = c.post("/api/auth/entrar", json={"email": "admin@example.com", "senha": SENHA_ADMIN})
    assert c.post("/api/auth/segundo-fator", json={"desafio": r.json()["desafio"], "codigo": codigo}).status_code == 401  # reuso


def test_desafio_tem_tentativas_e_a_conta_tem_limite_com_aviso(app, cliente, servicos):
    criar_admin(cliente, servicos)
    c = TestClient(app, headers=APP)
    d = c.post("/api/auth/entrar", json={"email": "admin@example.com", "senha": SENHA_ADMIN}).json()["desafio"]
    for _ in range(uc.DESAFIO_TENTATIVAS):
        assert c.post("/api/auth/segundo-fator", json={"desafio": d, "codigo": "000000"}).status_code == 401
    r = c.post("/api/auth/segundo-fator", json={"desafio": d, "codigo": codigo_totp("admin@example.com")})
    assert r.status_code in (401, 429)                              # desafio gasto (ou a conta no limite)
    d2 = c.post("/api/auth/entrar", json={"email": "admin@example.com", "senha": SENHA_ADMIN}).json()["desafio"]
    r = c.post("/api/auth/segundo-fator", json={"desafio": d2, "codigo": codigo_totp("admin@example.com")})
    assert r.status_code == 429                                     # o limite é da CONTA, não do desafio
    assert any("errou várias vezes" in m for m in caixa(servicos))


def test_desafio_vence(app, cliente, servicos, monkeypatch):
    criar_admin(cliente, servicos)
    c = TestClient(app, headers=APP)
    d = c.post("/api/auth/entrar", json={"email": "admin@example.com", "senha": SENHA_ADMIN}).json()["desafio"]
    codigo = codigo_totp("admin@example.com")
    depois = relogio.agora() + timedelta(minutes=uc.DESAFIO_MINUTOS + 1)
    monkeypatch.setattr(relogio, "agora", lambda: depois)
    assert c.post("/api/auth/segundo-fator", json={"desafio": d, "codigo": codigo}).status_code == 401


def test_codigo_de_recuperacao_entra_uma_vez_e_avisa(app, cliente, servicos):
    criar_admin(cliente, servicos)
    rec = SEGREDOS["admin@example.com"]["codigos"]
    assert len(rec) == totp.CODIGOS_RECUPERACAO and len(set(rec)) == len(rec)
    c = TestClient(app, headers=APP)
    for esperado in (200, 401):
        d = c.post("/api/auth/entrar", json={"email": "admin@example.com", "senha": SENHA_ADMIN}).json()["desafio"]
        assert c.post("/api/auth/segundo-fator", json={"desafio": d, "codigo": rec[0].upper()}).status_code == esperado
    assert any("Restam 9" in m for m in caixa(servicos))
    t = servicos.banco.t("codigos_recuperacao")
    with servicos.banco.leitura() as cx:
        guardados = [x.codigo_hmac for x in cx.execute(select(t))]
    assert all(r.replace("-", "") not in g for r in rec for g in guardados)     # só o HMAC no banco


def test_cadastro_do_fator_confirma_derruba_outras_sessoes_e_nao_recadastra(app, cliente, servicos):
    criar_admin(cliente, servicos)
    _, email, prov = criar_usuario(cliente, "assistente")
    a = TestClient(app, headers=APP)
    entrar(a, email, prov)
    a.post("/api/auth/trocar-senha", json={"atual": prov, "nova": "outra frase bem comprida e minha"})
    b = TestClient(app, headers=APP)
    entrar(b, email, "outra frase bem comprida e minha", fator=False)
    assert a.post("/api/auth/segundo-fator/confirmar", json={"codigo": "123456"}).status_code == 422   # sem iniciar
    ini = a.post("/api/auth/segundo-fator/iniciar").json()
    assert ini["qr"].startswith("data:image/svg+xml;base64,") and ini["uri"].startswith("otpauth://totp/")
    SEGREDOS[email] = {"segredo": ini["segredo"]}
    assert a.post("/api/auth/segundo-fator/confirmar", json={"codigo": "000000"}).status_code == 422
    chave_velha = a.headers["X-Advocacia-Chave"]
    r = a.post("/api/auth/segundo-fator/confirmar", json={"codigo": codigo_totp(email)})
    assert r.status_code == 200 and r.json()["usuario"]["cadastrar_segundo_fator"] is False
    assert a.get("/api/casos").status_code == 401           # a sessão aberta só com a senha não vira sessão plena
    assert r.json()["chave_sessao"] != chave_velha
    a.headers["X-Advocacia-Chave"] = r.json()["chave_sessao"]  # a sessão NOVA (cookie e chave novos)
    assert a.get("/api/casos").status_code == 200
    assert b.get("/api/auth/estado").json()["logado"] is False      # a outra sessão (só com senha) caiu
    assert a.post("/api/auth/segundo-fator/iniciar").status_code == 422   # já ativo: não troca por aqui
    assert any("Segundo fator ativado" in m for m in caixa(servicos))


def test_novos_codigos_pedem_senha_e_codigo_do_aplicativo(cliente, servicos):
    criar_admin(cliente, servicos)
    velhos = SEGREDOS["admin@example.com"]["codigos"]
    assert cliente.post("/api/auth/segundo-fator/novos-codigos",
                        json={"senha": "errada", "codigo": codigo_totp("admin@example.com")}).status_code == 401
    assert cliente.post("/api/auth/segundo-fator/novos-codigos",
                        json={"senha": SENHA_ADMIN, "codigo": velhos[0]}).status_code == 401   # recuperação não serve
    r = cliente.post("/api/auth/segundo-fator/novos-codigos",
                     json={"senha": SENHA_ADMIN, "codigo": codigo_totp("admin@example.com")})
    assert r.status_code == 200 and not set(r.json()["codigos_recuperacao"]) & set(velhos)


def test_admin_zera_o_fator_de_alguem_mas_nao_o_proprio(app, cliente, servicos):
    criar_admin(cliente, servicos)
    u, email, prov = criar_usuario(cliente, "advogado")
    adv = entrar_com_senha_trocada(app, email, prov)
    assert adv.post(f"/api/usuarios/{u['id']}/zerar-segundo-fator").status_code == 403
    eu = cliente.get("/api/auth/estado").json()["usuario"]["id"]
    assert cliente.post(f"/api/usuarios/{eu}/zerar-segundo-fator").status_code == 422
    assert cliente.post(f"/api/usuarios/{u['id']}/zerar-segundo-fator").status_code == 200
    assert adv.get("/api/auth/estado").json()["logado"] is False
    lista = {x["id"]: x for x in cliente.get("/api/usuarios").json()["usuarios"]}
    assert lista[u["id"]]["segundo_fator"] is False and lista[eu]["segundo_fator"] is True
    novo = TestClient(app, headers=APP)
    assert entrar(novo, email, "outra frase bem comprida e minha", fator=False)["cadastrar_segundo_fator"] is True


def test_linha_de_comando_zera_o_fator_neste_computador(cliente, servicos, monkeypatch, capsys):
    criar_admin(cliente, servicos)
    monkeypatch.setattr(cli.locais, "padrao", lambda: servicos.local)
    assert cli.main(["zerar-segundo-fator", "--email", "admin@example.com"]) == 0
    assert "Feito" in capsys.readouterr().out
    assert cliente.get("/api/auth/estado").json()["logado"] is False
    c = TestClient(cliente.app, headers=APP)
    assert entrar(c, "admin@example.com", SENHA_ADMIN, fator=False)["cadastrar_segundo_fator"] is True
    assert cli.main(["zerar-segundo-fator", "--email", "ninguem@example.com"]) == 0
    assert "Nada a zerar" in capsys.readouterr().out


def test_sessao_sem_fator_so_cadastra_ou_sai(app, cliente, servicos):
    criar_admin(cliente, servicos)
    _, email, prov = criar_usuario(cliente, "advogado")
    c = TestClient(app, headers=APP)
    entrar(c, email, prov)
    c.post("/api/auth/trocar-senha", json={"atual": prov, "nova": "outra frase bem comprida e minha"})
    for rota in ("/api/casos", "/api/areas", "/api/fluxo"):
        assert c.get(rota).json()["codigo"] == "cadastrar_segundo_fator"
    assert c.post("/api/auth/segundo-fator/novos-codigos", json={"senha": "x", "codigo": "1"}).status_code == 403
    assert c.post("/api/auth/sair").status_code == 200
    assert config.COOKIE_SESSAO not in c.cookies
