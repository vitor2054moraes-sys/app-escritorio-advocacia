"""Sessão 10 — módulo 3 mínimo: o rascunho da IA para o advogado (regras de docs/regras_do_agente.md).

A IA aqui é FALSA (sem rede, sem custo): o que se testa é o que o código garante em volta dela — quem pode pedir, o que
vai e o que não vai para a IA, o verificador de fontes, o status que o caso toma e a auditoria."""
import copy
import json
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import insert, select, update

from conftest import APP, cliente_no_banco, entrar
from juridico.casos_de_uso.analise import IaDesligada
from juridico.casos_de_uso.casos import Ator, CasoNaoEncontrado
from juridico.casos_de_uso.contas import ErroConta, Proibido
from juridico.config import RAIZ
from juridico.dominio import verificacao
from juridico.infra import cofre, ia, relogio, senhas

EXEMPLO = json.loads((RAIZ / "docs" / "exemplo_resposta.json").read_text(encoding="utf-8"))
FONTES = {f["id"]: f for f in json.loads((RAIZ / "docs" / "fontes.json").read_text(encoding="utf-8"))["fontes"]}
NOME_REAL, CPF_REAL = "Maria Fictícia Souza", "529.982.247-25"


class IaFalsa:
    nome = "falsa"

    def __init__(self, dados=None, erro=None):
        self.dados, self.erro, self.chamadas = dados if dados is not None else copy.deepcopy(EXEMPLO), erro, []

    def analisar(self, sistema, entrada, schema, area):
        self.chamadas.append({"sistema": sistema, "entrada": entrada, "area": area})
        if self.erro:
            raise self.erro
        return ia.RespostaIA(copy.deepcopy(self.dados), "modelo-falso", 1200, 800)


def _usuario(servicos, papel, areas=(), email=None):
    email = email or f"{papel}-{uuid.uuid4().hex[:6]}@example.com"
    uid = servicos.contas._inserir_usuario(f"Pessoa {papel}", email, papel,
                                           senhas.gerar_hash("frase longa de teste 123"), False, None,
                                           oab_numero="123" if papel == "advogado" else None,
                                           oab_uf="PR" if papel == "advogado" else None, areas=list(areas))
    return servicos.contas.usuario(uid)


def _analisar(servicos, usuario, cid):
    """Sessão 13: o pedido põe a chamada na FILA; aqui ela roda na hora (os testes não ligam a thread)."""
    servicos.analise.analisar(usuario, cid)
    servicos.fila.rodar_pendentes()
    return servicos.casos.ver(usuario, cid)


def _caso_pronto(servicos, area="consumidor", conferido=True, consentiu=True):
    """Caso com documentos completos, relato pseudonimizado e (por padrão) conferido e com o consentimento de IA."""
    admin = _usuario(servicos, "admin")
    cli = cliente_no_banco(servicos)
    cid = servicos.casos.criar(Ator.sistema(), cli, area, "nenhuma", [])
    agora = relogio.iso(relogio.agora())
    with servicos.banco.transacao() as c:
        c.execute(insert(servicos.banco.t("relatos")).values(
            id=str(uuid.uuid4()), caso_id=cid, criado_em=agora,
            texto_cifrado=cofre.proteger_texto(f"Sou {NOME_REAL}, CPF {CPF_REAL}. A geladeira veio com defeito."),
            texto_pseudonimizado=cofre.proteger_texto("Sou [PESSOA_1], CPF [CPF_1]. A geladeira veio com defeito.")))
    servicos.casos.mudar_status(Ator.de_usuario(admin), cid, "triagem", usuario=admin)
    servicos.casos.mudar_status(Ator.sistema(), cid, "aguardando_documentos")
    with servicos.banco.transacao() as c:
        c.execute(insert(servicos.banco.t("documentos_exigidos")).values(
            id=str(uuid.uuid4()), caso_id=cid, codigo="identidade", obrigatorio=1, origem="area", status="validado",
            atualizado_em=agora))
    servicos.casos.mudar_status(Ator.sistema(), cid, "documentos_completos")
    t = servicos.banco.t("casos")
    with servicos.banco.transacao() as c:
        if conferido:
            c.execute(update(t).where(t.c.id == cid).values(pseudonimizacao_conferida_em=agora,
                                                            pseudonimizacao_conferida_por=admin.id))
        if consentiu:
            c.execute(insert(servicos.banco.t("consentimentos")).values(
                id=str(uuid.uuid4()), cliente_id=cli, finalidade="analise_por_ia", versao_termo="teste", aceito_em=agora))
    return cid, admin


@pytest.fixture
def com_ia(servicos):
    falsa = IaFalsa()
    servicos.analise.modelo = falsa
    return falsa


# ------------------------------------------------------------------ o caminho normal
def test_rascunho_vai_para_pendente_e_a_ia_so_ve_o_pseudonimizado(servicos, com_ia):
    cid, _ = _caso_pronto(servicos)
    adv = _usuario(servicos, "advogado", ["consumidor"])
    visto = _analisar(servicos, adv, cid)
    assert visto["status"] == "pendente"                    # MCP "leis" desligado nos testes: nada conferido por ferramenta
    a = visto["analise"]
    assert a["versao"] == 1 and a["modelo"] == "modelo-falso" and a["schema_valido"] and a["tokens_saida"] == 800
    assert a["afirmacoes"] and all(x["verificacao"] == "pendente" and x["motivo_pendencia"] for x in a["afirmacoes"])
    pedido = com_ia.chamadas[0]
    assert "[PESSOA_1]" in pedido["entrada"] and NOME_REAL not in pedido["entrada"] and CPF_REAL not in pedido["entrada"]
    assert "Regras do agente" in pedido["sistema"] and "Área: consumidor" in pedido["sistema"]
    assert NOME_REAL not in pedido["sistema"]
    assert servicos.auditoria.verificar()["ok"]
    au = servicos.banco.t("auditoria")
    with servicos.banco.leitura() as c:
        gerada = c.execute(select(au.c.detalhe_json).where(au.c.acao == "analise.gerada")).scalar()
    d = json.loads(gerada)
    assert d["pendentes"] == d["afirmacoes"] and d["tokens_entrada"] == 1200 and "resumo" not in gerada  # só números


def test_recusa_valida_da_ia_vai_direto_para_a_revisao(servicos):
    recusa = json.loads((RAIZ / "casos_ficticios" / "respostas" / "protecao_patrimonial.json").read_text(encoding="utf-8"))
    servicos.analise.modelo = IaFalsa(recusa)
    cid, _ = _caso_pronto(servicos, area="protecao_patrimonial")
    adv = _usuario(servicos, "advogado", ["protecao_patrimonial"])
    visto = _analisar(servicos, adv, cid)
    assert visto["status"] == "em_revisao" and visto["analise"]["resposta"]["recusa"]          # regra 15


def test_formato_invalido_nao_conclui(servicos):
    quebrada = copy.deepcopy(EXEMPLO)
    del quebrada["limitacoes"]
    servicos.analise.modelo = IaFalsa(quebrada)
    cid, admin = _caso_pronto(servicos)
    visto = _analisar(servicos, admin, cid)
    assert visto["status"] == "pendente" and not visto["analise"]["schema_valido"]


# ------------------------------------------------------------------ o que impede de ir para a IA
def test_sem_relato_conferido_ou_sem_consentimento_nada_vai_para_a_ia(servicos, com_ia):
    cid, admin = _caso_pronto(servicos, conferido=False)
    with pytest.raises(ErroConta, match="Conferi o relato"):
        servicos.analise.analisar(admin, cid)
    cid, admin = _caso_pronto(servicos, consentiu=False)
    with pytest.raises(ErroConta, match="não autorizou"):
        servicos.analise.analisar(admin, cid)
    assert com_ia.chamadas == []


def test_so_advogado_da_area_ou_administrador(servicos, com_ia):
    cid, _ = _caso_pronto(servicos)
    with pytest.raises(CasoNaoEncontrado):
        servicos.analise.analisar(_usuario(servicos, "advogado", ["civel"]), cid)        # outra área: nem sabe que existe
    with pytest.raises(Proibido):
        servicos.analise.analisar(_usuario(servicos, "assistente", ["consumidor"]), cid)
    assert com_ia.chamadas == []


def test_desligada_explica_o_que_falta(servicos, app):
    servicos.analise.modelo = None
    cid, admin = _caso_pronto(servicos)
    with pytest.raises(IaDesligada, match="ANTHROPIC_API_KEY"):
        servicos.analise.analisar(admin, cid)
    assert servicos.analise.situacao() == ia.situacao(None) and not servicos.analise.situacao()["ligada"]


def test_falha_fica_registrada_e_da_para_tentar_de_novo(servicos):
    """Falha DEFINITIVA (recusa, corte, JSON quebrado): não repete sozinha (gastaria créditos); o advogado pede de novo."""
    servicos.analise.modelo = IaFalsa(erro=ia.IaFalhou("a resposta não é um JSON válido"))
    cid, admin = _caso_pronto(servicos)
    visto = _analisar(servicos, admin, cid)
    assert visto["status"] == "em_analise" and "JSON" in visto["analise"]["erro"]
    assert visto["analise"]["fila"]["status"] == "falhou" and visto["analise"]["fila"]["tentativas"] == 1
    servicos.analise.modelo = IaFalsa()
    visto = _analisar(servicos, admin, cid)
    assert visto["status"] == "pendente" and visto["analise"]["versao"] == 2


def test_rota_da_tela(app, servicos, com_ia):
    cid, _ = _caso_pronto(servicos)
    _usuario(servicos, "advogado", ["consumidor"], email="adv-rota@example.com")
    c = TestClient(app, headers=APP)
    entrar(c, "adv-rota@example.com", "frase longa de teste 123")
    assert c.get("/api/ia").json()["ligada"] is True
    r = c.post(f"/api/casos/{cid}/analise")
    assert r.status_code == 200 and r.json()["status"] == "em_analise"           # responde na hora: a IA roda na fila
    assert r.json()["analise"]["fila"]["status"] == "pendente" and com_ia.chamadas == []
    servicos.fila.rodar_pendentes()
    assert c.get(f"/api/casos/{cid}").json()["status"] == "pendente"
    assert c.post(f"/api/casos/{cid}/analise", headers={"X-Advocacia-App": ""}).status_code == 403   # anti-CSRF


# ------------------------------------------------------------------ o verificador de fontes (código, não IA)
def test_verificador_nao_aceita_a_palavra_da_ia():
    resposta = {"afirmacoes": [
        {"id": "A1", "texto": "x", "fonte_id": "cf", "artigo": "art. 5º", "verificacao": "verificada"},
        {"id": "A2", "texto": "y", "fonte_id": "lei_inventada", "artigo": "art. 1º", "verificacao": "verificada"},
        {"id": "A3", "texto": "z", "fonte_id": None, "artigo": None, "verificacao": "verificada"},
    ]}
    r = {a.codigo: a for a in verificacao.verificar(resposta, FONTES)}
    assert [r[k].verificacao for k in ("A1", "A2", "A3")] == ["pendente"] * 3
    assert r["A2"].motivo == "fonte fora do catálogo" and r["A3"].motivo == "sem fonte ou sem artigo"
    assert verificacao.verificar(resposta, FONTES, {"A1": "mcp_leis"})[0].verificacao == "verificada"
    assert verificacao.pendentes(list(r.values())) == 3


# ------------------------------------------------------------------ o adaptador do Claude (com um cliente falso)
class _Fluxo:
    def __init__(self, msg):
        self.msg = msg

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_final_message(self):
        return self.msg


class _ClienteFalso:
    def __init__(self, msg):
        self.pedidos = []
        self.messages = SimpleNamespace(stream=self._stream)
        self.msg = msg

    def _stream(self, **pedido):
        self.pedidos.append(pedido)
        return _Fluxo(self.msg)


def _msg(texto, stop="end_turn"):
    return SimpleNamespace(stop_reason=stop, model="claude-opus-5-5", content=[SimpleNamespace(type="text", text=texto)],
                           usage=SimpleNamespace(input_tokens=10, output_tokens=20))


def test_adaptador_do_claude_pede_saida_estruturada_com_cache():
    cliente = _ClienteFalso(_msg(json.dumps(EXEMPLO)))
    schema = json.loads((RAIZ / "docs" / "modelo_resposta.json").read_text(encoding="utf-8"))
    r = ia.IaClaude(cliente).analisar("REGRAS", "CASO", schema, "consumidor")
    assert r.dados == EXEMPLO and r.tokens_entrada == 10 and r.modelo == "claude-opus-5-5"
    p = cliente.pedidos[0]
    assert p["model"] == "claude-opus-5-5" and p["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert p["output_config"]["effort"] == "high" and p["output_config"]["format"]["type"] == "json_schema"
    enviado = p["output_config"]["format"]["schema"]
    assert "$schema" not in enviado and "title" not in enviado and enviado["additionalProperties"] is False
    assert "temperature" not in p and "thinking" not in p           # Opus 5.5: pensamento sempre ligado, esforço manda


@pytest.mark.parametrize("msg,erro", [(_msg("{}", "refusal"), "recusou"), (_msg("{", "max_tokens"), "cortada"),
                                      (_msg("não é json"), "JSON")])
def test_adaptador_do_claude_trata_recusa_corte_e_json_quebrado(msg, erro):
    with pytest.raises(ia.IaFalhou, match=erro):
        ia.IaClaude(_ClienteFalso(msg)).analisar("s", "e", {"type": "object"}, "civel")


def test_escolha_do_modelo(monkeypatch, tmp_path):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("JURIDICO_IA", "gravada")
    assert ia.escolher(tmp_path).nome == "gravada"
    monkeypatch.setenv("JURIDICO_IA", "desligada")
    assert ia.escolher(tmp_path) is None
    monkeypatch.delenv("JURIDICO_IA")
    assert ia.escolher(tmp_path) is None                                  # sem chave: desligada
    (tmp_path / ".env").write_text("ANTHROPIC_API_KEY=sk-teste\n", encoding="utf-8")
    assert ia._chave_do_env(tmp_path) == "sk-teste"
    with pytest.raises(ValueError):
        monkeypatch.setenv("JURIDICO_IA", "outra")
        ia.escolher(tmp_path)


def test_resposta_gravada_da_demonstracao():
    r = ia.IaGravada().analisar("s", "e", {}, "consumidor")
    assert r.modelo.startswith("resposta gravada") and r.dados["afirmacoes"]
    with pytest.raises(ia.IaIndisponivel):
        ia.IaGravada().analisar("s", "e", {}, "area_que_nao_existe")
