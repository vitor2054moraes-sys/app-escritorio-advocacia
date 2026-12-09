"""Sessão 13 — a fila em segundo plano da análise da IA (`infra/fila.py`; tabela `fila` do schema).

O pedido responde na hora; a chamada roda fora dele. Falha transitória tenta de novo com espera, até 3 vezes; as outras
falham na hora (repetir gastaria créditos). Reinício do servidor não perde a tarefa. A carga não leva dado pessoal."""
import time
from datetime import timedelta

import pytest
from sqlalchemy import select, update

from juridico.casos_de_uso.contas import ErroConta
from juridico.infra import fila as fila_mod
from juridico.infra import ia, relogio
from test_analise import CPF_REAL, NOME_REAL, IaFalsa, _caso_pronto


class IaInstavel(IaFalsa):
    """Falha com os erros da lista, um por chamada, e depois responde."""

    def __init__(self, erros):
        super().__init__()
        self.erros = list(erros)

    def analisar(self, sistema, entrada, schema, area):
        if self.erros:
            self.chamadas.append({"entrada": entrada})
            raise self.erros.pop(0)
        return super().analisar(sistema, entrada, schema, area)


def _transitoria():
    return ia.IaFalhou("a API do Claude não respondeu: APITimeoutError", transitoria=True)


@pytest.fixture
def relogio_parado(monkeypatch):
    """O relógio só anda quando o teste manda (a espera entre as tentativas é de minutos)."""
    agora = {"t": relogio.agora()}
    monkeypatch.setattr(relogio, "agora", lambda: agora["t"])

    def andar(minutos):
        agora["t"] += timedelta(minutes=minutos)
    return andar


def test_pedido_responde_na_hora_e_nao_duplica(servicos):
    servicos.analise.modelo = falsa = IaFalsa()
    cid, admin = _caso_pronto(servicos)
    visto = servicos.analise.analisar(admin, cid)
    assert visto["status"] == "em_analise" and falsa.chamadas == []                  # a IA ainda não foi chamada
    assert visto["analise"]["fila"]["status"] == "pendente" and visto["analise"]["concluida_em"] is None
    with pytest.raises(ErroConta, match="em andamento"):
        servicos.analise.analisar(admin, cid)                                         # dois cliques: uma análise só
    f = servicos.banco.t("fila")
    with servicos.banco.leitura() as c:
        carga = c.execute(select(f.c.carga_json)).scalar()
    assert NOME_REAL not in carga and CPF_REAL not in carga and "geladeira" not in carga   # só ids e números
    assert servicos.fila.rodar_pendentes() == 1 and len(falsa.chamadas) == 1
    assert servicos.casos.ver(admin, cid)["analise"]["fila"]["status"] == "feita"
    assert servicos.fila.rodar_pendentes() == 0                                       # nada roda duas vezes


def test_falha_transitoria_tenta_de_novo_com_espera(servicos, relogio_parado):
    servicos.analise.modelo = instavel = IaInstavel([_transitoria()])
    cid, admin = _caso_pronto(servicos)
    servicos.analise.analisar(admin, cid)
    servicos.fila.rodar_pendentes()
    visto = servicos.casos.ver(admin, cid)
    fl = visto["analise"]["fila"]
    assert visto["status"] == "em_analise" and fl["status"] == "pendente" and fl["tentativas"] == 1
    assert "APITimeoutError" in fl["erro"] and visto["analise"]["erro"] is None       # a análise ainda não falhou
    assert fl["rodar_depois_de"] > relogio.iso(relogio.agora())
    assert servicos.fila.rodar_pendentes() == 0                                       # antes da espera, não roda
    relogio_parado(3)
    assert servicos.fila.rodar_pendentes() == 1
    visto = servicos.casos.ver(admin, cid)
    assert visto["status"] == "pendente" and visto["analise"]["fila"]["status"] == "feita"
    assert len(instavel.chamadas) == 2


def test_tres_falhas_transitorias_desistem_e_registram(servicos, relogio_parado):
    servicos.analise.modelo = IaInstavel([_transitoria() for _ in range(5)])
    cid, admin = _caso_pronto(servicos)
    servicos.analise.analisar(admin, cid)
    for _ in range(fila_mod.TENTATIVAS_MAX):
        servicos.fila.rodar_pendentes()
        relogio_parado(15)
    visto = servicos.casos.ver(admin, cid)
    assert visto["analise"]["fila"]["status"] == "falhou" and visto["analise"]["fila"]["tentativas"] == 3
    assert "APITimeoutError" in visto["analise"]["erro"] and visto["status"] == "em_analise"   # dá para pedir de novo
    au = servicos.banco.t("auditoria")
    with servicos.banco.leitura() as c:
        assert c.execute(select(au.c.acao).where(au.c.acao == "analise.falhou")).first() is not None
    assert servicos.auditoria.verificar()["ok"]


def test_ia_desligada_depois_do_pedido_falha_com_a_explicacao(servicos):
    servicos.analise.modelo = IaFalsa()
    cid, admin = _caso_pronto(servicos)
    servicos.analise.analisar(admin, cid)
    servicos.analise.modelo = None                    # a chave saiu do .env entre o pedido e a vez da tarefa
    servicos.fila.rodar_pendentes()
    visto = servicos.casos.ver(admin, cid)
    assert visto["analise"]["fila"]["status"] == "falhou" and "ANTHROPIC_API_KEY" in visto["analise"]["erro"]


def test_reinicio_do_servidor_nao_perde_a_tarefa(servicos):
    servicos.analise.modelo = IaFalsa()
    cid, admin = _caso_pronto(servicos)
    servicos.analise.analisar(admin, cid)
    f = servicos.banco.t("fila")
    with servicos.banco.transacao() as c:             # o servidor caiu no meio da chamada
        c.execute(update(f).values(status="rodando", tentativas=1))
    assert servicos.fila.rodar_pendentes() == 0       # "rodando" não é pego de novo enquanto o servidor está no ar
    assert servicos.fila.recuperar() == 1             # ao subir de novo, volta para a fila
    assert servicos.fila.rodar_pendentes() == 1
    assert servicos.casos.ver(admin, cid)["status"] == "pendente"


def test_trabalhador_em_segundo_plano(servicos):
    servicos.analise.modelo = IaFalsa()
    cid, admin = _caso_pronto(servicos)
    servicos.fila.iniciar()
    try:
        servicos.analise.analisar(admin, cid)         # o commit acorda o trabalhador (não espera os 30 s do intervalo)
        for _ in range(100):
            if servicos.casos.ver(admin, cid)["status"] != "em_analise":
                break
            time.sleep(0.05)
        assert servicos.casos.ver(admin, cid)["status"] == "pendente"
    finally:
        servicos.fila.parar()


def test_quais_erros_da_api_sao_transitorios():
    class APITimeoutError(Exception):
        pass

    class APIStatusError(Exception):
        def __init__(self, status):
            super().__init__(status)
            self.status_code = status

    assert ia._transitorio(APITimeoutError()) and ia._transitorio(APIStatusError(529))
    assert ia._transitorio(APIStatusError(429)) and not ia._transitorio(APIStatusError(400))
    assert not ia._transitorio(ValueError("JSON quebrado"))


def test_andamento_so_a_situacao_e_sem_registro_de_acesso(app, servicos):
    from fastapi.testclient import TestClient

    from conftest import APP, entrar
    from test_analise import _usuario
    servicos.analise.modelo = IaFalsa()
    cid, _ = _caso_pronto(servicos)
    _usuario(servicos, "advogado", ["consumidor"], email="adv-and@example.com")
    _usuario(servicos, "advogado", ["civel"], email="adv-outra@example.com")
    c = TestClient(app, headers=APP)
    entrar(c, "adv-and@example.com", "frase longa de teste 123")
    c.post(f"/api/casos/{cid}/analise")
    ra = servicos.banco.t("acessos")
    with servicos.banco.leitura() as conn:
        antes = conn.execute(select(ra.c.caso_id).where(ra.c.caso_id == cid)).all()
    j = c.get(f"/api/casos/{cid}/analise/andamento").json()
    assert j["status"] == "em_analise" and j["fila"]["status"] == "pendente" and j["versao"] == 1
    assert "relato" not in j and "analise" not in j                                  # só a situação
    with servicos.banco.leitura() as conn:
        assert conn.execute(select(ra.c.caso_id).where(ra.c.caso_id == cid)).all() == antes
    servicos.fila.rodar_pendentes()
    assert c.get(f"/api/casos/{cid}/analise/andamento").json()["status"] == "pendente"
    outra = TestClient(app, headers=APP)
    entrar(outra, "adv-outra@example.com", "frase longa de teste 123")
    assert outra.get(f"/api/casos/{cid}/analise/andamento").status_code == 404        # outra área: nem sabe que existe


def test_agenda_roda_e_erro_numa_nao_para_as_outras(servicos):
    """Sessão 15: a consulta diária do DataJud entra pela agenda do trabalhador."""
    chamadas = []

    def quebra():
        raise RuntimeError("falha de teste")
    servicos.fila.agenda(quebra)
    servicos.fila.agenda(lambda: chamadas.append(1) or 2)
    assert servicos.fila.rodar_agenda() == 2 and chamadas == [1]     # a do DataJud (desligado nos testes) põe 0
