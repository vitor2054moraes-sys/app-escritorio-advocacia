"""Sessão 19 — módulo 7 parte 2: as certidões do caso e as leis citadas vigiadas (`casos_de_uso/monitoramento.py`).

Respostas do usuário (18/12/2026): só as leis citadas nos casos; alerta para a equipe no app e por e-mail; a validade é a
que a equipe digita, e o alerta sai 15 dias antes. Nenhum teste vai à rede: o leitor de leis é falso."""
import subprocess
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from conftest import APP, entrar
from juridico.casos_de_uso import monitoramento as mon
from juridico.casos_de_uso.casos import Ator, CasoNaoEncontrado
from juridico.casos_de_uso.contas import ErroConta
from juridico.infra import leis, relogio
from test_analise import IaFalsa, _analisar, _caso_pronto, _usuario
from test_cadastro_e_segundo_fator import caixa
from test_processos import SENHA, _caso

TEXTO = "**Art. 26.** O direito de reclamar pelos vícios aparentes ou de fácil constatação caduca em: I - trinta dias"


@pytest.fixture
def relogio_parado(monkeypatch):
    agora = {"t": relogio.agora().replace(hour=15, minute=0, second=0, microsecond=0)}   # meio da tarde em Brasília
    monkeypatch.setattr(relogio, "agora", lambda: agora["t"])

    def andar(**kw):
        agora["t"] += timedelta(**kw)
    return andar


def _encerrar(servicos, cid):
    """Direto no banco: o que se testa aqui é o que a vigilância faz com caso encerrado, não o fluxo até lá."""
    t = servicos.banco.t("casos")
    with servicos.banco.transacao() as c:
        c.execute(update(t).where(t.c.id == cid).values(status="encerrado", motivo_encerramento="concluido"))


def _dia(dias=0) -> str:
    return (mon.hoje() + timedelta(days=dias)).isoformat()


def _alertas(servicos, tipo=None):
    a = servicos.banco.t("alertas")
    with servicos.banco.leitura() as c:
        q = select(a)
        return c.execute(q.where(a.c.tipo == tipo) if tipo else q).all()


def _auditoria(servicos) -> str:
    a = servicos.banco.t("auditoria")
    with servicos.banco.leitura() as c:
        return "\n".join(f"{r.acao} {r.detalhe_json}" for r in c.execute(select(a.c.acao, a.c.detalhe_json)))


# ------------------------------------------------------------------ certidões
def _certidao(servicos, usuario, cid, valida, **mudar):
    dados = {"fonte_id": "cert_cndt", "resultado": "negativa", "emitida_em": _dia(-10), "valida_ate": valida}
    return servicos.certidoes.registrar(usuario, cid, **{**dados, **mudar})


def test_registrar_guarda_de_quem_e_cifrado_e_audita_sem_ele(servicos):
    adv, cid = _usuario(servicos, "advogado", ["consumidor"]), _caso(servicos)
    r = _certidao(servicos, adv, cid, _dia(100), sobre="vendedor do imóvel")
    assert r["estado"] == "valida" and r["nome"].startswith("Certidão Negativa de Débitos Trabalhistas")
    assert r["sobre"] == "vendedor do imóvel" and r["resultado_texto"] == "negativa" and r["dias_para_vencer"] == 100
    x = servicos.banco.t("certidoes")
    with servicos.banco.leitura() as c:
        linha = c.execute(select(x)).first()
    assert "vendedor" not in (linha.sobre_cifrado or "") and linha.valida_ate == _dia(100)
    assert "certidao.registrada" in _auditoria(servicos) and "vendedor" not in _auditoria(servicos)
    lista = servicos.certidoes.listar(adv, cid)
    assert [c["id"] for c in lista["certidoes"]] == [r["id"]] and lista["alerta_dias"] == 15
    assert {t["id"] for t in lista["tipos"]} == {"cert_cndt", "cert_receita_pgfn", "cert_distribuidor_estadual",
                                                 "cert_justica_federal", "cert_protesto", "cert_matricula_imovel"}


@pytest.mark.parametrize("mudar, msg", [
    ({"fonte_id": "cdc"}, "fora do catálogo"), ({"resultado": "talvez"}, "resultado"),
    ({"emitida_em": "2026-02-30"}, "data válida"), ({"emitida_em": "amanhã"}, "data válida"),
    ({"valida_ate": "31/12/2026"}, "data válida"), ({"emitida_em": "2099-01-01"}, "depois de hoje"),
    ({"sobre": "x" * 121}, "120")])
def test_registrar_recusa_o_que_nao_confere(servicos, mudar, msg):
    adv, cid = _usuario(servicos, "advogado", ["consumidor"]), _caso(servicos)
    with pytest.raises(ErroConta, match=msg):
        _certidao(servicos, adv, cid, _dia(30), **mudar)


def test_validade_antes_da_emissao_e_caso_encerrado(servicos):
    adv, cid = _usuario(servicos, "advogado", ["consumidor"]), _caso(servicos)
    with pytest.raises(ErroConta, match="antes da emissão"):
        _certidao(servicos, adv, cid, _dia(-20))
    _encerrar(servicos, cid)
    with pytest.raises(ErroConta, match="encerrado"):
        _certidao(servicos, adv, cid, _dia(30))


def test_alerta_15_dias_antes_uma_vez_so_para_a_equipe_e_sem_de_quem_e(servicos, relogio_parado):
    adv = _usuario(servicos, "advogado", ["consumidor"], email="adv-cons@example.com")
    _usuario(servicos, "assistente", ["consumidor"], email="assist-cons@example.com")
    _usuario(servicos, "advogado", ["civel"], email="adv-civel@example.com")
    _usuario(servicos, "admin", email="chefe@example.com")
    cid = _caso(servicos)
    _certidao(servicos, adv, cid, _dia(20), sobre="vendedor do imóvel")
    assert servicos.certidoes.alertar_vencendo() == 0                      # faltam 20 dias
    relogio_parado(days=5)                                                 # faltam 15
    assert servicos.certidoes.alertar_vencendo() == 1
    assert servicos.certidoes.alertar_vencendo() == 0                      # uma vez só
    [a] = _alertas(servicos, "certidao")
    assert a.gravidade == "media" and "vence em" in a.mensagem and "vendedor" not in a.mensagem
    emails = [m for m in caixa(servicos) if "Alerta num caso" in m]
    para = sorted(m.splitlines()[0] for m in emails)
    assert para == ["Para: adv-cons@example.com", "Para: assist-cons@example.com"]   # nem outra área, nem o admin
    assert all("vendedor" not in m and "Caso " in m for m in emails)
    lista = servicos.certidoes.listar(adv, cid)
    assert lista["certidoes"][0]["estado"] == "vence_em_breve" and len(lista["alertas"]) == 1
    assert servicos.certidoes.equipe.marcar_visto(adv, cid, a.id) == {"vistos": 1}
    assert servicos.certidoes.listar(adv, cid)["alertas"] == []
    relogio_parado(days=16)
    assert servicos.certidoes.listar(adv, cid)["certidoes"][0]["estado"] == "vencida"


def test_ja_vencida_alerta_alto_e_sem_equipe_vai_para_o_admin(servicos, relogio_parado):
    _usuario(servicos, "admin", email="chefe@example.com")
    adv = _usuario(servicos, "advogado", ["consumidor"], email="adv-cons@example.com")
    cid = _caso(servicos, area="tributario")             # ninguém da equipe é desta área
    with pytest.raises(CasoNaoEncontrado):
        _certidao(servicos, adv, cid, _dia(3))           # e o advogado de outra área nem vê o caso
    admin = _usuario(servicos, "admin", email="admin2@example.com")
    _certidao(servicos, admin, cid, _dia(0), emitida_em=_dia(-30))
    relogio_parado(days=1)
    assert servicos.certidoes.alertar_vencendo() == 1
    [a] = _alertas(servicos, "certidao")
    assert a.gravidade == "alta" and "venceu em" in a.mensagem
    para = sorted(m.splitlines()[0] for m in caixa(servicos) if "Alerta num caso" in m)
    assert para == ["Para: admin2@example.com", "Para: chefe@example.com"]


def test_trocar_por_uma_nova_desativar_e_remover(servicos, relogio_parado):
    adv, cid = _usuario(servicos, "advogado", ["consumidor"]), _caso(servicos)
    velha = _certidao(servicos, adv, cid, _dia(10))
    assert servicos.certidoes.alertar_vencendo() == 1
    nova = _certidao(servicos, adv, cid, _dia(180), emitida_em=_dia(0), substitui=velha["id"])
    with pytest.raises(ErroConta, match="já tinha sido trocada"):
        _certidao(servicos, adv, cid, _dia(180), substitui=velha["id"])
    estados = {c["id"]: c["estado"] for c in servicos.certidoes.listar(adv, cid)["certidoes"]}
    assert estados == {velha["id"]: "trocada", nova["id"]: "valida"}
    relogio_parado(days=170)
    assert servicos.certidoes.desativar(adv, cid, nova["id"])["ativa"] is False
    assert servicos.certidoes.alertar_vencendo() == 0                      # desativada não alerta
    assert servicos.certidoes.remover(adv, cid, velha["id"]) == {"removida": True}
    assert _alertas(servicos, "certidao") == []                            # o alerta da velha saiu junto
    with pytest.raises(mon.CertidaoNaoEncontrada):
        servicos.certidoes.remover(adv, cid, velha["id"])


def test_caso_encerrado_nao_gera_alerta(servicos, relogio_parado):
    adv, cid = _usuario(servicos, "advogado", ["consumidor"]), _caso(servicos)
    _certidao(servicos, adv, cid, _dia(5))
    _encerrar(servicos, cid)
    assert servicos.certidoes.alertar_vencendo() == 0


# ------------------------------------------------------------------ leis citadas
class LeisFalsa:
    """Faz o papel do `infra/leis.Leis`: a leitura devolve `texto`; `problema` vira uma leitura que não confere."""

    def __init__(self):
        self.texto, self.problema, self.erros, self.lidas, self.atualizacoes = TEXTO, None, [], [], 0

    def atualizar_indice(self):
        self.atualizacoes += 1
        return True

    def conferir(self, fonte, artigo, flexivel=False):
        self.lidas.append((fonte["id"], artigo, flexivel))
        if self.erros:
            raise self.erros.pop(0)
        return [leis.Leitura(citacao=artigo, ok=self.problema is None, motivo=self.problema, texto=self.texto,
                             acervo="c9f21b4ab11a", capturada_em="2026-10-13")]


@pytest.fixture
def vigiadas(servicos):
    falsa = LeisFalsa()
    servicos.leis_vigiadas.leis = falsa
    return falsa


def _caso_com_analise(servicos):
    """Caso aberto com a análise (resposta de exemplo: A1 cita o CDC, art. 26, I)."""
    cid, admin = _caso_pronto(servicos)
    servicos.analise.modelo = IaFalsa()
    _analisar(servicos, admin, cid)
    return cid, admin


def _linha_lei(servicos):
    lv = servicos.banco.t("leis_vigiadas")
    with servicos.banco.leitura() as c:
        return c.execute(select(lv)).first()


def test_primeira_leitura_e_a_referencia_e_redacao_nova_vira_alerta(servicos, vigiadas, relogio_parado):
    adv = _usuario(servicos, "advogado", ["consumidor"], email="adv-cons@example.com")
    cid, admin = _caso_com_analise(servicos)
    assert servicos.leis_vigiadas.agendar_vencidos() == 1
    assert servicos.leis_vigiadas.agendar_vencidos() == 0                  # já está na fila
    servicos.fila.rodar_pendentes()
    r = _linha_lei(servicos)
    assert (r.fonte_id, r.artigo, r.situacao) == ("cdc", "art. 26, I", "confere") and r.impressao
    assert vigiadas.lidas == [("cdc", "art. 26, I", True)] and vigiadas.atualizacoes == 1
    assert _alertas(servicos, "lei") == []                                 # a primeira leitura não alerta
    relogio_parado(days=6)
    assert servicos.leis_vigiadas.agendar_vencidos() == 0                  # semanal
    relogio_parado(days=1)
    vigiadas.texto = TEXTO.replace("**", "").replace("  ", " ")            # só forma: a mesma redação
    assert servicos.leis_vigiadas.agendar_vencidos() == 1
    servicos.fila.rodar_pendentes()
    assert _alertas(servicos, "lei") == [] and vigiadas.atualizacoes == 2  # índice: uma vez por dia
    relogio_parado(days=7)
    vigiadas.texto = TEXTO.replace("trinta dias", "quarenta e cinco dias")
    servicos.leis_vigiadas.agendar_vencidos()
    servicos.fila.rodar_pendentes()
    [a] = _alertas(servicos, "lei")
    assert a.caso_id == cid and a.gravidade == "media" and "redação do art. 26, I" in a.mensagem and "A1" in a.mensagem
    assert any("Para: adv-cons@example.com" in m and "redação" in m for m in caixa(servicos))
    v = servicos.leis_vigiadas.listar(adv, cid)
    assert v["ligado"] and [x["artigo"] for x in v["leis"]] == ["art. 26, I"] and v["leis"][0]["afirmacoes"] == ["A1"]
    assert len(v["alertas"]) == 1
    assert "lei.conferida" in _auditoria(servicos)


def test_artigo_revogado_vira_alerta_alto_e_falha_no_meio_nao_apaga_a_memoria(servicos, vigiadas, relogio_parado):
    _usuario(servicos, "advogado", ["consumidor"])
    _caso_com_analise(servicos)
    servicos.leis_vigiadas.agendar_vencidos()
    servicos.fila.rodar_pendentes()
    relogio_parado(days=7)
    vigiadas.erros = [leis.LeisIndisponivel("sem rede")] * 3
    servicos.leis_vigiadas.agendar_vencidos()
    for _ in range(3):
        servicos.fila.rodar_pendentes()
        relogio_parado(minutes=11)
    assert _linha_lei(servicos).situacao == "falhou" and "lei.conferencia_falhou" in _auditoria(servicos)
    relogio_parado(days=7)
    vigiadas.problema = "o dispositivo está revogado segundo o próprio texto"
    servicos.leis_vigiadas.agendar_vencidos()
    servicos.fila.rodar_pendentes()
    [a] = _alertas(servicos, "lei")
    assert a.gravidade == "alta" and "revogado" in a.mensagem
    r = _linha_lei(servicos)
    assert r.situacao == "problema" and "revogado" in r.motivo
    relogio_parado(days=7)
    servicos.leis_vigiadas.agendar_vencidos()
    servicos.fila.rodar_pendentes()
    assert len(_alertas(servicos, "lei")) == 1                             # continua com problema: sem alerta novo


def test_artigo_que_a_conferencia_nao_le_e_caso_encerrado(servicos, vigiadas, relogio_parado):
    cid, admin = _caso_com_analise(servicos)
    vigiadas.erros = [leis.ArtigoInvalido("formato de artigo que a conferência não lê")]
    servicos.leis_vigiadas.agendar_vencidos()
    servicos.fila.rodar_pendentes()
    r = _linha_lei(servicos)
    assert r.situacao == "nao_conferivel" and "não lê" in r.motivo
    _encerrar(servicos, cid)
    relogio_parado(days=8)
    assert servicos.leis_vigiadas.agendar_vencidos() == 0                  # caso encerrado: nada citado
    assert servicos.leis_vigiadas.listar(admin, cid)["leis"] == []


def test_desligada_explica_e_nao_agenda(servicos):
    servicos.leis_vigiadas.leis = None
    cid, admin = _caso_com_analise(servicos)
    assert servicos.leis_vigiadas.agendar_vencidos() == 0
    v = servicos.leis_vigiadas.listar(admin, cid)
    assert not v["ligado"] and "desligada" in v["explicacao"] and v["leis"][0]["situacao"] == "aguardando"


def test_impressao_ignora_forma_e_ve_redacao():
    assert leis.impressao("**Art. 26.**  O direito “x”") == leis.impressao("Art. 26. O direito \"x\"")
    assert leis.impressao("trinta dias") != leis.impressao("quarenta dias")


def test_atualizar_indice_roda_o_update_do_mesmo_pacote():
    chamadas = []

    def executar(comando, **kw):
        chamadas.append(comando)
        return subprocess.CompletedProcess(comando, 0, b"{}", b"")
    lei = leis.Leis(["uvx", "-q", "leis-mcp@0.3.0", "read"], executar)
    lei._memoria[("x", leis.Pedido("1"))] = {}
    assert lei.atualizar_indice() is True and chamadas == [["uvx", "-q", "leis-mcp@0.3.0", "update"]]
    assert lei._memoria == {}                                              # o texto pode ter mudado
    assert leis.Leis(["outro"], executar).atualizar_indice() is False

    def quebra(comando, **kw):
        raise subprocess.TimeoutExpired(comando, 1)
    assert leis.Leis(["uvx", "read"], quebra).atualizar_indice() is False


# ------------------------------------------------------------------ rotas e quem pode
def test_rotas_so_a_equipe_que_ve_o_caso(app, servicos, vigiadas, relogio_parado):
    _usuario(servicos, "advogado", ["consumidor"], email="adv-c@example.com")
    _usuario(servicos, "advogado", ["civel"], email="adv-civel@example.com")
    cid, _ = _caso_com_analise(servicos)
    dono = TestClient(app, headers=APP)
    entrar(dono, "adv-c@example.com", SENHA)
    base = f"/api/casos/{cid}/certidoes"
    corpo = {"fonte_id": "cert_protesto", "resultado": "positiva", "emitida_em": _dia(-1), "valida_ate": _dia(10),
             "sobre": "devedor"}
    r = dono.post(base, json=corpo)
    assert r.status_code == 201, r.text
    xid = r.json()["id"]
    assert dono.post(base, json={**corpo, "valida_ate": "10/10/2026"}).status_code == 422
    assert dono.post(base, json={**corpo, "fonte_id": "cdc"}).status_code == 422
    servicos.certidoes.alertar_vencendo()
    assert [c["alertas"] for c in dono.get("/api/casos").json()["casos"] if c["id"] == cid] == [1]
    v = dono.get(base).json()
    assert v["certidoes"][0]["sobre"] == "devedor" and len(v["alertas"]) == 1
    assert dono.get(f"/api/casos/{cid}/processos").json()["alertas"] == []   # o alerta não vai para o DataJud
    aid = v["alertas"][0]["id"]
    assert dono.post(f"/api/casos/{cid}/alertas/{aid}/visto").json() == {"vistos": 1}
    assert dono.post(f"/api/casos/{cid}/alertas/{xid}/visto").status_code == 404
    assert dono.get(f"/api/casos/{cid}/leis").json()["leis"][0]["artigo"] == "art. 26, I"
    assert dono.post(f"{base}/{xid}/desativar").json()["estado"] == "trocada"
    assert dono.delete(f"{base}/{xid}").json() == {"removida": True}
    outra = TestClient(app, headers=APP)
    entrar(outra, "adv-civel@example.com", SENHA)
    for r in (outra.get(base), outra.post(base, json=corpo), outra.get(f"/api/casos/{cid}/leis")):
        assert r.status_code == 404
