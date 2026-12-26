"""Sessão 30: o painel do escritório (`casos_de_uso/painel.py`), a mensagem pronta para o WhatsApp (`casos_de_uso/contato.py`) e a
cópia de segurança que se prova (`infra/prova_da_copia.py`). Nomes e telefones são FICTÍCIOS."""
import hashlib
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import insert, select, update

from conftest import SO_SQLITE, criar_admin, criar_usuario, entrar_com_senha_trocada
from juridico.casos_de_uso.casos import CasoNaoEncontrado
from juridico.casos_de_uso.contas import ErroConta
from juridico.casos_de_uso.painel import SoAdministrador
from juridico.dominio.telefone import para_whatsapp
from juridico.infra import cofre, copia_seguranca as cs, prova_da_copia as pc, relogio
from test_analise import _usuario
from test_intimacoes import HOJE, _adv, _auditoria, _caso, _prazo, feriados, relogio_parado  # noqa: F401


# ------------------------------------------------------------------ o telefone
@pytest.mark.parametrize("texto, numero", [
    ("(43) 99999-8888", "5543999998888"), ("43 3333-4444", "554333334444"), ("+55 43 99999-8888", "5543999998888"), ("5543999998888", "5543999998888"),
    ("0 43 99999 8888", "5543999998888"), ("+351 912 345 678", "351912345678"),
    ("(55) 99999-8888", "5555999998888"),                                       # DDD 55 (Santa Maria) não é o código do país
    ("99999-8888", None), ("(43) 89999-8888", None), ("(40) 99999-8888", None), ("(43) 99999-88889", None), ("", None), (None, None), ("não tem", None),
    ("351912345678", None)])                                                    # sem o "+", não adivinha o país
def test_telefone_vira_numero_do_link(texto, numero):
    assert para_whatsapp(texto) == numero


# ------------------------------------------------------------------ o contato
def _com_contato(s, caso, nome="Fulana de Tal", telefone="(43) 99999-8888"):
    t, cl = s.banco.t("casos"), s.banco.t("clientes")
    with s.banco.transacao() as c:
        cid = c.execute(select(t.c.cliente_id).where(t.c.id == caso)).scalar()
        c.execute(update(cl).where(cl.c.id == cid).values(nome_cifrado=cofre.proteger_texto(nome), documento_cifrado=cofre.proteger_texto("0"),
                                                          telefone_cifrado=cofre.proteger_texto(telefone) if telefone else None))
    return cid


def _acessos(s, recurso):
    a = s.banco.t("acessos")
    with s.banco.leitura() as c:
        return [(r.usuario_id, r.caso_id) for r in c.execute(select(a).where(a.c.recurso == recurso))]


def test_contato_so_para_quem_ve_o_caso_e_fica_registrado(servicos):
    u, caso = _adv(servicos), _caso(servicos)
    _com_contato(servicos, caso)
    d = servicos.contato.abrir(u, caso)
    assert d["nome"] == "Fulana de Tal" and d["whatsapp"] == "5543999998888" and _acessos(servicos, "contato") == [(u.id, caso)]
    for x in (_adv(servicos, ["penal"]), _usuario(servicos, "contador", [])):
        with pytest.raises(CasoNaoEncontrado):
            servicos.contato.abrir(x, caso)
    assert len(_acessos(servicos, "contato")) == 1 and _auditoria(servicos).count("caso.acesso_negado") == 2
    assert "Fulana" not in json.dumps(servicos.triagem.ver_triagem(caso), ensure_ascii=False)      # a tela do caso segue sem o nome


def test_mensagem_pronta_nao_fala_do_assunto_e_pede_so_o_que_falta(servicos):
    u, caso = _adv(servicos), _caso(servicos)
    _com_contato(servicos, caso)
    assert [m["codigo"] for m in servicos.contato.abrir(u, caso)["mensagens"]] == ["conversa", "retorno"]
    de = servicos.banco.t("documentos_exigidos")
    with servicos.banco.transacao() as c:
        for codigo, obrigatorio, status in (("rg", 1, "pendente"), ("contrato", 1, "recusado"), ("foto", 0, "pendente"), ("comprovante", 1, "validado")):
            c.execute(insert(de).values(id=f"d-{codigo}", caso_id=caso, codigo=codigo, obrigatorio=obrigatorio, origem="area", status=status,
                                        atualizado_em="2026-12-01T00:00:00Z"))
    m = servicos.contato.abrir(u, caso)["mensagens"]
    assert m[0]["codigo"] == "documentos" and "faltam 2 documentos" in m[0]["texto"]
    for x in m:
        assert x["texto"].startswith("Olá, Fulana. Aqui é ") and "Tal" not in x["texto"] and "onsumidor" not in x["texto"]


def test_sem_telefone_e_conta_anonimizada(servicos):
    u, caso = _adv(servicos), _caso(servicos)
    cid = _com_contato(servicos, caso, telefone=None)
    assert servicos.contato.abrir(u, caso)["whatsapp"] is None
    cl = servicos.banco.t("clientes")
    with servicos.banco.transacao() as c:
        c.execute(update(cl).where(cl.c.id == cid).values(anonimizado_em="2026-12-01T00:00:00Z"))
    with pytest.raises(ErroConta, match="anonimizada"):
        servicos.contato.abrir(u, caso)


# ------------------------------------------------------------------ o painel
def _responder(s, u, caso):
    """Uma resposta ao cliente direto no banco (o caminho inteiro está em test_revisao)."""
    b, agora = s.banco, relogio.iso(relogio.agora())
    with b.transacao() as c:
        c.execute(insert(b.t("analises")).values(id=f"a-{caso}", caso_id=caso, versao=1, modelo="x", modelo_resposta="1", schema_valido=1,
                                                 afirmacoes_pendentes=0, iniciada_em=agora))
        c.execute(insert(b.t("revisoes")).values(id=f"r-{caso}", caso_id=caso, analise_id=f"a-{caso}", advogado_id=u.id, decisao="aprovar", em=agora))
        c.execute(insert(b.t("envios_cliente")).values(id=f"e-{caso}", caso_id=caso, revisao_id=f"r-{caso}", canal="portal", conteudo_sha256="0" * 64,
                                                       enviado_por=u.id, enviado_em=agora))


def _exemplo(s, caso):
    with s.banco.transacao() as c:
        c.execute(insert(s.banco.t("dados_exemplo")).values(tabela="casos", id=caso, criado_em="2026-11-01T00:00:00Z"))


def test_painel_so_do_administrador(servicos, relogio_parado):
    for papel in ("advogado", "assistente", "contador"):
        with pytest.raises(SoAdministrador):
            servicos.painel.ver(_usuario(servicos, papel, ["consumidor"] if papel != "contador" else []))
    v = servicos.painel.ver(_usuario(servicos, "admin", []))
    assert v["casos"] == {"abertos": 0, "novos": 0, "sem_resposta": 0} and v["pessoas"] == v["areas"] == [] and v["parados"]["total"] == 0
    assert v["resposta"] == {"casos": 0, "mediana_dias": None} and v["prazos"]["em_dia"] == v["prazos"]["depois"] == 0


def test_prazo_em_dia_e_quem_esta_com_o_que(servicos, relogio_parado):
    admin, u, caso = _usuario(servicos, "admin", []), _adv(servicos), _caso(servicos)
    no_dia = _prazo(servicos, u, caso, HOJE, 5)
    atrasado = _prazo(servicos, u, caso, HOJE - timedelta(days=30), 5)
    esquecido = _prazo(servicos, u, caso, HOJE - timedelta(days=30), 6)
    solto = _prazo(servicos, u, caso, HOJE, 2)
    servicos.agenda.definir(u, esquecido["id"], u.id, None)
    for p in (no_dia, atrasado):
        servicos.agenda.cumprir(u, p["id"], True)
    exemplo = _caso(servicos)
    _exemplo(servicos, exemplo)
    _prazo(servicos, u, exemplo, HOJE - timedelta(days=30), 5)
    v = servicos.painel.ver(admin)
    assert v["prazos"] == {"em_dia": 1, "depois": 1, "vencidos": 1, "abertos": 2, "sem_responsavel": 1, "ha_mais": False}
    assert v["pessoas"] == [{"nome": None, "abertos": 1, "vencidos": 0, "em_7_dias": 1}, {"nome": u.nome, "abertos": 1, "vencidos": 1, "em_7_dias": 0}]
    assert v["exemplos_fora"] == 1 and v["casos"]["abertos"] == 1 and v["areas"] == [{"area": "consumidor", "casos": 1}]
    relogio_parado(days=91)                                                        # o que foi marcado sai da janela; o esquecido não
    v = servicos.painel.ver(admin)
    assert v["prazos"]["em_dia"] == v["prazos"]["depois"] == 0 and v["prazos"]["vencidos"] == 2 and v["casos"]["novos"] == 0
    assert solto["id"]


def test_cumprido_no_fim_do_dia_do_vencimento_ainda_e_em_dia(servicos, relogio_parado):
    """23h em Brasília já é o dia seguinte em UTC."""
    admin, u = _usuario(servicos, "admin", []), _adv(servicos)
    p = _prazo(servicos, u, _caso(servicos), HOJE, 2)
    relogio_parado(days=(datetime.fromisoformat(p["vencimento"]).date() - HOJE).days, hours=11)
    servicos.agenda.cumprir(u, p["id"], True)
    assert servicos.painel.ver(admin)["prazos"]["em_dia"] == 1


def test_caso_parado_e_o_que_conta_como_movimento(servicos, relogio_parado):
    admin, u = _usuario(servicos, "admin", []), _adv(servicos)
    quieto, com_prazo, respondido = (_caso(servicos) for _ in range(3))
    relogio_parado(days=10)
    _prazo(servicos, u, com_prazo, HOJE, 5)
    _responder(servicos, u, respondido)
    relogio_parado(days=6)
    servicos.casos.ver(u, quieto)                                                  # abrir não é movimento
    v = servicos.painel.ver(admin)
    assert v["parados"]["total"] == 1 and v["parados"]["lista"][0]["id"] == quieto and v["parados"]["lista"][0]["dias"] == 16
    assert v["resposta"] == {"casos": 1, "mediana_dias": 10.0} and v["casos"]["sem_resposta"] == 2
    t = servicos.banco.t("casos")
    with servicos.banco.transacao() as c:
        c.execute(update(t).where(t.c.id == quieto).values(status="encerrado"))
    assert servicos.painel.ver(admin)["parados"]["total"] == 0                     # caso encerrado não está parado


# ------------------------------------------------------------------ a cópia que se prova
@pytest.fixture
def com_dados(servicos):
    caso = _caso(servicos)
    _com_contato(servicos, caso)
    chave, dados = "a" * 32, b"%PDF-1.4 fotografia do contrato"
    servicos.local.arquivos.mkdir(parents=True, exist_ok=True)
    (servicos.local.arquivos / f"{chave}.cofre").write_bytes(cofre.proteger(dados))
    with servicos.banco.transacao() as c:
        c.execute(insert(servicos.banco.t("documentos")).values(
            id="doc1", caso_id=caso, nome_arquivo_cifrado=cofre.proteger_texto("contrato.pdf"), tipo_mime="application/pdf", tamanho_bytes=len(dados),
            sha256=hashlib.sha256(dados).hexdigest(), chave_armazenamento=chave, versao_chave="1", ocr_status="nao_precisa",
            enviado_por_tipo="cliente", enviado_em="2026-12-01T00:00:00Z"))
        servicos.auditoria.registrar(c, ator_tipo="sistema", ator_id=None, acao="teste.registro")
    return servicos


@SO_SQLITE
def test_copia_boa_passa_e_nao_deixa_rastro(com_dados):
    s = com_dados
    copia = cs.fazer(s.local)
    antes = {a.name: hashlib.sha256(a.read_bytes()).hexdigest() for a in copia.rglob("*") if a.is_file()}
    r = pc.provar(s.local)
    assert r["ok"] and r["motivo"] is None and r["documentos"] == 1 and r["dados_cifrados"] >= 4 and r["auditoria"] >= 1, r
    assert not (s.local.raiz / "prova").exists() and pc.ultima(s.local) == r
    assert {a.name: hashlib.sha256(a.read_bytes()).hexdigest() for a in copia.rglob("*") if a.is_file()} == antes       # a cópia fica igual


def _trocar_valor(copia, sql):
    con = sqlite3.connect(copia / "juridico.db")
    con.execute(sql)
    con.commit()
    con.close()


@SO_SQLITE
@pytest.mark.parametrize("estragar, motivo", [
    (lambda c: (c / "chaves" / "auditoria.chave").unlink(), "chaves da cópia não abrem"),
    (lambda c: (c / "arquivos" / ("a" * 32 + ".cofre")).unlink(), "falta na cópia um documento"),
    (lambda c: (c / "arquivos" / ("a" * 32 + ".cofre")).write_bytes(cofre.proteger(b"outro arquivo")), "não é igual ao que foi enviado"),
    (lambda c: (c / "arquivos" / ("a" * 32 + ".cofre")).write_bytes(b"JCF1lixo"), "documento da cópia não abre"),
    (lambda c: _trocar_valor(c, "UPDATE clientes SET nome_cifrado = 'dpapi:AAAA'"), "tabela clientes, coluna nome_cifrado"),
    (lambda c: _trocar_valor(c, "UPDATE clientes SET nome_cifrado = 'Fulana em claro'"), "tabela clientes, coluna nome_cifrado"),
    (lambda c: _trocar_valor(c, "DELETE FROM auditoria"), "auditoria da cópia não confere"),
    (lambda c: _trocar_valor(c, "UPDATE alembic_version SET version_num = '9999'"), "este programa não conhece"),
    (lambda c: (c / "juridico.db").write_bytes(b"isto nao e um banco" * 400), "a restauração parou"),
])
def test_copia_estragada_nao_passa_e_diz_onde(com_dados, estragar, motivo):
    s = com_dados
    estragar(cs.fazer(s.local))
    r = pc.provar(s.local)
    assert not r["ok"] and motivo in r["motivo"] and "Fulana" not in r["motivo"], r
    assert not (s.local.raiz / "prova").exists()


@SO_SQLITE
def test_registro_no_meio_da_copia_nao_parece_adulteracao(com_dados, monkeypatch):
    """O site continua em uso durante a cópia: a âncora copiada nunca pode estar à frente do banco copiado."""
    s, copiar = com_dados, cs.shutil.copy2

    def copiar_com_o_site_em_uso(de, para):
        if str(de).endswith((".cofre", ".ancora", ".chave")):
            with s.banco.transacao() as c:
                s.auditoria.registrar(c, ator_tipo="sistema", ator_id=None, acao="teste.no_meio")
        return copiar(de, para)
    monkeypatch.setattr(cs.shutil, "copy2", copiar_com_o_site_em_uso)
    cs.fazer(s.local)
    monkeypatch.undo()
    r = pc.provar(s.local)
    assert r["ok"], r


@SO_SQLITE
def test_quando_provar_de_novo(com_dados):
    s, dia = com_dados, datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    assert not pc.precisa(s.local, dia)                                            # sem cópia, nada a provar
    with pytest.raises(pc.SemCopia):
        pc.provar(s.local)
    copia = cs.fazer(s.local, agora=dia)
    assert pc.precisa(s.local, dia) and pc.provar(s.local, dia)["ok"]
    assert not pc.precisa(s.local, dia + timedelta(days=29)) and pc.precisa(s.local, dia + timedelta(days=30))
    (copia / "chaves" / "dados.chave").unlink()
    assert not pc.provar(s.local, dia)["ok"]
    assert not pc.precisa(s.local, dia + timedelta(hours=23)) and pc.precisa(s.local, dia + timedelta(hours=24))


@SO_SQLITE
def test_a_rotina_prova_e_avisa_o_administrador_quando_falha(com_dados, monkeypatch):
    s, saiu = com_dados, []
    monkeypatch.setattr(s.contas, "enviar", lambda para, assunto, corpo: saiu.append((para, assunto, corpo)))
    _usuario(s, "admin", [], "dono@example.com")
    _usuario(s, "advogado", ["consumidor"])
    rotina = cs.Agendador(s.local, s.contas.prova_da_copia)
    monkeypatch.setattr(rotina.parar, "wait", lambda _s: rotina.parar.set())       # uma volta só
    rotina._laco()
    assert pc.ultima(s.local)["ok"] and saiu == [] and _auditoria(s).count("copia.provada") == 1
    s.contas.prova_da_copia({"copia": "2026-12-01_120000", "ok": False, "motivo": "um documento da cópia não abre"})
    assert [x[0] for x in saiu] == ["dono@example.com"] and "um documento da cópia não abre" in saiu[0][2]


# ------------------------------------------------------------------ as rotas
def test_rotas(app, cliente, servicos):
    criar_admin(cliente, servicos)
    _, email, senha = criar_usuario(cliente, "advogado", ("consumidor",))
    adv = entrar_com_senha_trocada(app, email, senha)
    caso = _caso(servicos)
    _com_contato(servicos, caso)
    assert adv.get("/api/admin/painel").status_code == 403 and adv.post("/api/admin/copias/prova").status_code == 403
    v = cliente.get("/api/admin/painel")
    assert v.status_code == 200 and "Fulana" not in v.text
    r = adv.post(f"/api/casos/{caso}/contato")
    assert r.status_code == 200 and r.json()["whatsapp"] == "5543999998888"
    assert adv.get(f"/api/casos/{caso}/contato").status_code in (404, 405)       # só pedindo: um link não abre o contato
    if servicos.banco.engine.dialect.name == "sqlite":
        assert cliente.post("/api/admin/copias/prova").status_code == 409          # ainda sem cópia
        cliente.post("/api/admin/copias")
        r = cliente.post("/api/admin/copias/prova")
        assert r.status_code == 200 and r.json()["prova"]["ok"], r.text
