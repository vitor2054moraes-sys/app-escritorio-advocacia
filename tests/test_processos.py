"""Sessão 15 — módulo 7: processos do caso no DataJud (`dominio/processos.py`, `infra/datajud.py`,
`casos_de_uso/processos.py`, as rotas e a consulta diária pela fila).

Decisões do usuário (09/12/2026): a equipe consulta; o número é conferido aqui pelos dígitos do CNJ; só a equipe vê;
consulta automática; resultado guardado (cifrado). Nenhum teste vai à rede: o adaptador é falso ou `_abrir` é trocada.
Todos os números são FICTÍCIOS, montados por `com_digitos`."""
import io
import json
import urllib.error
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from conftest import APP, cliente_no_banco, entrar
from juridico.casos_de_uso.casos import Ator
from juridico.casos_de_uso.contas import ErroConta
from juridico.casos_de_uso.processos import ConsultaRecente, ProcessoNaoEncontrado
from juridico.dominio import processos as dp
from juridico.infra import datajud as dj
from juridico.infra import fila as fila_mod
from juridico.infra import relogio
from test_analise import _usuario

SENHA = "frase longa de teste 123"
NUM = dp.com_digitos(1234, 2025, 8, 26, 100)            # TJSP, fictício
NUM_TRF = dp.com_digitos(55, 2024, 4, 4, 7000)           # TRF4, fictício


# ------------------------------------------------------------------ apoio
def _fonte(numero=NUM, movimentos=None, grau="G1", sigilo=0, **extra):
    movimentos = movimentos if movimentos is not None else [
        {"codigo": 26, "nome": "Distribuição", "dataHora": "2025-03-10T09:00:00.000Z"},
        {"codigo": 51, "nome": "Conclusão", "dataHora": "20250312140000"},
    ]
    return {"numeroProcesso": numero, "grau": grau, "nivelSigilo": sigilo, "classe": {"codigo": 7, "nome": "Procedimento Comum Cível"},
            "orgaoJulgador": {"nome": "1ª Vara Cível"}, "assuntos": [{"nome": "Indenização por Dano Moral"}],
            "dataAjuizamento": "20250310000000", "movimentos": movimentos, **extra}


class DataJudFalso:
    """Devolve `respostas[numero]` (lista de fontes) ou levanta o erro da vez."""
    modo = "real"

    def __init__(self, respostas=None, erros=None):
        self.respostas = respostas if respostas is not None else {NUM: [_fonte()]}
        self.erros = list(erros or [])
        self.chamadas = []

    def buscar(self, alias, numero):
        self.chamadas.append((alias, numero))
        if self.erros:
            raise self.erros.pop(0)
        return self.respostas.get(numero, [])


@pytest.fixture
def relogio_parado(monkeypatch):
    agora = {"t": relogio.agora()}
    monkeypatch.setattr(relogio, "agora", lambda: agora["t"])

    def andar(**kw):
        agora["t"] += timedelta(**kw)
    return andar


def _caso(servicos, area="consumidor"):
    return servicos.casos.criar(Ator.sistema(), cliente_no_banco(servicos), area, "nenhuma", [])


def _pronto(servicos, falso=None):
    servicos.processos.datajud = falso if falso is not None else DataJudFalso()
    return _usuario(servicos, "advogado", ["consumidor"]), _caso(servicos)


def _linha(servicos, mid):
    m = servicos.banco.t("monitoramentos")
    with servicos.banco.leitura() as c:
        return c.execute(select(m).where(m.c.id == mid)).first()


def _auditoria(servicos) -> str:
    a = servicos.banco.t("auditoria")
    with servicos.banco.leitura() as c:
        return "\n".join(f"{r.acao} {r.detalhe_json}" for r in c.execute(select(a.c.acao, a.c.detalhe_json)))


# ------------------------------------------------------------------ o número CNJ (puro)
def test_digitos_do_cnj_conferem_e_qualquer_digito_trocado_e_recusado():
    assert len(NUM) == 20 and dp.digitos_conferem(NUM)
    assert dp.normalizar(dp.formatar(NUM)) == NUM == dp.normalizar(f"  {NUM} ")
    assert dp.formatar(NUM) == f"{NUM[:7]}-{NUM[7:9]}.{NUM[9:13]}.{NUM[13]}.{NUM[14:16]}.{NUM[16:]}"
    for i in range(20):                                    # o módulo 97 pega todo erro de um dígito
        errado = NUM[:i] + str((int(NUM[i]) + 1) % 10) + NUM[i + 1:]
        assert not dp.digitos_conferem(errado), i
    trocado = NUM[:7] + NUM[8] + NUM[7] + NUM[9:] if NUM[7] != NUM[8] else None
    if trocado:
        assert not dp.digitos_conferem(trocado)


@pytest.mark.parametrize("texto, msg", [
    ("123", "20 dígitos"), (NUM[:-1] + str((int(NUM[-1]) + 3) % 10), "verificadores"), ("0001234-AB.2025.8.26.0100", "padrão"),
    ("1" * 41, "padrão"), (None, "padrão")])
def test_numero_invalido(texto, msg):
    with pytest.raises(dp.NumeroInvalido, match=msg):
        dp.normalizar(texto)


@pytest.mark.parametrize("j, tr, alias", [(8, 26, "tjsp"), (8, 7, "tjdft"), (8, 16, "tjpr"), (8, 1, "tjac"),
                                          (8, 27, "tjto"), (4, 1, "trf1"), (4, 6, "trf6"), (5, 0, "tst"),
                                          (5, 9, "trt9"), (5, 24, "trt24"), (3, 0, "stj")])
def test_tribunal_conferido(j, tr, alias):
    t = dp.tribunal(dp.com_digitos(1, 2025, j, tr, 1))
    assert t.alias == alias and t.sigla == alias.upper() and dj._ALIAS.match(alias)


@pytest.mark.parametrize("j, tr, msg", [(1, 0, "site do tribunal"), (6, 16, "Eleitoral"), (7, 0, "Militar"),
                                        (9, 26, "Militar Estadual"), (8, 28, "não existe"), (4, 7, "não existe"),
                                        (5, 25, "não existe"), (0, 0, "não existe")])
def test_tribunal_fora_da_consulta(j, tr, msg):
    with pytest.raises(dp.NumeroInvalido, match=msg):
        dp.tribunal(dp.com_digitos(1, 2025, j, tr, 1))


# ------------------------------------------------------------------ o resumo (puro)
def test_resumo_so_com_o_necessario_e_andamentos_do_mais_novo():
    f = _fonte(partes=[{"nome": "FULANO DE TAL", "polo": "ativo"}], advogados=["x"])
    s, r = dp.consolidar([f, _fonte(numero=NUM_TRF)], NUM)      # o documento de outro número fica de fora
    assert s == "encontrado"
    assert set(r) == {"instancias", "assuntos", "andamentos", "total_andamentos"}
    assert "FULANO" not in json.dumps(r) and "partes" not in json.dumps(r)
    assert [a["nome"] for a in r["andamentos"]] == ["Conclusão", "Distribuição"]
    assert r["andamentos"][0]["data"] == "2025-03-12T14:00:00" and r["instancias"][0]["ajuizado_em"] == "2025-03-10T00:00:00"
    assert r["instancias"][0]["classe"] == "Procedimento Comum Cível" and r["assuntos"] == ["Indenização por Dano Moral"]


def test_graus_juntos_sem_repetir_e_no_maximo_100():
    muitos = [{"codigo": 1, "nome": f"Ato {i}", "dataHora": f"2025-01-01T00:{i // 60:02d}:{i % 60:02d}"} for i in range(150)]
    s, r = dp.consolidar([_fonte(movimentos=muitos), _fonte(grau="G2", movimentos=muitos[:3]),
                          _fonte(movimentos=muitos[:2])], NUM)
    assert s == "encontrado" and len(r["andamentos"]) == dp.MAX_ANDAMENTOS and r["total_andamentos"] == 153
    assert [i["grau"] for i in r["instancias"]] == ["G1", "G1", "G2"]
    assert r["andamentos"][0]["nome"] == "Ato 149"


def test_andamentos_na_mesma_hora_com_e_sem_codigo_nao_quebram():
    mesma = "2025-03-10T09:00:00Z"
    _, r = dp.consolidar([_fonte(movimentos=[{"codigo": 26, "nome": "B", "dataHora": mesma},
                                             {"nome": "A", "dataHora": mesma}, {"codigo": "x", "nome": "C", "dataHora": mesma},
                                             {"nome": "", "dataHora": mesma}, {"codigo": 1, "nome": "sem data"}])], NUM)
    assert [a["nome"] for a in r["andamentos"]] == ["B", "C", "A"]


def test_sigilo_e_nao_encontrado():
    assert dp.consolidar([], NUM) == ("nao_encontrado", None)
    assert dp.consolidar([_fonte(), _fonte(grau="G2", sigilo=1)], NUM) == ("sigiloso", None)
    assert dp.consolidar([_fonte(sigilo="?")], NUM) == ("sigiloso", None)       # fora do formato: o lado seguro


def test_andamentos_novos():
    _, antes = dp.consolidar([_fonte()], NUM)
    assert dp.novos(None, antes) == []                                          # a primeira consulta é a base
    mov = _fonte()["movimentos"] + [{"codigo": 85, "nome": "Petição", "dataHora": "2025-04-01T10:00:00Z"}]
    _, depois = dp.consolidar([_fonte(movimentos=mov)], NUM)
    assert [a["nome"] for a in dp.novos(antes, depois)] == ["Petição"]
    assert dp.novos(depois, depois) == []
    velho = mov + [{"codigo": 1, "nome": "Ato antigo que saiu do corte", "dataHora": "2020-01-01T00:00:00Z"}]
    assert dp.novos(depois, dp.consolidar([_fonte(movimentos=velho)], NUM)[1]) == []


# ------------------------------------------------------------------ o adaptador (sem rede)
class _Resposta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def _erro_http(codigo):
    return urllib.error.HTTPError("https://x", codigo, "erro", {}, io.BytesIO(b"{}"))


def test_adaptador_manda_so_o_numero_e_le_os_documentos(monkeypatch):
    pedidos = []

    def abrir(pedido, timeout):
        pedidos.append((pedido, timeout))
        return _Resposta(json.dumps({"hits": {"hits": [{"_source": _fonte()}, {"sem": "fonte"}]}}).encode())
    monkeypatch.setattr(dj, "_abrir", abrir)
    d = dj.DataJud("CHAVE-DE-TESTE")
    assert d.buscar("tjsp", NUM) == [_fonte()]
    p, timeout = pedidos[0]
    assert p.full_url == "https://api-publica.datajud.cnj.jus.br/api_publica_tjsp/_search" and p.get_method() == "POST"
    assert json.loads(p.data) == {"query": {"match": {"numeroProcesso": NUM}}, "size": dj.POR_CONSULTA}
    assert p.get_header("Authorization") == "APIKey CHAVE-DE-TESTE" and timeout == dj.TEMPO_S
    assert "CHAVE" not in repr(d)
    with pytest.raises(ValueError):
        d.buscar("api_publica_tjsp/../x", NUM)                    # o tribunal vem da lista conferida
    with pytest.raises(ValueError):
        d.buscar("tjsp", "123")
    assert len(pedidos) == 1


@pytest.mark.parametrize("falha, erro, msg", [
    (_erro_http(429), dj.DataJudIndisponivel, "429"), (_erro_http(503), dj.DataJudIndisponivel, "503"),
    (_erro_http(401), dj.DataJudRecusou, "DATAJUD_API_KEY"), (_erro_http(404), dj.DataJudRecusou, "TJSP"),
    (_erro_http(400), dj.DataJudRecusou, "400"), (urllib.error.URLError("sem rede"), dj.DataJudIndisponivel, "URLError"),
    (TimeoutError(), dj.DataJudIndisponivel, "TimeoutError")])
def test_adaptador_separa_falha_passageira_de_recusa(monkeypatch, falha, erro, msg):
    def abrir(pedido, timeout):
        raise falha
    monkeypatch.setattr(dj, "_abrir", abrir)
    with pytest.raises(erro, match=msg) as e:
        dj.DataJud("CHAVE-DE-TESTE").buscar("tjsp", NUM)
    assert "CHAVE-DE-TESTE" not in str(e.value) and NUM not in str(e.value)


@pytest.mark.parametrize("corpo, erro", [(b"x" * (dj.TAMANHO_MAX + 1), dj.DataJudRecusou),
                                         (b"<html>", dj.DataJudIndisponivel), (b'{"hits": []}', dj.DataJudIndisponivel)])
def test_adaptador_resposta_fora_do_formato(monkeypatch, corpo, erro):
    monkeypatch.setattr(dj, "_abrir", lambda p, timeout: _Resposta(corpo))
    with pytest.raises(erro):
        dj.DataJud("k").buscar("tjsp", NUM)


def test_adaptador_espera_entre_dois_pedidos(monkeypatch):
    monkeypatch.setattr(dj, "_abrir", lambda p, timeout: _Resposta(b'{"hits": {"hits": []}}'))
    esperas, agora = [], {"s": 100.0}
    d = dj.DataJud("k", dormir=esperas.append, agora_s=lambda: agora["s"])
    d.buscar("tjsp", NUM)
    agora["s"] += 0.5
    d.buscar("tjsp", NUM)
    assert esperas == [pytest.approx(dj.INTERVALO_S - 0.5)]


def test_escolher_pelo_ambiente_e_chave_so_no_env_local(monkeypatch, tmp_path):
    monkeypatch.delenv("DATAJUD_API_KEY", raising=False)
    assert dj.escolher(tmp_path) is None                                       # conftest: desligado
    monkeypatch.setenv("JURIDICO_DATAJUD", "")
    assert dj.escolher(tmp_path) is None                                       # sem chave: desligado
    (tmp_path / ".env").write_text("DATAJUD_API_KEY=chave-local\n", encoding="utf-8")
    d = dj.escolher(tmp_path)
    assert isinstance(d, dj.DataJud) and d._chave == "chave-local" and dj.situacao(d)["modo"] == "real"
    monkeypatch.setenv("JURIDICO_DATAJUD", "gravado")
    assert isinstance(dj.escolher(tmp_path), dj.DataJudGravado)
    monkeypatch.setenv("JURIDICO_DATAJUD", "outro")
    with pytest.raises(ValueError):
        dj.escolher(tmp_path)
    assert dj.situacao(None)["ligado"] is False


def test_codigo_nao_tem_chave_do_datajud():
    """A chave pública do CNJ fica só no .env local: nenhum arquivo do pacote traz um valor de chave."""
    from juridico import config
    for arq in (config.RAIZ / "juridico").rglob("*.py"):
        texto = arq.read_text(encoding="utf-8")
        assert "APIKey " not in texto.replace('f"APIKey {self._chave}"', ""), arq


def test_gravado_nao_sai_do_computador_e_traz_andamento_novo():
    g = dj.DataJudGravado()
    _, r1 = dp.consolidar(g.buscar("tjpr", NUM), NUM)
    _, r2 = dp.consolidar(g.buscar("tjpr", NUM), NUM)
    assert r1["total_andamentos"] == 4 and len(dp.novos(r1, r2)) == 1
    assert g.buscar("tjpr", dp.com_digitos(9000001, 2026, 8, 16, 1)) == []


# ------------------------------------------------------------------ o caso de uso
def test_cadastrar_guarda_cifrado_consulta_pela_fila_e_audita_sem_o_numero(servicos):
    adv, cid = _pronto(servicos)
    p = servicos.processos.cadastrar(adv, cid, dp.formatar(NUM))
    assert p["situacao"] == "aguardando" and p["na_fila"] and p["tribunal"] == "TJSP" and p["numero"] == dp.formatar(NUM)
    linha = _linha(servicos, p["id"])
    assert NUM not in linha.alvo_cifrado and linha.tribunal == "tjsp"
    f = servicos.banco.t("fila")
    with servicos.banco.leitura() as c:
        carga = c.execute(select(f.c.carga_json)).scalar()
    assert json.loads(carga) == {"monitoramento_id": p["id"]}
    assert servicos.processos.datajud.chamadas == []                    # o pedido responde na hora
    assert servicos.fila.rodar_pendentes() == 1
    assert servicos.processos.datajud.chamadas == [("tjsp", NUM)]
    v = servicos.processos.listar(adv, cid)
    proc = v["processos"][0]
    assert proc["situacao"] == "encontrado" and not proc["na_fila"] and proc["resumo"]["andamentos"][0]["nome"] == "Conclusão"
    assert v["alertas"] == [] and v["datajud"]["ligado"]
    linha = _linha(servicos, p["id"])
    assert "Conclusão" not in linha.resultado_cifrado and "Indenização" not in linha.resultado_cifrado
    aud = _auditoria(servicos)
    assert "processo.cadastrado" in aud and "processo.consultado" in aud
    assert NUM not in aud and dp.formatar(NUM) not in aud and NUM[:7] not in aud
    a = servicos.banco.t("acessos")
    with servicos.banco.leitura() as c:
        assert c.execute(select(a.c.recurso).where(a.c.caso_id == cid)).scalars().all() == ["processos"]


def test_andamento_novo_vira_alerta_sem_numero_e_visto_registra_quem(servicos, relogio_parado):
    adv, cid = _pronto(servicos)
    mid = servicos.processos.cadastrar(adv, cid, NUM)["id"]
    servicos.fila.rodar_pendentes()
    assert servicos.processos.agendar_vencidos() == 0                   # a próxima é amanhã
    relogio_parado(days=1, minutes=1)
    mov = _fonte()["movimentos"] + [{"codigo": 85, "nome": "Juntada de Petição", "dataHora": "2025-04-01T10:00:00Z"}]
    servicos.processos.datajud.respostas[NUM] = [_fonte(movimentos=mov)]
    assert servicos.processos.agendar_vencidos() == 1
    assert servicos.processos.agendar_vencidos() == 0                   # não põe a mesma consulta duas vezes
    servicos.fila.rodar_pendentes()
    v = servicos.processos.listar(adv, cid)
    assert len(v["alertas"]) == 1 and v["processos"][0]["alertas_nao_vistos"] == 1
    msg = v["alertas"][0]["mensagem"]
    assert "1 andamento(s) novo(s)" in msg and "TJSP" in msg and "Juntada" not in msg and NUM[:7] not in msg
    assert servicos.processos.nao_vistos_por_caso([cid]) == {cid: 1}
    assert servicos.processos.marcar_visto(adv, cid, mid) == {"vistos": 1}
    assert servicos.processos.marcar_visto(adv, cid, mid) == {"vistos": 0}
    a = servicos.banco.t("alertas")
    with servicos.banco.leitura() as c:
        assert c.execute(select(a.c.visto_por)).scalar() == adv.id
    assert servicos.processos.listar(adv, cid)["alertas"] == [] and servicos.processos.nao_vistos_por_caso([cid]) == {}
    relogio_parado(days=1, minutes=1)                                   # mesma resposta no outro dia: nada novo
    servicos.processos.agendar_vencidos()
    servicos.fila.rodar_pendentes()
    assert servicos.processos.listar(adv, cid)["alertas"] == []


def test_parado_e_caso_encerrado_saem_da_consulta_diaria_mas_guardam_os_dados(servicos, relogio_parado):
    adv, cid = _pronto(servicos)
    mid = servicos.processos.cadastrar(adv, cid, NUM)["id"]
    servicos.fila.rodar_pendentes()
    p = servicos.processos.acompanhar(adv, cid, mid, False)
    assert not p["ativo"] and p["resumo"] is not None and p["proxima_em"] is None
    relogio_parado(days=3)
    assert servicos.processos.agendar_vencidos() == 0
    servicos.processos.acompanhar(adv, cid, mid, True)
    assert servicos.processos.agendar_vencidos() == 1
    servicos.fila.rodar_pendentes()
    admin = _usuario(servicos, "admin")
    servicos.casos.mudar_status(Ator.de_usuario(admin), cid, "encerrado", "teste", usuario=admin)
    relogio_parado(days=3)
    assert servicos.processos.agendar_vencidos() == 0
    assert servicos.processos.listar(adv, cid)["processos"][0]["resumo"] is not None
    with pytest.raises(ErroConta, match="encerrado"):
        servicos.processos.cadastrar(adv, cid, NUM_TRF)
    assert "processo.monitoramento" in _auditoria(servicos)


def test_falha_passageira_tenta_de_novo_e_recusa_para_na_hora(servicos, relogio_parado):
    adv, cid = _pronto(servicos)
    falso = servicos.processos.datajud
    falso.erros = [dj.DataJudIndisponivel("o DataJud respondeu 429")] * 3
    mid = servicos.processos.cadastrar(adv, cid, NUM)["id"]
    servicos.fila.rodar_pendentes()
    assert _linha(servicos, mid).situacao == "aguardando" and servicos.processos.listar(adv, cid)["processos"][0]["na_fila"]
    for minutos in fila_mod.ESPERAS:
        relogio_parado(seconds=minutos.total_seconds() + 1)
        servicos.fila.rodar_pendentes()
    linha = _linha(servicos, mid)
    assert len(falso.chamadas) == 3 and linha.situacao == "falhou" and "429" in linha.erro
    assert linha.consulta_pedida_em is None and "processo.consulta_falhou" in _auditoria(servicos)
    relogio_parado(minutes=11)                                          # depois da falha: pode pedir de novo
    servicos.processos.consultar_agora(adv, cid, mid)
    servicos.fila.rodar_pendentes()
    assert _linha(servicos, mid).situacao == "encontrado"
    relogio_parado(minutes=11)
    falso.erros = [dj.DataJudRecusou("o DataJud recusou a chave (401)")]
    servicos.processos.consultar_agora(adv, cid, mid)
    servicos.fila.rodar_pendentes()
    linha = _linha(servicos, mid)
    assert linha.situacao == "falhou" and "401" in linha.erro and len(falso.chamadas) == 5
    assert linha.resultado_cifrado is not None                          # a falha não apaga o último resultado


def test_sigiloso_apaga_o_conteudo_guardado(servicos, relogio_parado):
    adv, cid = _pronto(servicos)
    mid = servicos.processos.cadastrar(adv, cid, NUM)["id"]
    servicos.fila.rodar_pendentes()
    assert _linha(servicos, mid).resultado_cifrado is not None
    servicos.processos.datajud.respostas[NUM] = [_fonte(sigilo=5)]
    relogio_parado(minutes=11)
    servicos.processos.consultar_agora(adv, cid, mid)
    servicos.fila.rodar_pendentes()
    p = servicos.processos.listar(adv, cid)["processos"][0]
    assert p["situacao"] == "sigiloso" and p["resumo"] is None and _linha(servicos, mid).resultado_cifrado is None


def test_numero_repetido_ou_invalido_nao_vai_para_a_api(servicos):
    adv, cid = _pronto(servicos)
    servicos.processos.cadastrar(adv, cid, NUM)
    with pytest.raises(ErroConta, match="já está cadastrado"):
        servicos.processos.cadastrar(adv, cid, dp.formatar(NUM))
    with pytest.raises(ErroConta, match="verificadores"):
        servicos.processos.cadastrar(adv, cid, NUM[:-1] + str((int(NUM[-1]) + 1) % 10))
    with pytest.raises(ErroConta, match="site do tribunal"):
        servicos.processos.cadastrar(adv, cid, dp.com_digitos(1, 2025, 1, 0, 0))
    servicos.processos.cadastrar(adv, _caso(servicos), NUM)            # o mesmo número em OUTRO caso pode
    servicos.fila.rodar_pendentes()
    assert servicos.processos.datajud.chamadas == [("tjsp", NUM), ("tjsp", NUM)]


def test_consultar_agora_respeita_o_intervalo(servicos, relogio_parado):
    adv, cid = _pronto(servicos)
    mid = servicos.processos.cadastrar(adv, cid, NUM)["id"]
    with pytest.raises(ConsultaRecente, match="na fila"):
        servicos.processos.consultar_agora(adv, cid, mid)
    servicos.fila.rodar_pendentes()
    with pytest.raises(ConsultaRecente, match="10 minutos"):
        servicos.processos.consultar_agora(adv, cid, mid)
    relogio_parado(minutes=11)
    assert servicos.processos.consultar_agora(adv, cid, mid)["na_fila"]
    with pytest.raises(ProcessoNaoEncontrado):
        servicos.processos.consultar_agora(adv, _caso(servicos), mid)   # o processo é de outro caso


def test_sem_chave_guarda_o_numero_e_consulta_quando_ligar(servicos):
    adv, cid = _pronto(servicos)
    servicos.processos.datajud = None
    p = servicos.processos.cadastrar(adv, cid, NUM)
    assert p["situacao"] == "aguardando" and not p["na_fila"]
    v = servicos.processos.listar(adv, cid)
    assert not v["datajud"]["ligado"] and "DATAJUD_API_KEY" in v["datajud"]["explicacao"]
    assert servicos.processos.agendar_vencidos() == 0 and servicos.fila.rodar_pendentes() == 0
    with pytest.raises(ErroConta, match="desligada"):
        servicos.processos.consultar_agora(adv, cid, p["id"])
    servicos.processos.datajud = falso = DataJudFalso()
    assert servicos.processos.agendar_vencidos() == 1
    servicos.fila.rodar_pendentes()
    assert falso.chamadas == [("tjsp", NUM)] and _linha(servicos, p["id"]).situacao == "encontrado"


def test_remover_apaga_numero_resultado_e_alertas(servicos, relogio_parado):
    adv, cid = _pronto(servicos)
    mid = servicos.processos.cadastrar(adv, cid, NUM)["id"]
    servicos.fila.rodar_pendentes()
    m, a = servicos.banco.t("monitoramentos"), servicos.banco.t("alertas")
    with servicos.banco.transacao() as c:
        c.execute(a.insert().values(id="x" * 36, caso_id=cid, origem_id=mid, tipo="processo_andamento", mensagem="m",
                                    gravidade="media", criado_em=relogio.iso(relogio.agora())))
    relogio_parado(minutes=11)
    servicos.processos.consultar_agora(adv, cid, mid)                   # fica uma consulta na fila
    assert servicos.processos.remover(adv, cid, mid) == {"removido": True}
    with servicos.banco.leitura() as c:
        assert c.execute(select(m)).first() is None and c.execute(select(a)).first() is None
    servicos.fila.rodar_pendentes()                                     # a consulta da fila não acha nada: não chama
    assert len(servicos.processos.datajud.chamadas) == 1
    assert "processo.removido" in _auditoria(servicos)
    with pytest.raises(ProcessoNaoEncontrado):
        servicos.processos.remover(adv, cid, mid)


def test_permissoes_so_a_equipe_que_ve_o_caso(servicos):
    adv, cid = _pronto(servicos)
    mid = servicos.processos.cadastrar(adv, cid, NUM)["id"]
    assistente = _usuario(servicos, "assistente", ["consumidor"])
    assert servicos.processos.listar(assistente, cid)["processos"][0]["id"] == mid
    outra = _usuario(servicos, "advogado", ["civel"])
    for fazer in (lambda: servicos.processos.listar(outra, cid), lambda: servicos.processos.cadastrar(outra, cid, NUM_TRF),
                  lambda: servicos.processos.marcar_visto(outra, cid, mid), lambda: servicos.processos.remover(outra, cid, mid)):
        with pytest.raises(Exception, match="caso não encontrado"):
            fazer()
    assert "caso.acesso_negado" in _auditoria(servicos)


def test_rotas(app, servicos):
    servicos.processos.datajud = DataJudFalso()
    cid = _caso(servicos)
    _usuario(servicos, "advogado", ["consumidor"], email="adv-c@example.com")
    _usuario(servicos, "advogado", ["civel"], email="adv-civel@example.com")
    dono = TestClient(app, headers=APP)
    entrar(dono, "adv-c@example.com", SENHA)
    base = f"/api/casos/{cid}/processos"
    r = dono.post(base, json={"numero": dp.formatar(NUM)})
    assert r.status_code == 201 and r.json()["tribunal"] == "TJSP"
    mid = r.json()["id"]
    assert dono.post(base, json={"numero": NUM[:-1] + str((int(NUM[-1]) + 1) % 10)}).status_code == 422
    assert dono.post(base, json={"numero": "123"}).status_code == 422
    assert dono.post(f"{base}/{mid}/consultar").status_code == 429             # já está na fila
    servicos.fila.rodar_pendentes()
    servicos.processos.datajud.respostas[NUM] = [_fonte(movimentos=_fonte()["movimentos"] + [
        {"codigo": 85, "nome": "Petição", "dataHora": "2025-05-01T10:00:00Z"}])]
    m = servicos.banco.t("monitoramentos")
    with servicos.banco.transacao() as c:
        c.execute(update(m).values(ultima_em="2000-01-01T00:00:00Z"))
    assert dono.post(f"{base}/{mid}/consultar").status_code == 200
    servicos.fila.rodar_pendentes()
    lista = dono.get("/api/casos").json()["casos"]
    assert [c["alertas"] for c in lista if c["id"] == cid] == [1]              # o selo na lista de casos
    v = dono.get(base).json()
    assert v["processos"][0]["situacao"] == "encontrado" and len(v["alertas"]) == 1
    assert dono.post(f"{base}/{mid}/visto").json() == {"vistos": 1}
    assert dono.post(f"{base}/{mid}/acompanhar", json={"ativo": False}).json()["ativo"] is False
    outra = TestClient(app, headers=APP)
    entrar(outra, "adv-civel@example.com", SENHA)
    assert outra.get(base).status_code == 404 and outra.post(base, json={"numero": NUM}).status_code == 404
    assert outra.delete(f"{base}/{mid}").status_code == 404
    assert TestClient(app, headers=APP).get(base).status_code == 401
    assert dono.delete(f"{base}/{mid}").json() == {"removido": True}
    assert dono.get(base).json()["processos"] == []
