"""Cada teste ganha uma pasta local temporária (banco, chaves, código do primeiro acesso) — nunca a de verdade."""
import os
import re
import uuid
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from juridico import locais
from juridico.api.app import criar_app, montar_servicos
from juridico.infra import relogio, senhas, totp

SENHA_ADMIN = "girassol azul no telhado da praca"
SENHA_NOVA = "outra frase bem comprida e minha"
APP = {"X-Advocacia-App": "1"}


# Sessão 10: com JURIDICO_TESTE_BANCO_URL (a integração contínua liga um PostgreSQL), a MESMA suíte roda nele.
PG_URL = os.environ.get("JURIDICO_TESTE_BANCO_URL")
SO_SQLITE = pytest.mark.skipif(bool(PG_URL), reason="abre o arquivo SQLite direto (no PostgreSQL não há arquivo)")


@pytest.fixture(autouse=True)
def banco_da_vez(monkeypatch):
    """SQLite: cada teste usa o arquivo da sua pasta temporária. PostgreSQL: cada teste ganha um SCHEMA próprio (o
    equivalente da pasta temporária), apagado no fim; o app enxerga só ele pelo search_path da conexão."""
    if not PG_URL:
        monkeypatch.delenv("JURIDICO_BANCO_URL", raising=False)
        yield None
        return
    schema = "t_" + uuid.uuid4().hex[:12]
    adm = create_engine(PG_URL)
    with adm.begin() as c:
        c.execute(text(f'CREATE SCHEMA "{schema}"'))
    url = make_url(PG_URL).update_query_dict({"options": f"-csearch_path={schema}"})
    monkeypatch.setenv("JURIDICO_BANCO_URL", url.render_as_string(hide_password=False))
    yield schema
    with adm.begin() as c:
        c.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    adm.dispose()


@pytest.fixture(autouse=True)
def sem_rede(monkeypatch):
    """Sessão 13: nenhum teste vai à BrasilAPI ou ao Banco Central (os testes do módulo 5 trocam as funções de busca)."""
    from juridico.infra import fontes_publicas

    def _nao(url, *a, **k):
        raise AssertionError(f"um teste tentou ir à rede: {url}")
    monkeypatch.setattr(fontes_publicas, "_baixar_json", _nao)
    # sessão 14: nem ao MCP "leis" (o leis-mcp baixa o texto da norma); os testes dele passam um executor falso
    monkeypatch.setenv("JURIDICO_LEIS", "desligado")
    # sessão 15: nem ao DataJud (os testes do módulo 7 passam um adaptador falso ou trocam `_abrir`)
    from juridico.infra import datajud
    monkeypatch.setenv("JURIDICO_DATAJUD", "desligado")
    monkeypatch.setattr(datajud, "_abrir", _nao)
    # sessão 27: nem ao DJEN
    from juridico.infra import djen
    monkeypatch.setenv("JURIDICO_DJEN", "desligado")
    monkeypatch.setattr(djen, "_abrir", _nao)


@pytest.fixture(autouse=True)
def scrypt_leve(monkeypatch):
    monkeypatch.setattr(senhas, "N", 2 ** 10)   # o de verdade é 2^17 (~0,3 s por senha)
    monkeypatch.setattr(senhas, "_FALSO", None)


class RelogioDeTeste:
    """A hora real + um deslocamento: o ajudante do TOTP avança 30 s quando precisa de um código novo (o servidor não
    aceita o mesmo código duas vezes). Teste que fixa a hora (monkeypatch em relogio.agora) passa por cima disto."""
    def __init__(self, real):
        self.real, self.desloc = real, timedelta(0)

    def __call__(self):
        return self.real() + self.desloc


RELOGIO: list = [None]
SEGREDOS: dict = {}     # e-mail -> {"segredo": ..., "codigos": [...]} (quem cadastrou o fator pelo ajudante)
ULTIMO_PASSO: dict = {}


@pytest.fixture(autouse=True)
def relogio_de_teste(monkeypatch):
    r = RelogioDeTeste(relogio.agora)
    monkeypatch.setattr(relogio, "agora", r)
    RELOGIO[0] = r
    SEGREDOS.clear()
    ULTIMO_PASSO.clear()
    yield r


def codigo_totp(email: str) -> str:
    """Um código do aplicativo ainda não usado para esta conta (como o celular mostraria)."""
    segredo = SEGREDOS[email]["segredo"]
    atual = totp.passo_de(relogio.agora().timestamp())
    passo = max(atual, ULTIMO_PASSO.get(email, -10) + 1)     # o passo de agora (o "atual-1" pode vencer no caminho)
    while passo > atual + 1:
        if relogio.agora is not RELOGIO[0]:
            raise RuntimeError("o teste fixou a hora e o código deste passo já foi usado")
        RELOGIO[0].desloc += timedelta(seconds=totp.PASSO)
        atual = totp.passo_de(relogio.agora().timestamp())
    ULTIMO_PASSO[email] = passo
    return totp.codigo(segredo, passo)


def cadastrar_fator(cliente, email: str) -> list[str]:
    r = cliente.post("/api/auth/segundo-fator/iniciar")
    assert r.status_code == 200, r.text
    SEGREDOS[email] = {"segredo": r.json()["segredo"]}
    ULTIMO_PASSO.pop(email, None)
    r = cliente.post("/api/auth/segundo-fator/confirmar", json={"codigo": codigo_totp(email)})
    assert r.status_code == 200, r.text
    cliente.headers["X-Advocacia-Chave"] = r.json()["chave_sessao"]     # confirmar abre uma sessão NOVA
    SEGREDOS[email]["codigos"] = r.json()["codigos_recuperacao"]
    return r.json()["codigos_recuperacao"]


@pytest.fixture
def servicos(tmp_path):
    s = montar_servicos(locais.Local(tmp_path / "local"))
    yield s
    s.banco.fechar()


@pytest.fixture
def app(servicos):
    return criar_app(servicos, hosts_extra=("testserver",))


@pytest.fixture
def cliente(app):
    return TestClient(app, headers=APP)


def codigo_primeiro_acesso(servicos) -> str:
    return re.search(r"[0-9A-F]{6}-[0-9A-F]{6}-[0-9A-F]{6}", servicos.local.primeiro_acesso.read_text(encoding="utf-8")).group(0)


def criar_admin(cliente, servicos, email="admin@example.com"):
    r = cliente.post("/api/auth/primeiro-acesso", json={"codigo": codigo_primeiro_acesso(servicos), "nome": "Admin",
                                                         "email": email, "senha": SENHA_ADMIN})
    assert r.status_code == 201, r.text
    entrar(cliente, email, SENHA_ADMIN)
    return r.json()


def entrar(cliente, email, senha, fator=True):
    """Entra como a tela faz: senha → (código do aplicativo) → chave de pedido no cabeçalho. `fator=True` também
    CADASTRA o segundo fator de quem ainda não tem (menos de quem precisa trocar a senha provisória antes)."""
    r = cliente.post("/api/auth/entrar", json={"email": email, "senha": senha})
    assert r.status_code == 200, r.text
    if r.json()["etapa"] == "segundo_fator":
        r = cliente.post("/api/auth/segundo-fator", json={"desafio": r.json()["desafio"], "codigo": codigo_totp(email)})
        assert r.status_code == 200, r.text
    cliente.headers["X-Advocacia-Chave"] = r.json()["chave_sessao"]   # como a tela faz (sessionStorage)
    corpo = r.json()
    if fator and corpo["cadastrar_segundo_fator"] and not corpo["trocar_senha"]:
        cadastrar_fator(cliente, email)
        corpo = {**corpo, "cadastrar_segundo_fator": False}
    return corpo


def criar_usuario(cliente_admin, papel="advogado", areas=("consumidor",), email=None, **extra):
    email = email or f"{papel}-{uuid.uuid4().hex[:6]}@example.com"
    corpo = {"nome": f"Pessoa {papel}", "email": email, "papel": papel, "areas": list(areas), **extra}
    if papel == "advogado":
        corpo.setdefault("oab_numero", "123456")
        corpo.setdefault("oab_uf", "PR")
    r = cliente_admin.post("/api/usuarios", json=corpo)
    assert r.status_code == 201, r.text
    return r.json()["usuario"], email, r.json()["senha_provisoria"]


def entrar_com_senha_trocada(app, email, provisoria):
    c = TestClient(app, headers=APP)
    entrar(c, email, provisoria)
    r = c.post("/api/auth/trocar-senha", json={"atual": provisoria, "nova": SENHA_NOVA})
    assert r.status_code == 200, r.text
    cadastrar_fator(c, email)
    return c


def cliente_no_banco(servicos) -> str:
    """Um cliente direto no banco (o cadastro pelo portal chega no módulo 1)."""
    from sqlalchemy import insert
    cid = str(uuid.uuid4())
    with servicos.banco.transacao() as c:
        c.execute(insert(servicos.banco.t("clientes")).values(
            id=cid, tipo="pf", nome_cifrado="x", documento_hmac=uuid.uuid4().hex, documento_cifrado="x",
            documento_final="00", criado_em=relogio.iso(relogio.agora())))
    return cid
