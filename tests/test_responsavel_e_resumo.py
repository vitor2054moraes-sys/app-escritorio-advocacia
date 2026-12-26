"""Sessão 29: o prazo com responsável e data interna (`casos_de_uso/agenda.py`), o resumo da manhã por e-mail
(`casos_de_uso/resumo.py`) e a cópia de segurança feita ANTES de atualizar o banco. Sem rede e sem e-mail de verdade."""
import json
import sqlite3
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, update

from conftest import APP, SO_SQLITE, criar_admin, criar_usuario, entrar_com_senha_trocada
from juridico.api.app import montar_servicos
from juridico.casos_de_uso.contas import ErroConta
from juridico.casos_de_uso.resumo import LINHAS_MAX, montar
from juridico.infra import copia_seguranca as cs, relogio
from juridico.infra.banco import MIGRACOES, Banco, versoes_do_programa
from juridico.infra.mensagens import Smtp
from test_analise import _usuario
from test_intimacoes import HOJE, DjenFalso, _adv, _auditoria, _caso, _item, _ligado, _prazo, feriados, relogio_parado  # noqa: F401


class Carteiro(Smtp):
    """É um `Smtp` (o resumo só sai com e-mail de verdade configurado), mas guarda em vez de enviar."""
    def __init__(self, erros=0):
        super().__init__("smtp.invalid", 587, "u", "s", "r@example.com")
        self.enviadas, self.erros = [], erros

    def enviar(self, m):
        if self.erros:
            self.erros -= 1
            raise OSError("sem rede")
        self.enviadas.append(m)


def _dono(s, caso, usuario):
    t = s.banco.t("casos")
    with s.banco.transacao() as c:
        c.execute(update(t).where(t.c.id == caso).values(advogado_id=usuario.id))


def _na_agenda(s, u, pid):
    return next(x for x in s.agenda.ver(u)["prazos"] if x["id"] == pid)


# ------------------------------------------------------------------ quem responde
def test_sem_escolha_vale_o_advogado_do_caso_e_sem_ele_ninguem(servicos, relogio_parado):
    u, colega, caso = _adv(servicos), _adv(servicos), _caso(servicos)
    p = _prazo(servicos, u, caso, HOJE)
    v = servicos.agenda.ver(u)
    assert v["prazos"][0]["responsavel"] is None and v["sem_responsavel"] == 1
    _dono(servicos, caso, u)
    assert _na_agenda(servicos, u, p["id"])["responsavel"] == {"id": u.id, "nome": u.nome, "escolhido": False}
    servicos.agenda.definir(u, p["id"], colega.id, None)
    assert _na_agenda(servicos, colega, p["id"])["responsavel"] == {"id": colega.id, "nome": colega.nome, "escolhido": True}
    assert servicos.agenda.ver(u)["sem_responsavel"] == 0
    servicos.agenda.definir(u, p["id"], None, None)                         # volta para o advogado do caso
    assert _na_agenda(servicos, u, p["id"])["responsavel"]["id"] == u.id
    assert _auditoria(servicos).count("prazo.responsavel") == 2 and servicos.auditoria.verificar()["ok"]


def test_so_responde_quem_ve_o_caso(servicos, relogio_parado):
    u, assistente, admin = _adv(servicos), _usuario(servicos, "assistente", ["consumidor"]), _usuario(servicos, "admin", [])
    outra_area, contador = _adv(servicos, ["penal"]), _usuario(servicos, "contador", [])
    p = _prazo(servicos, u, _caso(servicos), HOJE)
    d = servicos.agenda.equipe_do_prazo(u, p["id"])
    assert {x["id"] for x in d["pessoas"]} == {u.id, assistente.id, admin.id}
    assert d["advogado_do_caso"] is None and d["responsavel_id"] is None and d["vencimento"] == p["vencimento"]
    for quem in (outra_area.id, contador.id, "00000000-0000-4000-8000-000000000000"):
        with pytest.raises(ErroConta, match="não pode responder"):
            servicos.agenda.definir(u, p["id"], quem, None)
    for acao in (lambda: servicos.agenda.definir(outra_area, p["id"], u.id, None), lambda: servicos.agenda.equipe_do_prazo(outra_area, p["id"]),
                 lambda: servicos.agenda.definir(u, "nao-existe", u.id, None)):
        with pytest.raises(ErroConta, match="prazo não encontrado"):           # a mesma resposta: não conta que o prazo existe
            acao()


def test_quem_saiu_ou_mudou_de_area_deixa_o_prazo_sem_responsavel(servicos, relogio_parado):
    admin, u, sai, muda = _usuario(servicos, "admin", []), _adv(servicos), _adv(servicos), _adv(servicos)
    a, b = (_prazo(servicos, u, _caso(servicos), HOJE) for _ in range(2))
    servicos.agenda.definir(u, a["id"], sai.id, None)
    servicos.agenda.definir(u, b["id"], muda.id, None)
    assert servicos.agenda.ver(u)["sem_responsavel"] == 0
    servicos.contas.desativar(admin, sai.id)
    servicos.contas.definir_areas(admin, muda.id, ["penal"])
    v = servicos.agenda.ver(u)
    assert v["sem_responsavel"] == 2 and all(x["responsavel"] is None for x in v["prazos"])
    _dono(servicos, _na_agenda(servicos, u, a["id"])["caso"]["id"], u)                # com advogado no caso, volta para ele
    assert _na_agenda(servicos, u, a["id"])["responsavel"] == {"id": u.id, "nome": u.nome, "escolhido": False}
    assert servicos.agenda.equipe_do_prazo(u, a["id"])["responsavel_id"] is None      # o formulário não oferece quem saiu


def test_conta_de_exemplo_so_responde_por_caso_de_exemplo(servicos, relogio_parado):
    u, ficticio, real, exemplo = _adv(servicos), _adv(servicos), _caso(servicos), _caso(servicos)
    with servicos.banco.transacao() as c:
        for tabela, rid in (("usuarios", ficticio.id), ("casos", exemplo)):
            c.execute(insert(servicos.banco.t("dados_exemplo")).values(tabela=tabela, id=rid, criado_em="2026-11-01T00:00:00Z"))
    p, q = _prazo(servicos, u, real, HOJE), _prazo(servicos, u, exemplo, HOJE)
    assert ficticio.id not in {x["id"] for x in servicos.agenda.equipe_do_prazo(u, p["id"])["pessoas"]}
    with pytest.raises(ErroConta, match="não pode responder"):
        servicos.agenda.definir(u, p["id"], ficticio.id, None)
    servicos.agenda.definir(u, q["id"], ficticio.id, None)
    assert _na_agenda(servicos, u, q["id"])["responsavel"]["id"] == ficticio.id


# ------------------------------------------------------------------ a data interna
def test_data_interna_entre_hoje_e_o_vencimento_e_nao_muda_a_situacao(servicos, relogio_parado):
    u = _adv(servicos)
    p = _prazo(servicos, u, _caso(servicos), HOJE, 20)
    vence = date.fromisoformat(p["vencimento"])
    for dia, erro in ((vence + timedelta(days=1), "até o dia do vencimento"), (HOJE - timedelta(days=1), "passado")):
        with pytest.raises(ErroConta, match=erro):
            servicos.agenda.definir(u, p["id"], None, dia)
    servicos.agenda.definir(u, p["id"], u.id, HOJE + timedelta(days=2))
    x = _na_agenda(servicos, u, p["id"])
    assert x["interno_em"] == "2026-11-12" and not x["interno_atrasado"] and x["situacao"] == "no_prazo" and x["vencimento"] == p["vencimento"]
    relogio_parado(days=3)
    x = _na_agenda(servicos, u, p["id"])
    assert x["interno_atrasado"] and x["situacao"] == "no_prazo"
    servicos.agenda.definir(u, p["id"], None, date(2026, 11, 12))              # trocar só a pessoa não esbarra na data que já passou
    assert _na_agenda(servicos, u, p["id"])["interno_em"] == "2026-11-12"
    servicos.agenda.definir(u, p["id"], None, None)
    assert _na_agenda(servicos, u, p["id"])["interno_em"] is None


def test_prazo_cumprido_nao_troca_de_mao_e_guardar_igual_nao_registra(servicos, relogio_parado):
    u = _adv(servicos)
    p = _prazo(servicos, u, _caso(servicos), HOJE)
    for _ in range(2):
        servicos.agenda.definir(u, p["id"], u.id, None)
    assert _auditoria(servicos).count("prazo.responsavel") == 1
    servicos.agenda.cumprir(u, p["id"], True)
    with pytest.raises(ErroConta, match="cumprido"):
        servicos.agenda.definir(u, p["id"], None, None)


def test_a_data_interna_vai_para_o_calendario_sem_dado_do_caso(servicos, relogio_parado):
    u = _adv(servicos)
    p = _prazo(servicos, u, _caso(servicos), HOJE, 20, descricao="réplica do FULANO DE TAL")
    servicos.agenda.definir(u, p["id"], u.id, HOJE + timedelta(days=6))
    texto = servicos.agenda.arquivo(u, {}).replace("\r\n ", "")
    assert texto.count("BEGIN:VEVENT") == 2 and "DTSTART;VALUE=DATE:20261116" in texto and f"UID:{p['id']}-interna@" in texto
    assert "FULANO" not in texto and u.nome not in texto
    servicos.agenda.definir(u, p["id"], u.id, date.fromisoformat(p["vencimento"]))
    assert servicos.agenda.arquivo(u, {}).count("BEGIN:VEVENT") == 1             # no mesmo dia, um só


# ------------------------------------------------------------------ o texto do resumo
def _x(n, vence, situacao="no_prazo", quem="Pessoa A", interna=None, area="consumidor"):
    return {"id": str(n), "vencimento": vence, "situacao": situacao, "caso": {"id": "c", "numero": f"2026-{n:04}"}, "area": area,
            "responsavel": {"id": "u", "nome": quem} if quem else None, "interno_em": interna}


def test_resumo_poe_cada_prazo_uma_vez_e_do_mais_grave_ao_menos():
    m = montar([_x(1, "2026-11-03", "vencido"), _x(2, "2026-11-10", "urgente"), _x(3, "2026-12-20", interna="2026-11-09"),
                _x(4, "2026-11-16", quem=None), _x(5, "2026-12-01", quem=None), _x(6, "2026-12-02")], 2, HOJE)
    blocos = [b.splitlines()[0] for b in m.corpo.split("\n\n")]
    assert blocos[:6] == ["Vencidos, ainda sem marcar como cumpridos (1):", "Vencem hoje (1):", "Data interna hoje ou já passada (1):",
                          "Vencem nos próximos 7 dias (1):", "Sem responsável (1):", "Publicações do Diário esperando leitura: 2."]
    assert m.assunto == "Hoje: 5 prazos e 2 publicações" and "2026-0006" not in m.corpo     # o do dia 02/12 ainda pode esperar
    assert m.corpo.count("2026-0004") == 1 and "SEM RESPONSÁVEL" in m.corpo and "03/11/2026: caso 2026-0001" in m.corpo


def test_resumo_sem_nada_nao_existe_e_o_longo_e_cortado_com_aviso():
    assert montar([], 0, HOJE) is None and montar([_x(1, "2026-12-20")], 0, HOJE) is None
    m = montar([_x(n, "2026-11-10", "urgente") for n in range(LINHAS_MAX + 4)], 0, HOJE)
    assert "- e mais 4, na Agenda" in m.corpo and m.assunto == f"Hoje: {LINHAS_MAX + 4} prazos"
    assert montar([], 1, HOJE).assunto == "Hoje: 1 publicação" and montar([_x(1, "2026-11-10")], 0, HOJE).assunto == "Hoje: 1 prazo"


# ------------------------------------------------------------------ quando sai, para quem, uma vez por dia
def test_sem_email_do_escritorio_nao_liga_nem_sai(servicos, relogio_parado):
    u = _adv(servicos)
    assert servicos.resumo.situacao(u) == {"ligado": False, "tem_email": False}
    with pytest.raises(ErroConta, match="e-mail do escritório"):
        servicos.resumo.ligar(u, True)
    servicos.resumo.entregador = Carteiro()
    assert servicos.resumo.ligar(u, True) == {"ligado": True, "tem_email": True}
    servicos.resumo.entregador = None                                            # tiraram a configuração depois
    assert servicos.resumo.rodar() == 0 and servicos.resumo.ligar(u, False)["ligado"] is False


def test_resumo_uma_vez_por_dia_util_no_horario(servicos, relogio_parado):
    c = servicos.resumo.entregador = Carteiro()
    u = _adv(servicos)
    _prazo(servicos, u, _caso(servicos), HOJE - timedelta(days=30), 5)              # vencido: todo dia há o que avisar
    servicos.resumo.ligar(u, True)
    servicos.resumo.rodar()                                                        # terça 10/11, 12h de Brasília
    servicos.resumo.rodar()
    assert len(c.enviadas) == 1
    relogio_parado(hours=18, minutes=59)                                           # quarta, 6h59
    servicos.resumo.rodar()
    assert len(c.enviadas) == 1
    relogio_parado(minutes=1)
    servicos.resumo.rodar()
    assert len(c.enviadas) == 2                                                    # quarta, 7h
    relogio_parado(days=1, hours=13)                                               # quinta, 20h: tarde demais
    servicos.resumo.rodar()
    assert len(c.enviadas) == 2
    relogio_parado(days=2)                                                         # sábado
    relogio_parado(hours=-8)
    servicos.resumo.rodar()
    assert len(c.enviadas) == 2
    relogio_parado(days=2)                                                         # segunda, 12h
    servicos.resumo.rodar()
    assert len(c.enviadas) == 3 and _auditoria(servicos).count("resumo.enviado") == 3


def test_cada_um_recebe_o_que_e_seu_e_o_que_esta_sem_dono(servicos, relogio_parado):
    c = servicos.resumo.entregador = Carteiro()
    admin, u, colega = _usuario(servicos, "admin", [], "adm@example.com"), _adv(servicos), _adv(servicos)
    meu, dele, solto = (_prazo(servicos, u, _caso(servicos), HOJE, 2, descricao="réplica do FULANO DE TAL") for _ in range(3))
    servicos.agenda.definir(u, meu["id"], u.id, None)
    servicos.agenda.definir(u, dele["id"], colega.id, None)
    _prazo(servicos, _adv(servicos, ["penal"]), _caso(servicos, "penal"), HOJE, 2)
    numero = {x["id"]: x["caso"]["numero"] for x in servicos.agenda.ver(admin)["prazos"]}
    for pessoa in (admin, u):
        servicos.resumo.ligar(pessoa, True)
    servicos.resumo.rodar()
    por = {m.para: m for m in c.enviadas}
    email = servicos.contas.para_resumo(u.id)[1]
    assert set(por) == {"adm@example.com", email}                                   # o colega não ligou, não recebe
    corpo = por[email].corpo
    assert numero[meu["id"]] in corpo and numero[solto["id"]] in corpo and numero[dele["id"]] not in corpo
    assert all(n in por["adm@example.com"].corpo for n in numero.values()) and len(numero) == 4
    assert all("FULANO" not in m.corpo and "réplica" not in m.corpo for m in c.enviadas)


def test_conta_as_publicacoes_novas_sem_numero_do_processo(servicos, relogio_parado):
    u = _ligado(servicos, DjenFalso([_item()]))
    c = servicos.resumo.entregador = Carteiro()
    servicos.resumo.ligar(u, True)
    servicos.resumo.rodar()
    assert c.enviadas[0].assunto == "Hoje: 1 publicação" and "0001234" not in c.enviadas[0].corpo and "FULANO" not in c.enviadas[0].corpo


def test_falha_no_envio_tenta_de_novo_depois_e_nao_perde_o_dia(servicos, relogio_parado):
    c = servicos.resumo.entregador = Carteiro(erros=1)
    u = _adv(servicos)
    _prazo(servicos, u, _caso(servicos), HOJE, 2)
    servicos.resumo.ligar(u, True)
    assert servicos.resumo.rodar() == 0 and c.enviadas == []
    servicos.resumo.rodar()                                                        # antes da meia hora, espera
    assert c.enviadas == [] and c.erros == 0
    relogio_parado(minutes=31)
    servicos.resumo.rodar()
    servicos.resumo.rodar()
    assert len(c.enviadas) == 1


def test_dia_sem_nada_e_conta_desativada_nao_mandam(servicos, relogio_parado):
    c = servicos.resumo.entregador = Carteiro()
    admin, u, sai = _usuario(servicos, "admin", []), _adv(servicos), _adv(servicos)
    for pessoa in (u, sai):
        servicos.resumo.ligar(pessoa, True)
    servicos.resumo.rodar()
    assert c.enviadas == []
    _prazo(servicos, u, _caso(servicos), HOJE, 2)
    servicos.contas.desativar(admin, sai.id)
    relogio_parado(days=1)
    servicos.resumo.rodar()
    assert [m.para for m in c.enviadas] == [servicos.contas.para_resumo(u.id)[1]]
    assert servicos.contas.para_resumo(sai.id) is None


def test_a_fila_chama_o_resumo(servicos, relogio_parado):
    c = servicos.resumo.entregador = Carteiro()
    u = _adv(servicos)
    _prazo(servicos, u, _caso(servicos), HOJE, 2)
    servicos.resumo.ligar(u, True)
    assert servicos.fila.rodar_agenda() == 0 and len(c.enviadas) == 1


# ------------------------------------------------------------------ a cópia antes de atualizar o banco
def _banco_antigo(local, versao):
    from alembic import command
    from alembic.config import Config
    b = Banco.em_arquivo(local.banco)
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRACOES))
    with b.engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, versao)
    b.fechar()


def _versao(arq):
    con = sqlite3.connect(arq)
    try:
        return con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    finally:
        con.close()


@SO_SQLITE
def test_banco_antigo_ganha_copia_antes_de_mudar(tmp_path):
    from juridico import locais
    local = locais.Local(tmp_path / "Antigo").criar()
    _banco_antigo(local, "0016")
    s = montar_servicos(local, modelo_ia=None)
    s.banco.fechar()
    copias = cs.listar(local)
    assert len(copias) == 1 and _versao(copias[0] / "juridico.db") == "0016" and _versao(local.banco) == versoes_do_programa()[0] == "0017"
    s = montar_servicos(local, modelo_ia=None)                                     # já atualizado: abrir de novo não copia
    s.banco.fechar()
    assert len(cs.listar(local)) == 1


@SO_SQLITE
def test_se_a_copia_falhar_o_banco_nao_muda(tmp_path, monkeypatch):
    from juridico import locais
    local = locais.Local(tmp_path / "SemEspaco").criar()
    _banco_antigo(local, "0016")

    def cheio(*a, **k):
        raise OSError("disco cheio")
    monkeypatch.setattr(cs, "fazer", cheio)
    with pytest.raises(OSError, match="disco cheio"):
        montar_servicos(local, modelo_ia=None)
    assert _versao(local.banco) == "0016"


@SO_SQLITE
def test_banco_de_um_programa_mais_novo_nao_gasta_as_copias(tmp_path):
    """Abrir um programa antigo várias vezes não pode empurrar para fora as cópias boas."""
    from juridico import locais
    local = locais.Local(tmp_path / "MaisNovo").criar()
    _banco_antigo(local, "0016")
    con = sqlite3.connect(local.banco)
    con.execute("UPDATE alembic_version SET version_num = '9999'")
    con.commit()
    con.close()
    with pytest.raises(Exception, match="9999"):
        montar_servicos(local, modelo_ia=None)
    assert cs.listar(local) == [] and _versao(local.banco) == "9999"


@SO_SQLITE
def test_banco_novo_nao_faz_copia(tmp_path):
    from juridico import locais
    local = locais.Local(tmp_path / "Novo")
    s = montar_servicos(local, modelo_ia=None)
    s.banco.fechar()
    assert cs.listar(local) == []


# ------------------------------------------------------------------ as rotas
def test_rotas_do_responsavel_e_do_resumo(app, cliente, servicos):
    dia = (relogio.agora() - timedelta(hours=3)).date()
    criar_admin(cliente, servicos)
    conta, email, senha = criar_usuario(cliente, "advogado", ("consumidor",))
    _, email_p, senha_p = criar_usuario(cliente, "advogado", ("penal",))
    _, email_c, senha_c = criar_usuario(cliente, "contador", ())
    adv, penal, contador = (entrar_com_senha_trocada(app, e, x) for e, x in ((email, senha), (email_p, senha_p), (email_c, senha_c)))
    caso = _caso(servicos)
    r = adv.post(f"/api/casos/{caso}/calculos/prazo", json={"rito": "cpc", "evento": "ato", "data_evento": dia.isoformat(), "dias": 10})
    assert r.status_code == 200, r.text
    url = f"/api/prazos/{r.json()['id']}/responsavel"
    eu = conta["id"]
    assert TestClient(app, headers=APP).put(url, json={}).status_code == 401 and contador.get(url).status_code == 403
    assert penal.get(url).status_code == 404 and penal.put(url, json={"responsavel_id": eu}).status_code == 404
    assert eu in {x["id"] for x in adv.get(url).json()["pessoas"]}
    r = adv.put(url, json={"responsavel_id": eu, "interno_em": dia.isoformat()})
    assert r.status_code == 200, r.text
    p = adv.get("/api/agenda").json()["prazos"][0]
    assert p["responsavel"]["id"] == eu and p["interno_em"] == dia.isoformat()
    assert adv.put(url, json={"interno_em": "ontem"}).status_code == 422 and adv.put(url, json={"responsavel_id": "x' OR 1=1"}).status_code == 422
    assert adv.get("/api/agenda/resumo").json() == {"ligado": False, "tem_email": False}
    r = adv.post("/api/agenda/resumo", json={"ligar": True})
    assert r.status_code == 422 and "configurado" in r.json()["erro"]
    assert contador.get("/api/agenda/resumo").status_code == 403
    assert json.dumps(p, ensure_ascii=False).count("@") == 0                       # o e-mail de quem responde não vai para a tela


def test_relogio_do_resumo_usa_brasilia(servicos, monkeypatch):
    """23h de domingo em Brasília já é segunda em UTC: o resumo não pode sair."""
    c = servicos.resumo.entregador = Carteiro()
    u = _adv(servicos)
    servicos.resumo.ligar(u, True)
    t = servicos.banco.t("resumos_diarios")
    monkeypatch.setattr(relogio, "agora", lambda: datetime(2026, 11, 9, 2, 0, tzinfo=timezone.utc))
    servicos.resumo.rodar()
    with servicos.banco.leitura() as conn:
        assert conn.execute(select(t.c.ultimo_dia)).scalar() is None and c.enviadas == []
