"""Sessão 27: intimações do DJEN (`dominio/intimacoes.py`, `infra/djen.py`, `casos_de_uso/intimacoes.py`), a agenda
(`casos_de_uso/agenda.py`) e o arquivo de calendário (`dominio/ics.py`). Sem rede: o adaptador é falso ou `_abrir` é trocada.
Números de processo e publicações são FICTÍCIOS."""
import io
import json
import urllib.error
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, update

from conftest import APP, cliente_no_banco, criar_admin, criar_usuario, entrar_com_senha_trocada
from juridico.casos_de_uso import intimacoes as uci
from juridico.casos_de_uso.casos import Ator
from juridico.casos_de_uso.contas import ErroConta
from juridico.dominio import ics, intimacoes as di, processos as dp
from juridico.infra import cofre, djen as dj, relogio
from test_analise import _usuario
from test_prazos import FERIADOS

NUM = dp.com_digitos(1234, 2026, 8, 16, 1)               # TJPR, fictício
NUM2 = dp.com_digitos(4321, 2026, 8, 16, 1)
TEXTO = "<p>Intime-se a parte autora, FULANO DE TAL, para, no prazo de 15 (quinze) dias, manifestar-se.</p>"
HOJE = date(2026, 11, 10)                                 # terça-feira


def _item(n=1, dia="2026-11-09", numero=NUM, texto=TEXTO, **extra):
    return {"id": n, "data_disponibilizacao": dia, "numero_processo": numero, "siglaTribunal": "TJPR", "tipoComunicacao": "Intimação",
            "nomeOrgao": "1ª Vara Cível", "nomeClasse": "Procedimento Comum Cível", "texto": texto,
            "link": "https://projudi.tjpr.jus.br/x?y=1", "ativo": True,
            "destinatarios": [{"nome": "FULANO DE TAL"}], **extra}


class DjenFalso:
    modo = "real"

    def __init__(self, itens=None, erros=None, ate="fim", completa=True):
        self.itens, self.erros, self.ate, self.completa, self.chamadas = itens or [], list(erros or []), ate, completa, []

    def buscar(self, oab, uf, de, ate):
        self.chamadas.append((oab, uf, de, ate))
        if self.erros:
            raise self.erros.pop(0)
        return dj.Leitura(list(self.itens), ate if self.ate == "fim" else self.ate, self.completa)


@pytest.fixture
def relogio_parado(monkeypatch):
    from datetime import datetime, timezone
    agora = {"t": datetime(HOJE.year, HOJE.month, HOJE.day, 15, 0, tzinfo=timezone.utc)}
    monkeypatch.setattr(relogio, "agora", lambda: agora["t"])

    def andar(**kw):
        agora["t"] += timedelta(**kw)
    return andar


@pytest.fixture(autouse=True)
def feriados(servicos, monkeypatch):
    monkeypatch.setattr(servicos.calculos.fontes, "_baixar_feriados",
                        lambda ano: [(d.isoformat(), n) for d, n in FERIADOS.items() if d.year == ano] or [(f"{ano}-01-01", "Ano novo")])


def _adv(s, areas=("consumidor",), numero="12.345", uf="PR"):
    u = _usuario(s, "advogado", list(areas))
    t = s.banco.t("usuarios")
    with s.banco.transacao() as c:
        c.execute(update(t).where(t.c.id == u.id).values(oab_numero=numero, oab_uf=uf))
    return u


def _caso(s, area="consumidor"):
    return s.casos.criar(Ator.sistema(), cliente_no_banco(s), area, "nenhuma", [])


def _ligado(s, falso):
    s.intimacoes.djen = falso
    u = _adv(s)
    s.intimacoes.acompanhar(u, True)
    s.fila.rodar_pendentes()
    return u


def _auditoria(s) -> str:
    a = s.banco.t("auditoria")
    with s.banco.leitura() as c:
        return "\n".join(f"{r.acao} {r.detalhe_json}" for r in c.execute(select(a.c.acao, a.c.detalhe_json)))


# ------------------------------------------------------------------ o domínio (puro)
@pytest.mark.parametrize("numero, uf, certo", [("123.456", "pr", ("123456", "PR")), (" 00123 ", "SP", ("123", "SP")),
                                               ("12345-A", "RJ", ("12345", "RJ"))])
def test_oab_normalizada(numero, uf, certo):
    assert di.normalizar_oab(numero, uf) == certo


@pytest.mark.parametrize("numero, uf", [("", "PR"), (None, "PR"), ("12a34", "PR"), ("123", "XX"), ("123", None), ("000000", "SP")])
def test_oab_invalida(numero, uf):
    with pytest.raises(di.OabInvalida):
        di.normalizar_oab(numero, uf)


def test_texto_vira_texto_puro_sem_script_e_com_limite():
    t, cortado = di.texto_puro("<style>x{}</style><p>Um&nbsp;&amp; dois</p><script>alert(1)</script><br>três <b>quatro</b>")
    assert t == "Um & dois\n\ntrês quatro" and not cortado
    assert di.texto_puro("a < b sem marca")[0].startswith("a")
    t, cortado = di.texto_puro("x" * (di.TEXTO_MAX + 5))
    assert len(t) == di.TEXTO_MAX and cortado
    assert di.texto_puro(None) == ("", False)


@pytest.mark.parametrize("link, vale", [
    ("https://projudi.tjpr.jus.br/x", True), ("https://pje.trt9.jus.br:443/a", True), ("http://tjpr.jus.br/x", False),
    ("https://tjpr.jus.br.exemplo.com/x", False), ("https://exemplo.com/?a=.jus.br", False), ("javascript:alert(1)", False),
    ("https://a" + chr(64) + "tjpr.jus.br/", False), ("https://tjpr.jus.br:8443/", False), ("https://exemplo.com\\.jus.br/", False),
    ("https://xjus.br/", False), ("https://tjpr.jus.br:x/", False), (None, False)])
def test_so_link_oficial(link, vale):
    assert (di.link_oficial(link) is not None) is vale


def test_normalizar_guarda_so_o_necessario_e_recusa_o_fora_do_formato():
    x = di.normalizar(_item(advogados=[{"nome": "BELTRANA"}]))
    assert x["djen_id"] == "1" and x["disponibilizada_em"] == "2026-11-09" and x["tribunal"] == "TJPR" and not x["cancelada"]
    assert set(x["conteudo"]) == {"numero", "numero_formatado", "tipo", "documento", "orgao", "classe", "texto", "cortado", "link"}
    assert "BELTRANA" not in json.dumps(x, ensure_ascii=False)
    for ruim in (None, [], {}, _item(n=None), _item(dia="09/11/2026"), _item(dia="2026-13-40"), _item(numero="123")):
        assert di.normalizar(ruim) is None
    assert di.normalizar(_item(ativo=False))["cancelada"] and di.normalizar(_item(data_cancelamento="2026-11-10"))["cancelada"]


@pytest.mark.parametrize("texto, dias", [
    ("no prazo de 15 (quinze) dias, manifestar-se", [15]), ("no prazo de quinze dias", [15]), ("prazo legal de cinco (5) dias úteis", [5]),
    ("prazo de 15 dias para réplica e prazo de 5 dias para provas", [15, 5]), ("prazo de 15 dias. Prazo de 15 dias.", [15]),
    ("no prazo de 48 (quarenta e oito) horas", [None]), ("prazo de 2 meses", [None]), ("audiência em 15 dias", []),
    ("o prazo é comum. Compareça em 10 dias", []), ("prazo de 900 dias", []), ("", [])])
def test_prazo_sugerido_pelo_texto(texto, dias):
    s = di.sugestoes_de_prazo(texto)
    assert [x["dias"] for x in s] == dias
    assert all(x["trecho"] and x["texto"] for x in s)


def test_trecho_da_sugestao_nao_corta_palavra():
    s = di.sugestoes_de_prazo("Inconstitucionalissimamente " * 5 + "no prazo de 10 dias " + "extraordinariamente " * 5)[0]["trecho"]
    assert s.startswith("…Inconstitucionalissimamente ") and s.endswith(" extraordinariamente…")


def test_rito_sugerido():
    assert di.rito_sugerido(dp.com_digitos(1, 2026, 5, 9, 1), "Ação Trabalhista", None) == "clt"
    assert di.rito_sugerido(NUM, "Ação Penal - Procedimento Ordinário", None) == "cpp"
    assert di.rito_sugerido(NUM, "Procedimento do Juizado Especial Cível", None) == "juizado"
    assert di.rito_sugerido(NUM, "Procedimento Comum Cível", "Vara Cível e Criminal") == "cpc"
    assert di.rito_sugerido(NUM, None, None) == "cpc"


# ------------------------------------------------------------------ o adaptador
class _Resposta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _djen(monkeypatch, responder):
    pedidos, pausas, relogio_s = [], [], {"t": 0.0}

    def abrir(pedido, prazo):
        pedidos.append(pedido)
        r = responder(pedido)
        if isinstance(r, Exception):
            raise r
        return _Resposta(json.dumps(r).encode() if not isinstance(r, bytes) else r)
    monkeypatch.setattr(dj, "_abrir", abrir)

    def dormir(s):
        pausas.append(s)
        relogio_s["t"] += s
    return dj.Djen(dormir=dormir, agora_s=lambda: relogio_s["t"]), pedidos, pausas


def _q(pedido) -> dict:
    from urllib.parse import parse_qsl, urlsplit
    return dict(parse_qsl(urlsplit(pedido.full_url).query))


def test_pedido_leva_so_a_oab_e_o_periodo_e_pagina_ate_o_fim(monkeypatch):
    itens = [_item(n) for n in range(1, 151)]

    def responder(p):
        n = int(_q(p)["pagina"])
        return {"count": 150, "items": itens[(n - 1) * 100:n * 100]}
    d, pedidos, pausas = _djen(monkeypatch, responder)
    r = d.buscar("12345", "PR", date(2026, 10, 1), date(2026, 11, 1))
    assert len(r.itens) == 150 and r.completa and r.ate == date(2026, 11, 1)
    assert _q(pedidos[0]) == {"numeroOab": "12345", "ufOab": "PR", "dataDisponibilizacaoInicio": "2026-10-01",
                              "dataDisponibilizacaoFim": "2026-11-01", "pagina": "1", "itensPorPagina": "100"}
    assert pedidos[0].full_url.startswith("https://comunicaapi.pje.jus.br/api/v1/comunicacao?")
    assert pedidos[0].get_header("User-agent") == "consulta-intimacoes/1.0"
    assert pausas == [dj.INTERVALO_S]                         # entre as duas páginas


def test_periodo_grande_demais_e_dividido_sem_perder_nem_repetir_dia(monkeypatch):
    por_dia = 300                                             # 10 dias × 300 = 3.000, acima do teto de 1.000

    def responder(p):
        q = _q(p)
        de, ate, n = date.fromisoformat(q["dataDisponibilizacaoInicio"]), date.fromisoformat(q["dataDisponibilizacaoFim"]), int(q["pagina"])
        todos = [_item(d.toordinal() * 1000 + k, d.isoformat()) for d in (de + timedelta(days=i) for i in range((ate - de).days + 1))
                 for k in range(por_dia)]
        return {"count": len(todos), "items": todos[(n - 1) * 100:n * 100]}
    d, _, _ = _djen(monkeypatch, responder)
    r = d.buscar("1", "PR", date(2026, 10, 1), date(2026, 10, 10))
    ids = [i["id"] for i in r.itens]
    assert len(ids) == len(set(ids)) == 10 * por_dia and r.completa and r.ate == date(2026, 10, 10)


def test_um_dia_acima_do_teto_avisa_que_ficou_incompleto(monkeypatch):
    d, pedidos, _ = _djen(monkeypatch, lambda p: {"count": 5000, "items": [_item(k) for k in range(100)]})
    r = d.buscar("1", "PR", date(2026, 10, 1), date(2026, 10, 1))
    assert not r.completa and r.ate == date(2026, 10, 1) and len(pedidos) == dj.PAGINAS_MAX


def test_pagina_vazia_antes_do_fim_nao_conta_como_lida(monkeypatch):
    d, _, _ = _djen(monkeypatch, lambda p: {"count": 500, "items": []})
    r = d.buscar("1", "PR", date(2026, 10, 1), date(2026, 10, 9))
    assert not r.completa and r.ate is None


@pytest.mark.parametrize("resposta, erro", [
    (urllib.error.HTTPError("u", 429, "x", {}, None), dj.DjenIndisponivel), (urllib.error.HTTPError("u", 503, "x", {}, None), dj.DjenIndisponivel),
    (urllib.error.HTTPError("u", 400, "x", {}, None), dj.DjenRecusou), (urllib.error.HTTPError("u", 302, "x", {}, None), dj.DjenRecusou),
    (TimeoutError(), dj.DjenIndisponivel), (b"<html>", dj.DjenIndisponivel), ({"items": []}, dj.DjenIndisponivel),
    ({"count": 1, "items": None}, dj.DjenIndisponivel), ({"count": True, "items": []}, dj.DjenIndisponivel), ([], dj.DjenIndisponivel)])
def test_resposta_ruim_nunca_vira_nada_novo(monkeypatch, resposta, erro):
    d, _, _ = _djen(monkeypatch, lambda p: resposta)
    with pytest.raises(erro):
        d.buscar("1", "PR", date(2026, 10, 1), date(2026, 10, 2))


def test_escolher_e_situacao(monkeypatch):
    monkeypatch.setenv("JURIDICO_DJEN", "")
    assert isinstance(dj.escolher(), dj.Djen) and dj.situacao(dj.Djen())["modo"] == "real"
    monkeypatch.setenv("JURIDICO_DJEN", "gravado")
    assert dj.situacao(dj.escolher())["modo"] == "gravado"
    monkeypatch.setenv("JURIDICO_DJEN", "desligado")
    assert dj.escolher() is None and not dj.situacao(None)["ligado"]
    monkeypatch.setenv("JURIDICO_DJEN", "sim")
    with pytest.raises(ValueError):
        dj.escolher()


# ------------------------------------------------------------------ o caso de uso
def test_nada_sai_do_computador_antes_de_o_advogado_ligar(servicos, relogio_parado):
    falso = DjenFalso([_item()])
    servicos.intimacoes.djen = falso
    u = _adv(servicos)
    relogio_parado(days=2)
    assert servicos.intimacoes.agendar_vencidas() == 0 and servicos.fila.rodar_pendentes() == 0 and falso.chamadas == []
    assert servicos.intimacoes.painel(u)["minha_oab"] == {"ligada": False}


def test_ligar_le_30_dias_e_guarda_cifrado(servicos, relogio_parado):
    falso = DjenFalso([_item(), _item(2, "2026-10-20", NUM2)])
    u = _ligado(servicos, falso)
    assert falso.chamadas == [("12345", "PR", HOJE - timedelta(days=30), HOJE)]
    p = servicos.intimacoes.painel(u)
    assert [x["disponibilizada_em"] for x in p["intimacoes"]] == ["2026-11-09", "2026-10-20"]
    assert p["minha_oab"]["ligada"] and p["minha_oab"]["oab"] == "PR 12345" and p["minha_oab"]["lida_ate"] == HOJE.isoformat()
    assert servicos.intimacoes.novas(u) == 2
    t = servicos.banco.t("intimacoes")
    with servicos.banco.leitura() as c:
        r = c.execute(select(t).where(t.c.djen_id == "1")).first()
    assert "FULANO" not in str(tuple(r)) and NUM not in str(tuple(r)) and dp.formatar(NUM) not in str(tuple(r))
    assert json.loads(cofre.abrir_texto(r.conteudo_cifrado))["numero"] == NUM
    aud = _auditoria(servicos)
    assert "intimacoes.lidas" in aud and NUM not in aud and "FULANO" not in aud
    servicos.contas.aguardar_mensagens()
    caixa = "\n".join(a.read_text(encoding="utf-8") for a in (servicos.local.raiz / "caixa-de-saida").glob("*.txt"))
    assert "2 publicações novas" in caixa and "FULANO" not in caixa and dp.formatar(NUM) not in caixa


def test_ler_de_novo_nao_repete_e_volta_tres_dias(servicos, relogio_parado):
    falso = DjenFalso([_item()])
    u = _ligado(servicos, falso)
    relogio_parado(hours=6, minutes=1)
    assert servicos.intimacoes.agendar_vencidas() == 1 and servicos.intimacoes.agendar_vencidas() == 0
    falso.itens = [_item(), _item(2)]
    servicos.fila.rodar_pendentes()
    assert falso.chamadas[-1][2] == HOJE - timedelta(days=3)
    assert len(servicos.intimacoes.painel(u)["intimacoes"]) == 2


def test_leitura_com_buraco_nao_anda_o_cursor_e_aparece_na_tela(servicos, relogio_parado):
    falso = DjenFalso([_item()], ate=None, completa=False)
    u = _ligado(servicos, falso)
    e = servicos.intimacoes.painel(u)["minha_oab"]
    assert e["incompleta"] and e["lida_ate"] is None
    relogio_parado(hours=7)
    servicos.intimacoes.agendar_vencidas()
    servicos.fila.rodar_pendentes()
    assert falso.chamadas[-1][2] == HOJE - timedelta(days=30)         # recomeça do começo, sem pular o que faltou


def test_publicacao_fora_do_formato_nao_some_em_silencio(servicos, relogio_parado):
    u = _ligado(servicos, DjenFalso([_item(), {"id": 7, "texto": "?"}, "lixo"]))
    e = servicos.intimacoes.painel(u)["minha_oab"]
    assert e["incompleta"] and e["erro"].startswith("2 publicação(ões)") and len(servicos.intimacoes.painel(u)["intimacoes"]) == 1


def test_diario_fora_do_ar_tenta_de_novo_e_depois_aparece_na_tela(servicos, relogio_parado):
    falso = DjenFalso([_item()], erros=[dj.DjenIndisponivel("fora")] * 3)
    servicos.intimacoes.djen = falso
    u = _adv(servicos)
    servicos.intimacoes.acompanhar(u, True)
    for espera in (0, 3, 11):
        relogio_parado(minutes=espera)
        servicos.fila.rodar_pendentes()
    e = servicos.intimacoes.painel(u)["minha_oab"]
    assert len(falso.chamadas) == 3 and e["erro"] == "fora" and not e["na_fila"] and e["ultima_em"] is None
    relogio_parado(hours=31)
    assert servicos.intimacoes.painel(u)["minha_oab"]["atrasada"]
    servicos.intimacoes.agendar_vencidas()                                  # e a rotina segue tentando
    servicos.fila.rodar_pendentes()
    assert servicos.intimacoes.painel(u)["minha_oab"]["erro"] is None and servicos.intimacoes.novas(u) == 1


def test_desligar_para_a_leitura_e_mantem_o_que_chegou(servicos, relogio_parado):
    falso = DjenFalso([_item()])
    u = _ligado(servicos, falso)
    servicos.intimacoes.acompanhar(u, False)
    relogio_parado(days=1)
    assert servicos.intimacoes.agendar_vencidas() == 0 and len(servicos.intimacoes.painel(u)["intimacoes"]) == 1
    with pytest.raises(ErroConta, match="ligue primeiro"):
        servicos.intimacoes.consultar_agora(u)


def test_consultar_agora_respeita_o_limite(servicos, relogio_parado):
    u = _ligado(servicos, DjenFalso())
    with pytest.raises(uci.ConsultaRecente, match="poucos minutos"):
        servicos.intimacoes.consultar_agora(u)
    relogio_parado(minutes=11)
    assert servicos.intimacoes.consultar_agora(u)["na_fila"]
    with pytest.raises(uci.ConsultaRecente, match="fila"):
        servicos.intimacoes.consultar_agora(u)


def test_quem_ve_cada_publicacao(servicos, relogio_parado):
    u = _ligado(servicos, DjenFalso([_item()]))
    colega, assistente = _adv(servicos), _usuario(servicos, "assistente", ["consumidor"])
    outra_area, admin = _adv(servicos, ["penal"]), _usuario(servicos, "admin", [])
    iid = servicos.intimacoes.painel(u)["intimacoes"][0]["id"]
    for pessoa in (colega, assistente, outra_area):                        # sem caso: só quem recebeu e o administrador
        assert servicos.intimacoes.painel(pessoa)["intimacoes"] == [] and servicos.intimacoes.novas(pessoa) == 0
        with pytest.raises(uci.IntimacaoNaoEncontrada):
            servicos.intimacoes.ver(pessoa, iid)
    assert servicos.intimacoes.novas(admin) == 1
    caso = _caso(servicos)
    servicos.intimacoes.ligar_caso(u, iid, caso)
    for pessoa in (colega, assistente):
        assert servicos.intimacoes.ver(pessoa, iid)["caso"]["id"] == caso
    with pytest.raises(uci.IntimacaoNaoEncontrada):
        servicos.intimacoes.ver(outra_area, iid)
    # e ninguém liga uma publicação a um caso que não vê
    with pytest.raises(uci.IntimacaoNaoEncontrada, match="caso"):
        servicos.intimacoes.ligar_caso(u, iid, _caso(servicos, "penal"))


def test_processo_ja_cadastrado_liga_sozinho_e_numero_em_dois_casos_nao(servicos, relogio_parado):
    dono, a, b = _adv(servicos), _caso(servicos), _caso(servicos)
    servicos.processos.cadastrar(dono, a, NUM)
    servicos.processos.cadastrar(dono, a, NUM2)
    servicos.processos.cadastrar(dono, b, NUM2)
    u = _ligado(servicos, DjenFalso([_item(1), _item(2, numero=NUM2)]))
    por_id = {x["numero"]: x for x in servicos.intimacoes.painel(u)["intimacoes"]}
    assert por_id[dp.formatar(NUM)]["caso"]["id"] == a and por_id[dp.formatar(NUM2)]["caso"] is None


def test_dois_advogados_na_mesma_publicacao_sao_uma_so(servicos, relogio_parado):
    falso = DjenFalso([_item()])
    u1, u2 = _ligado(servicos, falso), _ligado(servicos, falso)
    i1, i2 = servicos.intimacoes.painel(u1)["intimacoes"], servicos.intimacoes.painel(u2)["intimacoes"]
    assert len(i1) == len(i2) == 1 and i1[0]["id"] == i2[0]["id"]
    servicos.intimacoes.sem_prazo(u1, i1[0]["id"])
    assert servicos.intimacoes.novas(u2) == 0
    with pytest.raises(ErroConta, match="já foi tratada"):
        servicos.intimacoes.sem_prazo(u2, i1[0]["id"])


def test_da_publicacao_ao_prazo_na_agenda(servicos, relogio_parado):
    u = _ligado(servicos, DjenFalso([_item()]))
    iid = servicos.intimacoes.painel(u)["intimacoes"][0]["id"]
    v = servicos.intimacoes.ver(u, iid)
    assert v["sugestoes"][0]["dias"] == 15 and v["rito_sugerido"] == "cpc" and v["link"].endswith("y=1") and "<p>" not in v["texto"]
    with pytest.raises(ErroConta, match="ligue a publicação"):
        servicos.intimacoes.virar_prazo(u, iid, rito="cpc", dias=15)
    caso = _caso(servicos)
    assert [x["id"] for x in v["casos"]] == [] and [x["id"] for x in servicos.intimacoes.ver(u, iid)["casos"]] == [caso]
    servicos.intimacoes.ligar_caso(u, iid, caso)
    p = servicos.intimacoes.virar_prazo(u, iid, rito="cpc", dias=15)
    # disponibilizada na segunda 09/11 → publicada na terça 10/11 → conta de 11/11; 20/11 é feriado nacional
    assert p["publicacao"] == "2026-11-10" and p["inicio"] == "2026-11-11" and p["vencimento"] == "2026-12-02"
    a = servicos.agenda.ver(u)
    assert [(x["id"], x["caso"]["id"], x["descricao"]) for x in a["prazos"]] == [(p["id"], caso, "Publicação do TJPR de 09/11/2026")]
    assert servicos.intimacoes.painel(u)["intimacoes"] == [] and servicos.intimacoes.painel(u, "tratadas")["intimacoes"][0]["prazo_id"] == p["id"]
    for acao in (lambda: servicos.intimacoes.virar_prazo(u, iid, rito="cpc", dias=15), lambda: servicos.intimacoes.reabrir(u, iid),
                 lambda: servicos.intimacoes.ligar_caso(u, iid, caso), lambda: servicos.intimacoes.sem_prazo(u, iid)):
        with pytest.raises(ErroConta):
            acao()
    assert len(servicos.agenda.ver(u)["prazos"]) == 1
    assert servicos.auditoria.verificar()["ok"]


def test_dois_cliques_juntos_nao_deixam_prazo_repetido(servicos, relogio_parado, monkeypatch):
    u = _ligado(servicos, DjenFalso([_item()]))
    iid = servicos.intimacoes.painel(u)["intimacoes"][0]["id"]
    servicos.intimacoes.ligar_caso(u, iid, _caso(servicos))
    calcular = servicos.calculos.prazo

    def lento(*a, **k):                                                    # alguém trata a publicação durante a conta
        r = calcular(*a, **k)
        servicos.intimacoes.sem_prazo(u, iid)
        return r
    monkeypatch.setattr(servicos.calculos, "prazo", lento)
    with pytest.raises(ErroConta, match="já foi tratada"):
        servicos.intimacoes.virar_prazo(u, iid, rito="cpc", dias=15)
    assert servicos.agenda.ver(u)["prazos"] == []


def test_cancelada_depois_continua_na_lista_marcada(servicos, relogio_parado):
    falso = DjenFalso([_item()])
    u = _ligado(servicos, falso)
    falso.itens = [_item(ativo=False)]
    relogio_parado(hours=7)
    servicos.intimacoes.agendar_vencidas()
    servicos.fila.rodar_pendentes()
    assert servicos.intimacoes.painel(u)["intimacoes"][0]["cancelada"]


def test_sem_prazo_tem_volta(servicos, relogio_parado):
    u = _ligado(servicos, DjenFalso([_item()]))
    iid = servicos.intimacoes.painel(u)["intimacoes"][0]["id"]
    servicos.intimacoes.sem_prazo(u, iid)
    assert servicos.intimacoes.novas(u) == 0
    servicos.intimacoes.reabrir(u, iid)
    assert servicos.intimacoes.novas(u) == 1


def test_publicacao_de_verdade_nao_entra_em_caso_de_exemplo(servicos, relogio_parado):
    u = _ligado(servicos, DjenFalso([_item()]))
    caso = _caso(servicos)
    with servicos.banco.transacao() as c:
        c.execute(insert(servicos.banco.t("dados_exemplo")).values(tabela="casos", id=caso, criado_em="2026-11-01T00:00:00Z"))
    with pytest.raises(ErroConta, match="caso de exemplo"):
        servicos.intimacoes.ligar_caso(u, servicos.intimacoes.painel(u)["intimacoes"][0]["id"], caso)


# ------------------------------------------------------------------ a agenda
def _prazo(s, u, caso, dia, dias=5, **k):
    return s.calculos.prazo(u, caso, rito="cpc", evento="ato", data_evento=dia, dias=dias, **k)


def test_agenda_junta_os_casos_em_ordem_e_o_vencido_nao_some(servicos, relogio_parado):
    u, a, b = _adv(servicos), _caso(servicos), _caso(servicos)
    longe = _prazo(servicos, u, a, HOJE, 20)
    perto = _prazo(servicos, u, b, HOJE, 2, descricao="réplica do FULANO")
    velho = _prazo(servicos, u, a, HOJE - timedelta(days=30), 5)
    _prazo(servicos, _adv(servicos, ["penal"]), _caso(servicos, "penal"), HOJE, 3)
    v = servicos.agenda.ver(u)
    assert [x["id"] for x in v["prazos"]] == [velho["id"], perto["id"], longe["id"]]
    assert v["contagem"] == {"vencido": 1, "urgente": 1, "no_prazo": 1}
    assert len(servicos.agenda.ver(_usuario(servicos, "admin", []))["prazos"]) == 4
    servicos.agenda.cumprir(u, velho["id"], True)
    assert [x["id"] for x in servicos.agenda.ver(u)["prazos"]] == [perto["id"], longe["id"]]
    no_caso = {x["id"]: x["cumprido_em"] for x in servicos.calculos.listar(u, a)["prazos"]}
    assert no_caso[velho["id"]] and no_caso[longe["id"]] is None                 # no caso ele continua, marcado
    servicos.agenda.cumprir(u, velho["id"], False)
    assert len(servicos.agenda.ver(u)["prazos"]) == 3


def test_quem_marcou_primeiro_fica_registrado_e_outra_area_nao_marca(servicos, relogio_parado):
    u, colega = _adv(servicos), _adv(servicos)
    p = _prazo(servicos, u, _caso(servicos), HOJE)
    with pytest.raises(ErroConta, match="não encontrado"):
        servicos.agenda.cumprir(_adv(servicos, ["penal"]), p["id"], True)
    servicos.agenda.cumprir(u, p["id"], True)
    servicos.agenda.cumprir(colega, p["id"], True)
    t = servicos.banco.t("prazos")
    with servicos.banco.leitura() as c:
        assert c.execute(select(t.c.cumprido_por).where(t.c.id == p["id"])).scalar() == u.id
    assert _auditoria(servicos).count("prazo.cumprido") == 1


def test_caso_encerrado_sai_da_agenda_e_certidao_perto_de_vencer_entra(servicos, relogio_parado):
    u, a, b = _adv(servicos), _caso(servicos), _caso(servicos)
    _prazo(servicos, u, a, HOJE)
    for caso, dias in ((b, 10), (b, 60)):
        servicos.certidoes.registrar(u, caso, "cert_protesto", "negativa", str(HOJE), str(HOJE + timedelta(days=dias)))
    v = servicos.agenda.ver(u)
    assert len(v["prazos"]) == 1 and [x["dias"] for x in v["certidoes"]] == [10]
    t = servicos.banco.t("casos")
    with servicos.banco.transacao() as c:
        c.execute(update(t).where(t.c.id == a).values(status="encerrado"))
    assert servicos.agenda.ver(u)["prazos"] == []


def test_arquivo_de_calendario_sem_dado_do_caso(servicos, relogio_parado):
    u, caso = _adv(servicos), _caso(servicos)
    p = _prazo(servicos, u, caso, HOJE, descricao="réplica do FULANO DE TAL")
    texto = servicos.agenda.arquivo(u, {"consumidor": "Consumidor; e, outros"})
    assert "FULANO" not in texto and "réplica" not in texto and p["id"] in texto
    assert "DTSTART;VALUE=DATE:20261117" in texto and "Consumidor\\; e\\, outros" in texto.replace("\r\n ", "")
    assert texto.startswith("BEGIN:VCALENDAR\r\n") and texto.endswith("END:VCALENDAR\r\n")
    assert all(len(x.encode()) <= 75 for x in texto.split("\r\n"))
    t = servicos.banco.t("acessos")
    with servicos.banco.leitura() as c:
        assert c.execute(select(t.c.acao).where(t.c.recurso == "agenda")).scalar() == "exportar"


def test_ics_nao_deixa_o_texto_criar_linha_nova():
    from datetime import datetime, timezone
    s = ics.gerar([ics.Compromisso("i", date(2026, 12, 31), "a\r\nBEGIN:VEVENT", "ç" * 100)], datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert s.count("\r\nBEGIN:VEVENT") == 1 and "DTEND;VALUE=DATE:20270101" in s and "TRIGGER:-PT15H" in s
    assert "ç" * 100 in s.replace("\r\n ", "")


# ------------------------------------------------------------------ as rotas
def test_rotas_so_da_equipe_e_o_caminho_inteiro(app, cliente, servicos):
    servicos.intimacoes.djen = DjenFalso([_item(dia=(relogio.agora() - timedelta(hours=3)).date().isoformat())])
    criar_admin(cliente, servicos)
    _, email, senha = criar_usuario(cliente, "advogado", ("consumidor",))
    adv = entrar_com_senha_trocada(app, email, senha)
    anonimo = TestClient(app, headers=APP)
    for metodo, rota in (("get", "/api/intimacoes"), ("get", "/api/agenda"), ("get", "/api/agenda.ics"), ("post", "/api/intimacoes/acompanhar")):
        assert getattr(anonimo, metodo)(rota).status_code == 401, rota
    _, email_a, senha_a = criar_usuario(cliente, "assistente", ("consumidor",))
    assistente = entrar_com_senha_trocada(app, email_a, senha_a)
    assert assistente.post("/api/intimacoes/acompanhar", json={"ligar": True}).status_code == 403
    r = adv.post("/api/intimacoes/acompanhar", json={"ligar": True, "numero": "999"})
    assert r.status_code == 200 and r.json()["oab"] == "PR 123456"            # vale a OAB da conta, nunca a do pedido
    servicos.fila.rodar_pendentes()
    assert adv.get("/api/intimacoes/novas").json() == {"novas": 1}
    iid = adv.get("/api/intimacoes").json()["intimacoes"][0]["id"]
    assert assistente.post(f"/api/intimacoes/{iid}/sem-prazo").status_code == 403
    caso = _caso(servicos)
    assert adv.post(f"/api/intimacoes/{iid}/caso", json={"caso_id": caso}).status_code == 200
    r = adv.post(f"/api/intimacoes/{iid}/prazo", json={"rito": "cpc", "dias": 15})
    assert r.status_code == 201, r.text
    assert adv.post(f"/api/prazos/{r.json()['id']}/cumprido", json={"cumprido": True}).json()["cumprido"]
    assert adv.get("/api/agenda").json()["prazos"] == []
    r = adv.get("/api/agenda.ics")
    assert r.headers["content-type"].startswith("text/calendar") and "attachment" in r.headers["content-disposition"]
    assert adv.get("/api/intimacoes?filtro=outra").status_code == 422
