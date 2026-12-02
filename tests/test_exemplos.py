"""Sessão 08: exemplos de demonstração NO SITE REAL, que se apagam depois (pedido do usuário: "gostaria de ver a
demonstração na minha conta de ADM, mas que possa ser apagada depois")."""
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

import conftest
from conftest import APP, criar_admin, entrar
from juridico.casos_de_uso import exemplos as ex
from juridico.infra import ocr_windows
from test_cadastro_e_segundo_fator import SENHA_CLIENTE, cadastrar

RELATO_REAL = ("Comprei um celular pela internet que chegou quebrado e a loja não responde meus pedidos de troca há "
               "duas semanas.")


@pytest.fixture
def rapido(servicos, monkeypatch):
    """Sem PowerShell nos testes: a "foto" leva o texto junto e o OCR falso devolve esse texto."""
    monkeypatch.setattr(ex, "imagem", lambda linhas: b"\x89PNG\r\n\x1a\n" + "\n".join(linhas).encode())
    servicos.coleta.ocr = lambda dados, mime: ocr_windows.Leitura((tuple(dados[8:].decode().splitlines()),), "pt-BR", 1)


def logins(servicos) -> dict:
    """E-mail → senha, do arquivo dos exemplos; a chave do 2º fator vai para o auxiliar de login dos testes."""
    linhas = servicos.exemplos.arquivo.read_text(encoding="utf-8").splitlines()
    segredo = next(x.split(":", 1)[1].strip() for x in linhas if x.strip().startswith("chave do aplicativo:"))
    out = {}
    for n, x in enumerate(linhas):
        if x.strip().startswith("e-mail:"):
            email = x.split(":", 1)[1].strip()
            out[email] = linhas[n + 1].split(":", 1)[1].strip()
            conftest.SEGREDOS[email] = {"segredo": segredo}
    return out


def contar(servicos, tabela: str) -> int:
    with servicos.banco.leitura() as c:
        return c.execute(select(func.count()).select_from(servicos.banco.t(tabela))).scalar()


def caso_real(app) -> tuple[TestClient, dict]:
    c = TestClient(app, headers=APP)
    assert cadastrar(c, email="real@example.com").status_code == 202
    entrar(c, "real@example.com", SENHA_CLIENTE)
    r = c.post("/api/cliente/casos", json={"relato": RELATO_REAL, "servico": "compra_ou_servico"})
    assert r.status_code == 201, r.text
    return c, r.json()


def test_carrega_mostra_a_cada_um_o_seu_e_apaga_sem_tocar_no_real(app, cliente, servicos, rapido):
    criar_admin(cliente, servicos)
    _, real = caso_real(app)
    antes = {t: contar(servicos, t) for t in ("casos", "clientes", "usuarios", "documentos", "relatos", "auditoria",
                                              "segundos_fatores", "consentimentos")}
    assert cliente.get("/api/admin/exemplos").json()["carregados"] is False
    r = cliente.post("/api/admin/exemplos")
    assert r.status_code == 201, r.text
    assert r.json()["casos"] == 13 and r.json()["fotos"] == 6
    assert cliente.post("/api/admin/exemplos").status_code == 409                       # não carrega duas vezes
    # o administrador vê todos; os exemplos não gastam a numeração real
    casos = cliente.get("/api/casos").json()["casos"]
    numeros = sorted(c["numero"] for c in casos)
    assert numeros == sorted([real["numero"]] + [f"EXEMPLO-{i:02d}" for i in range(1, 14)])
    status = {c["status"] for c in casos}
    assert {"triagem", "aguardando_documentos", "em_revisao"} <= status
    # o caso de consumo do cliente de exemplo: fotos lidas, uma validada, uma recusada, uma aguardando
    consumo = next(c for c in casos if c["numero"] == "EXEMPLO-01")
    coleta = cliente.get(f"/api/casos/{consumo['id']}").json()["coleta"]
    st = {i["codigo"]: i["status"] for i in coleta["checklist"]}
    assert (st["identidade"], st["comprovante_residencia"], st["comprovantes_pagamento"]) == ("validado", "validado", "recusado")
    rg = next(d for d in coleta["documentos"] if d["item"] == "identidade")
    assert rg["documento_confere"] == "confere" and rg["identificado"]["confianca"] == "alta"
    # as contas de exemplo entram (2º fator com a chave do arquivo) e veem só o que é delas
    senhas = logins(servicos)
    ana = TestClient(app, headers=APP)
    entrar(ana, ex.ADVOGADOS[0][1], senhas[ex.ADVOGADOS[0][1]])
    vistos = {c["numero"] for c in ana.get("/api/casos").json()["casos"]}
    assert real["numero"] not in vistos and "EXEMPLO-01" in vistos and "EXEMPLO-03" not in vistos   # o 03 é do Bruno
    cli = TestClient(app, headers=APP)
    entrar(cli, ex.CLIENTE[1], senhas[ex.CLIENTE[1]])
    meus = cli.get("/api/cliente/casos").json()["casos"]
    assert sorted(c["numero"] for c in meus) == ["EXEMPLO-01", "EXEMPLO-02", "EXEMPLO-03"]
    meu = cli.get(f"/api/cliente/casos/{consumo['id']}").json()
    assert any(d["situacao"].startswith("Recusado: a foto saiu cortada") for d in meu["documentos"])
    # apagar: só o que é de exemplo sai; a auditoria continua inteira
    arquivos = list(servicos.local.arquivos.glob("*.dpapi"))
    assert len(arquivos) == 6
    r = cliente.delete("/api/admin/exemplos")
    assert r.status_code == 200, r.text
    depois = {t: contar(servicos, t) for t in ("casos", "clientes", "usuarios", "documentos", "relatos", "segundos_fatores",
                                               "consentimentos")}
    assert depois == {t: antes[t] for t in depois}
    assert contar(servicos, "auditoria") > antes["auditoria"] and servicos.auditoria.verificar()["ok"]
    assert not list(servicos.local.arquivos.glob("*.dpapi")) and not servicos.exemplos.arquivo.exists()
    assert contar(servicos, "dados_exemplo") == 0
    assert cliente.get(f"/api/casos/{real['id']}").status_code == 200
    assert entrar_falha(app, ex.CLIENTE[1], senhas[ex.CLIENTE[1]])                       # a conta de exemplo sumiu
    # dá para carregar de novo
    assert cliente.post("/api/admin/exemplos").status_code == 201


def entrar_falha(app, email, senha) -> bool:
    return TestClient(app, headers=APP).post("/api/auth/entrar", json={"email": email, "senha": senha}).status_code == 401


def test_nao_apaga_se_uma_conta_de_exemplo_mexeu_em_caso_real(app, cliente, servicos, rapido):
    criar_admin(cliente, servicos)
    c = TestClient(app, headers=APP)
    assert cadastrar(c, email="vago@example.com").status_code == 202
    entrar(c, "vago@example.com", SENHA_CLIENTE)
    vago = c.post("/api/cliente/casos", json={"relato": "Preciso de ajuda com uma situação que aconteceu comigo ontem."}).json()
    assert vago["area"] is None
    cliente.post("/api/admin/exemplos")
    senhas = logins(servicos)
    ana = TestClient(app, headers=APP)
    entrar(ana, ex.ADVOGADOS[0][1], senhas[ex.ADVOGADOS[0][1]])
    assert ana.put(f"/api/casos/{vago['id']}/area", json={"area": "civel", "motivo": "conversei"}).status_code == 200
    casos_antes = contar(servicos, "casos")
    r = cliente.delete("/api/admin/exemplos")
    assert r.status_code == 409 and "caso real" in r.json()["erro"]
    assert contar(servicos, "casos") == casos_antes and contar(servicos, "dados_exemplo") > 0


def test_so_o_administrador(app, cliente, servicos, rapido):
    criar_admin(cliente, servicos)
    c, _ = caso_real(app)
    assert c.get("/api/admin/exemplos").status_code == 403
    assert c.post("/api/admin/exemplos").status_code == 403
    assert TestClient(app, headers=APP).get("/api/admin/exemplos").status_code == 401
