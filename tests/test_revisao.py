"""Sessão 11 — módulo 4: a revisão do advogado (conferir fontes, editar, aprovar, pedir correção, recusar, enviar).

Decisões do usuário:
- só o advogado da área confere uma fonte;
- o advogado edita guardando o original;
- o cliente recebe uma MENSAGEM do advogado, nunca a análise."""
import hashlib
import json

import pytest
from sqlalchemy import insert, select, update

from juridico.casos_de_uso.casos import Ator, CasoNaoEncontrado
from juridico.casos_de_uso.contas import ErroConta, Proibido, Usuario
from juridico.dominio.fluxo import ErroFluxo
from juridico.infra import cofre
from test_analise import CPF_REAL, EXEMPLO, NOME_REAL, IaFalsa, _caso_pronto, _usuario

EMPRESA = "Mercado Fictício Ltda"


def _em_revisao(servicos):
    """Caso analisado pela IA (falsa), com os pseudônimos do caso e o cliente com nome e e-mail, já em revisão."""
    servicos.analise.modelo = IaFalsa()
    cid, admin = _caso_pronto(servicos)
    t = servicos.banco.t("casos")
    with servicos.banco.leitura() as c:
        cli = c.execute(select(t.c.cliente_id).where(t.c.id == cid)).scalar()
    with servicos.banco.transacao() as c:
        for marcador, tipo, valor in (("[PESSOA_1]", "pessoa", NOME_REAL), ("[EMPRESA_1]", "empresa", EMPRESA),
                                      ("[PROTOCOLO_1]", "outro", "998877")):
            c.execute(insert(servicos.banco.t("pseudonimos")).values(caso_id=cid, marcador=marcador, tipo=tipo,
                                                                     valor_cifrado=cofre.proteger_texto(valor)))
        c.execute(update(servicos.banco.t("clientes")).where(servicos.banco.t("clientes").c.id == cli).values(
            nome_cifrado=cofre.proteger_texto(NOME_REAL), email_cifrado=cofre.proteger_texto("cliente@example.com")))
    adv = _usuario(servicos, "advogado", ["consumidor"])
    servicos.analise.analisar(adv, cid)
    servicos.fila.rodar_pendentes()                    # sessão 13: a chamada da IA roda na fila
    assert servicos.casos.ver(adv, cid)["status"] == "pendente"
    servicos.casos.mudar_status(Ator.de_usuario(adv), cid, "em_revisao", "o advogado confere as fontes", usuario=adv)
    return cid, adv, cli


def _conferir_todas(servicos, adv, cid):
    for a in servicos.casos.ver(adv, cid)["analise"]["afirmacoes"]:
        servicos.revisao.conferir_fonte(adv, cid, a["codigo"], "verificada")


def _auditoria(servicos, acao):
    au = servicos.banco.t("auditoria")
    with servicos.banco.leitura() as c:
        return [json.loads(r) for r in c.execute(select(au.c.detalhe_json).where(au.c.acao == acao)).scalars()]


# ------------------------------------------------------------------ conferir a fonte
def test_so_o_advogado_da_area_confere_e_a_conferencia_fica_assinada(servicos):
    cid, adv, _ = _em_revisao(servicos)
    codigo = servicos.casos.ver(adv, cid)["analise"]["afirmacoes"][0]["codigo"]
    with pytest.raises(Proibido):
        servicos.revisao.conferir_fonte(_usuario(servicos, "assistente", ["consumidor"]), cid, codigo, "verificada")
    with pytest.raises(Proibido):
        servicos.revisao.conferir_fonte(_usuario(servicos, "admin"), cid, codigo, "verificada")
    with pytest.raises(CasoNaoEncontrado):
        servicos.revisao.conferir_fonte(_usuario(servicos, "advogado", ["civel"]), cid, codigo, "verificada")
    with pytest.raises(ErroConta, match="link oficial"):
        servicos.revisao.conferir_fonte(adv, cid, codigo, "verificada", url="javascript:alert(1)")
    antes = servicos.casos.ver(adv, cid)["analise"]
    visto = servicos.revisao.conferir_fonte(adv, cid, codigo, "verificada")      # sem link: o oficial do catálogo
    a = next(x for x in visto["analise"]["afirmacoes"] if x["codigo"] == codigo)
    assert a["verificacao"] == "verificada" and a["verificada_por"] == "advogado" and a["motivo_pendencia"] is None
    af = servicos.banco.t("afirmacoes")
    with servicos.banco.leitura() as c:
        linha = c.execute(select(af).where(af.c.codigo == codigo)).first()
    assert linha.conferida_por_usuario_id == adv.id and linha.url_oficial.startswith("https://") and linha.verificada_em
    pend = [x for x in visto["analise"]["afirmacoes"] if x["verificacao"] != "verificada"]
    assert len(pend) == len([x for x in antes["afirmacoes"] if x["verificacao"] != "verificada"]) - 1
    visto = servicos.revisao.conferir_fonte(adv, cid, codigo, "divergente", nota="o artigo trata de outro prazo")
    assert next(x for x in visto["analise"]["afirmacoes"] if x["codigo"] == codigo)["motivo_pendencia"].startswith("o artigo")
    assert _auditoria(servicos, "revisao.fonte_conferida")[-1] == {"afirmacao": codigo, "decisao": "divergente",
                                                                     "pendentes": len(antes["afirmacoes"])}


# ------------------------------------------------------------------ aprovar
def test_aprovar_so_com_tudo_conferido_e_a_edicao_guarda_o_original(servicos):
    cid, adv, _ = _em_revisao(servicos)
    with pytest.raises(ErroFluxo, match="sem fonte verificada"):
        servicos.revisao.aprovar(adv, cid)
    _conferir_todas(servicos, adv, cid)
    with pytest.raises(ErroConta, match="só dá para editar"):
        servicos.revisao.aprovar(adv, cid, {"afirmacoes": "x"})
    visto = servicos.revisao.aprovar(adv, cid, {"o_que_fazer": "Notificar a loja por escrito e aguardar 30 dias.",
                                                "resumo_dos_fatos": EXEMPLO["resumo_dos_fatos"]})
    assert visto["status"] == "aprovado" and visto["analise"]["editada"]
    assert visto["analise"]["resposta"]["o_que_fazer"].startswith("Notificar a loja")
    an, rv = servicos.banco.t("analises"), servicos.banco.t("revisoes")
    with servicos.banco.leitura() as c:
        original = json.loads(c.execute(select(an.c.resposta_json).where(an.c.caso_id == cid)).scalar())
        guardada = c.execute(select(rv.c.json_editado).where(rv.c.caso_id == cid)).scalar()
    assert original["o_que_fazer"] == EXEMPLO["o_que_fazer"]                     # o original da IA fica
    assert cofre.protegido(guardada) and "Notificar" not in guardada              # a edição vai cifrada
    assert _auditoria(servicos, "revisao.aprovada")[-1]["campos_editados"] == ["o_que_fazer"]   # só o que mudou


# ------------------------------------------------------------------ pedir correção e recusar
def test_correcao_volta_para_a_ia_com_as_notas_pseudonimizadas(servicos):
    cid, adv, _ = _em_revisao(servicos)
    notas = (f"A cliente {NOME_REAL} (CPF 111.444.777-35, e-mail maria@example.com) comprou em {EMPRESA}: "
             "refaça o prazo com a data de entrega.")
    with pytest.raises(ErroConta):
        servicos.revisao.pedir_correcao(adv, cid, "   ")
    visto = servicos.revisao.pedir_correcao(adv, cid, notas)
    assert visto["status"] == "correcao_solicitada"
    assert NOME_REAL not in json.dumps(visto["historico"], ensure_ascii=False)     # o histórico só tem o motivo genérico
    falsa = IaFalsa()
    servicos.analise.modelo = falsa
    assert servicos.analise.analisar(adv, cid)["analise"]["versao"] == 2
    servicos.fila.rodar_pendentes()                    # a tarefa leva "com_notas": o status já mudou quando ela roda
    entrada = json.loads(falsa.chamadas[0]["entrada"])["notas_da_revisao"]
    assert "[PESSOA_1]" in entrada and "[EMPRESA_1]" in entrada and "[DADO_REMOVIDO]" in entrada
    for dado in (NOME_REAL, EMPRESA, "111.444.777-35", "maria@example.com", CPF_REAL):
        assert dado not in entrada


def test_recusar_exige_motivo(servicos):
    cid, adv, _ = _em_revisao(servicos)
    with pytest.raises(ErroConta):
        servicos.revisao.recusar(adv, cid, "")
    assert servicos.revisao.recusar(adv, cid, "conflito de interesses com outro cliente")["status"] == "recusado"
    rv = servicos.banco.t("revisoes")
    with servicos.banco.leitura() as c:
        r = c.execute(select(rv.c.decisao, rv.c.comentario).where(rv.c.caso_id == cid)).first()
    assert r.decisao == "recusar" and cofre.abrir_texto(r.comentario).startswith("conflito")


# ------------------------------------------------------------------ a mensagem ao cliente
def test_rascunho_em_linguagem_simples_com_os_nomes_e_sem_o_interno(servicos):
    cid, adv, _ = _em_revisao(servicos)
    with pytest.raises(ErroConta):
        servicos.revisao.rascunho_mensagem(adv, cid)                              # ainda não aprovado
    _conferir_todas(servicos, adv, cid)
    servicos.revisao.aprovar(adv, cid, {"o_que_fazer": "Vamos notificar [EMPRESA_1] por escrito, com o protocolo "
                                                       "[PROTOCOLO_1]."})                 # vale o texto editado
    texto = servicos.revisao.rascunho_mensagem(adv, cid)["mensagem"]
    assert texto.startswith(f"Olá, {NOME_REAL.split()[0]}.") and f"notificar {EMPRESA}" in texto and "998877" in texto
    assert "[" not in texto                                                        # nenhum marcador sobra
    assert "Documentos que ainda precisamos" in texto and "Perguntas para você" in texto and "OAB/PR 123" in texto
    assert EXEMPLO["riscos"][0]["descricao"] not in texto                          # riscos e afirmações não vão
    assert EXEMPLO["afirmacoes"][0]["texto"] not in texto


def test_enviar_so_aprovado_e_o_cliente_le_no_portal(servicos):
    cid, adv, cli = _em_revisao(servicos)
    with pytest.raises(ErroConta):
        servicos.revisao.enviar(adv, cid, "Olá")                                   # sem aprovação, nada vai
    _conferir_todas(servicos, adv, cid)
    servicos.revisao.aprovar(adv, cid)
    with pytest.raises(ErroConta):
        servicos.revisao.enviar(adv, cid, "  ")
    mensagem = "Olá, Maria. Concluímos a análise: vamos notificar a loja por escrito."
    assert servicos.revisao.enviar(adv, cid, mensagem)["status"] == "enviado_cliente"
    ev = servicos.banco.t("envios_cliente")
    with servicos.banco.leitura() as c:
        e = c.execute(select(ev).where(ev.c.caso_id == cid)).first()
    assert e.conteudo_sha256 == hashlib.sha256(mensagem.encode()).hexdigest() and cofre.protegido(e.mensagem_cifrada)
    cliente = Usuario(cli, NOME_REAL, "cliente", False, frozenset(), False)       # o dono do caso, no portal
    meu = servicos.triagem.meu_caso(cliente, cid)
    assert meu["situacao"] == "Resposta enviada" and meu["resposta"]["mensagem"] == mensagem
    servicos.contas.aguardar_mensagens()                                           # o e-mail só avisa
    caixa = "\n".join(a.read_text(encoding="utf-8") for a in (servicos.local.raiz / "caixa-de-saida").glob("*.txt"))
    assert "resposta do escritório" in caixa and "notificar a loja" not in caixa
