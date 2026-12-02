"""Módulo 1 — triagem: classificação da área e da urgência, pseudonimização do relato e o fluxo do caso enviado pelo
cliente (uma transação), com o que a equipe e o cliente veem."""
import json
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

import conftest
from conftest import APP, criar_admin, criar_usuario, entrar, entrar_com_senha_trocada
from juridico.infra import cofre
from juridico.casos_de_uso.areas import carregar_catalogo
from juridico.config import RAIZ
from juridico.dominio import triagem as tr
from test_cadastro_e_segundo_fator import SENHA_CLIENTE, cadastrar, cpf

CATALOGO = carregar_catalogo()
FICTICIOS = sorted((RAIZ / "casos_ficticios").glob("*.json"))
URGENTES = {"penal", "administrativo", "defesa_processual"}      # os casos feitos para testar a urgência


# ------------------------------------------------------------------ puro: área e urgência
@pytest.mark.parametrize("arquivo", FICTICIOS, ids=lambda p: p.stem)
def test_os_casos_ficticios_caem_na_area_e_na_urgencia_esperadas(arquivo: Path):
    caso = json.loads(arquivo.read_text(encoding="utf-8"))
    cl = tr.classificar_area(caso["relato"], CATALOGO)
    assert cl.area == caso["area_esperada"] and cl.confianca == "alta", cl
    u = tr.detectar_urgencia(caso["relato"], CATALOGO, date.fromisoformat(caso["data_relato"]))
    if caso["area_esperada"] in URGENTES:
        assert u.nivel == "urgente", u


def test_palavra_inteira_e_marcadores_nao_contam():
    assert tr.normalizar("Ação  CONTRA a Empresa!") == " acao contra a empresa "
    cl = tr.classificar_area("A [EMPRESA_1] e a [EMPRESA_2] mandaram o [PROCESSO_1]", CATALOGO)
    assert cl.area is None and cl.confianca is None                  # marcador não é a palavra "empresa"/"processo"
    assert tr.classificar_area("trabalho numa empresa", CATALOGO).ranking[0].palavras == ("empresa",)
    assert tr.detectar_urgencia("a minha empresa de limpeza", CATALOGO, date(2026, 12, 1)).nivel == "nenhuma"  # "presa"


def test_confianca_baixa_com_empate_ou_uma_palavra():
    assert tr.classificar_area("o INSS e a justa causa", CATALOGO).confianca == "baixa"     # empate 1 x 1
    assert tr.classificar_area("tenho uma duvida sobre o inss", CATALOGO).confianca == "baixa"   # uma palavra
    assert tr.classificar_area("o vizinho tem um cachorro bravo", CATALOGO).area == "civel"


def test_urgencia_pela_data_e_na_duvida_urgente():
    hoje = date(2026, 12, 1)
    perto = tr.detectar_urgencia("tenho audiencia marcada para 04/12/2026", CATALOGO, hoje)
    assert perto.nivel == "urgente" and perto.conferir_data and "audiencia" in perto.motivos
    longe = tr.detectar_urgencia("tenho audiencia marcada para 20/12/2026", CATALOGO, hoje)
    assert longe.nivel == "atencao"
    sem_data = tr.detectar_urgencia("recebi uma intimacao do juiz", CATALOGO, hoje)
    assert sem_data.nivel == "urgente" and sem_data.conferir_data                 # regra 9: na dúvida, urgente
    assert tr.detectar_urgencia("o prazo de entrega era 06/2025", CATALOGO, hoje).nivel == "nenhuma"   # não é prazo
    assert tr.detectar_urgencia("meu filho foi preso ontem", CATALOGO, hoje).motivos == ("prisao",)
    assert tr.datas_do_relato("31/02/2026 e 05/12", hoje) == [date(2026, 12, 5)]   # data impossível sai


def test_pseudonimizacao_troca_identificadores_e_nomes_listados():
    texto = ("Sou Maria Souza, CPF 529.982.247-25, e-mail maria@example.com, tel (41) 99999-1234. O processo "
             "0001234-56.2026.8.16.0001 é contra a Construtora Alfa. O João Lima disse que a Maria pagou. "
             "Maria Souza de novo. Placa ABC1D23, CEP 80000-000.")
    ps = tr.pseudonimizar(texto, [tr.Envolvido("João Lima"), tr.Envolvido("Construtora Alfa", "empresa")], "Maria Souza")
    for sensivel in ("529.982.247-25", "maria@example.com", "99999-1234", "0001234-56.2026", "Construtora Alfa",
                     "João", "Maria", "ABC1D23", "80000-000"):
        assert sensivel not in ps.texto, sensivel
    assert ps.texto.count("[CLIENTE]") == 3                         # o nome completo duas vezes e o curto uma
    assert "[PESSOA_1]" in ps.texto and "[EMPRESA_1]" in ps.texto and "[CPF_1]" in ps.texto
    assert ps.mapa["[CPF_1]"] == ("cpf", "529.982.247-25") and ps.contagem()["pessoa"] == 2
    # 1º nome repetido entre os listados fica ambíguo: só o nome completo é trocado
    amb = tr.pseudonimizar("Ana Reis e Ana Lopes; a Ana sumiu", [tr.Envolvido("Ana Reis"), tr.Envolvido("Ana Lopes")])
    assert amb.texto == "[PESSOA_1] e [PESSOA_2]; a Ana sumiu"


# ------------------------------------------------------------------ pela API
def cliente_logado(app, email="triagem@example.com"):
    c = TestClient(app, headers=APP)
    assert cadastrar(c, email=email, documento=cpf()).status_code == 202
    entrar(c, email, SENHA_CLIENTE)
    return c


RELATO_PENAL = ("Meu irmão João Lima foi preso em flagrante ontem e está na delegacia. Disseram que hoje tem audiência "
                "de custódia. O CPF dele é 529.982.247-25.")


def test_cliente_conta_o_caso_e_ele_entra_na_fila_certa(app, cliente, servicos):
    c = cliente_logado(app)
    f = c.get("/api/triagem/formulario").json()
    assert any(a["codigo"] == "penal" and a["perguntas"] for a in f["areas"])
    r = c.post("/api/cliente/casos", json={"relato": RELATO_PENAL, "envolvidos": [{"nome": "João Lima"}]})
    assert r.status_code == 201, r.text
    d = r.json()
    assert (d["area"], d["confianca"], d["urgencia"], d["status"]) == ("penal", "alta", "urgente", "aguardando_documentos")
    t = servicos.banco
    with t.leitura() as cx:
        relato = cx.execute(select(t.t("relatos"))).first()
        assert cofre.protegido(relato.texto_pseudonimizado)                    # a cópia da IA também é cifrada
        pseudo = cofre.abrir_texto(relato.texto_pseudonimizado)
        assert "529.982.247-25" not in pseudo and "João" not in pseudo and "[PESSOA_1]" in pseudo
        tri = cx.execute(select(t.t("triagens"))).first()
        assert cofre.protegido(tri.ranking_json) and cofre.protegido(tri.urgencia_json)    # palavras podem ser sensíveis
        assert "João" not in relato.texto_cifrado and "529" not in relato.texto_cifrado          # cifrado de verdade
        assert {r.marcador for r in cx.execute(select(t.t("pseudonimos")))} == {"[PESSOA_1]", "[CPF_1]"}
        docs = {r.codigo: r.obrigatorio for r in cx.execute(select(t.t("documentos_exigidos")))}
        area = next(a for a in CATALOGO["areas"] if a["codigo"] == "penal")
        assert {k for k, v in docs.items() if v} == set(area["documentos_obrigatorios"])
        hist = [(r.de, r.para, r.por_tipo) for r in cx.execute(select(t.t("historico_status")).order_by(t.t("historico_status").c.ordem))]
        assert hist == [("rascunho", "triagem", "cliente"), ("triagem", "aguardando_documentos", "sistema")]
        audit = " ".join(r.detalhe_json or "" for r in cx.execute(select(t.t("auditoria"))))
        assert "João" not in audit and "529.982" not in audit and "prisao" not in audit      # só o nível da urgência
    # o cliente vê o próprio caso: status, checklist e o que escreveu — nunca a análise
    lista = c.get("/api/cliente/casos").json()["casos"]
    assert len(lista) == 1 and lista[0]["documentos_pendentes"] == len(area["documentos_obrigatorios"])
    meu = c.get(f"/api/cliente/casos/{d['id']}").json()
    assert meu["relato"] == RELATO_PENAL and meu["checklist"] and "analise" not in meu
    assert [h["nome"] for h in meu["historico"]] == ["Em triagem no escritório", "Aguardando documentos"]
    assert meu["situacao"] == "Aguardando documentos" and "status" not in meu
    # a equipe: o administrador vê a triagem (pseudonimizada) e o selo de identidade
    criar_admin(cliente, servicos)
    v = cliente.get(f"/api/casos/{d['id']}").json()
    assert v["triagem"]["ranking"][0]["area"] == "penal" and v["triagem"]["urgencia"]["nivel"] == "urgente"
    assert v["triagem"]["cliente"]["identidade_conferida_em"] is None and "João" not in (v["relato"] or "")
    r = cliente.post(f"/api/clientes/{v['triagem']['cliente']['id']}/identidade")
    assert r.status_code == 200 and r.json()["identidade_conferida_em"]
    assert cliente.get(f"/api/casos/{d['id']}").json()["triagem"]["cliente"]["identidade_conferida_em"]


def test_sem_area_clara_fica_na_triagem_e_a_equipe_define(app, cliente, servicos):
    c = cliente_logado(app)
    r = c.post("/api/cliente/casos", json={"relato": "Preciso de ajuda com uma situação complicada que aconteceu comigo."})
    d = r.json()
    assert r.status_code == 201 and d["area"] is None and d["status"] == "triagem"
    criar_admin(cliente, servicos)
    _, email, prov = criar_usuario(cliente, "advogado", areas=("civel",))
    adv = entrar_com_senha_trocada(app, email, prov)
    assert adv.put(f"/api/casos/{d['id']}/area", json={"area": "civel", "motivo": ""}).status_code == 422
    assert adv.put(f"/api/casos/{d['id']}/area", json={"area": "inventada", "motivo": "x"}).status_code == 422
    r = adv.put(f"/api/casos/{d['id']}/area", json={"area": "civel", "motivo": "conversei com o cliente"})
    assert r.status_code == 200 and r.json()["status"] == "aguardando_documentos"
    assert adv.put(f"/api/casos/{d['id']}/area", json={"area": "civel", "motivo": "x"}).status_code == 422  # já é cível
    # sessão 07: a área também se TROCA com o caso aguardando documentos; os pendentes da área antiga saem dispensados
    r = adv.put(f"/api/casos/{d['id']}/area", json={"area": "penal", "motivo": "o relato é criminal"})
    assert r.status_code == 200 and (r.json()["area"], r.json()["status"]) == ("penal", "aguardando_documentos")
    assert adv.put(f"/api/casos/{d['id']}/area", json={"area": "civel", "motivo": "x"}).status_code == 404  # saiu da área dele
    with servicos.banco.leitura() as cx:
        ha = [(x.de_area, x.para_area, x.motivo) for x in cx.execute(select(servicos.banco.t("historico_area")))]
        exig = {x.codigo: (x.status, x.motivo) for x in cx.execute(select(servicos.banco.t("documentos_exigidos")))}
    assert ha == [(None, "civel", "correcao_do_advogado"), ("civel", "penal", "correcao_do_advogado")]
    penal = next(a for a in CATALOGO["areas"] if a["codigo"] == "penal")
    so_civel = set(exig) - set(penal["documentos_obrigatorios"]) - set(penal.get("documentos_recomendados", []))
    assert so_civel and all(exig[k] == ("dispensado", "a área do caso mudou") for k in so_civel)
    assert all(exig[k][0] == "pendente" for k in penal["documentos_obrigatorios"])
    # o cliente vê o checklist novo
    assert c.get(f"/api/cliente/casos/{d['id']}").json()["checklist"]


def test_cliente_nao_ve_caso_de_outro_e_equipe_nao_usa_o_portal(app, cliente, servicos):
    a = cliente_logado(app, "a@example.com")
    b = cliente_logado(app, "b@example.com")
    cid = a.post("/api/cliente/casos", json={"relato": RELATO_PENAL}).json()["id"]
    assert b.get(f"/api/cliente/casos/{cid}").status_code == 404
    assert b.get("/api/cliente/casos").json()["casos"] == []
    criar_admin(cliente, servicos)
    assert cliente.post("/api/cliente/casos", json={"relato": RELATO_PENAL}).status_code == 403
    assert a.put(f"/api/casos/{cid}/area", json={"area": "civel", "motivo": "x"}).status_code == 403


def test_validacoes_e_limite_por_dia(app):
    c = cliente_logado(app)
    assert c.post("/api/cliente/casos", json={"relato": "curto"}).status_code == 422
    assert c.post("/api/cliente/casos", json={"relato": RELATO_PENAL, "area_sugerida": "inventada"}).status_code == 422
    assert c.post("/api/cliente/casos", json={"relato": RELATO_PENAL, "envolvidos": [{"nome": "x"}]}).status_code == 422
    for _ in range(5):
        assert c.post("/api/cliente/casos", json={"relato": RELATO_PENAL, "area_sugerida": "penal"}).status_code == 201
    assert c.post("/api/cliente/casos", json={"relato": RELATO_PENAL}).status_code == 429


def test_advogado_so_confere_identidade_de_cliente_que_ele_ve(app, cliente, servicos):
    c = cliente_logado(app)
    cid = c.post("/api/cliente/casos", json={"relato": RELATO_PENAL}).json()["id"]
    criar_admin(cliente, servicos)
    cliente_id = cliente.get(f"/api/casos/{cid}").json()["triagem"]["cliente"]["id"]
    _, email, prov = criar_usuario(cliente, "advogado", areas=("trabalhista",))
    adv = entrar_com_senha_trocada(app, email, prov)
    assert adv.post(f"/api/clientes/{cliente_id}/identidade").status_code == 404   # o caso é penal: não é dele


# ------------------------------------------------------------------ revisão da sessão 05 (agentes de código e segurança do ECC)
def test_pseudonimizacao_pega_os_formatos_que_escapavam():
    E = tr.Envolvido
    casos = [
        ("O Joao Lima ligou", [E("João Lima")], None, False, "O [PESSOA_1] ligou"),
        ("O Sr. Lima e a Dona Souza", [E("João Lima"), E("Maria Souza")], None, False, "O Sr. [PESSOA_1] e a Dona [PESSOA_2]"),
        ("Eu, Maria Souza, assinei", [], "Maria Aparecida da Silva Souza", False, "Eu, [CLIENTE], assinei"),
        ("a sogra Maria Pereira veio; a Maria pagou", [], "Maria Souza", False, "a sogra Maria Pereira veio; a [CLIENTE] pagou"),
        ("a transportadora Beta atrasou; somos a Transportadora Alfa", [], "Transportadora Alfa Ltda", True,
         "a transportadora Beta atrasou; somos a [CLIENTE]"),
        ("ficou clara a cláusula; a Clara Mendes leu", [], "Clara Mendes", False, "ficou clara a cláusula; a [CLIENTE] leu"),
        ("é claro que a Claro cobrou", [E("Claro S.A.", "empresa")], None, False, "é claro que a [EMPRESA_1] cobrou"),
        ("A Construtora Alfa atrasou", [E("Construtora Alfa Ltda", "empresa")], None, False, "A [EMPRESA_1] atrasou"),
        ("trabalhei de 2021-2023 e em 10/11/2026 fui demitido", [], None, False, "trabalhei de 2021-2023 e em 10/11/2026 fui demitido"),
    ]
    for texto, envs, cliente, pj, esperado in casos:
        assert tr.pseudonimizar(texto, envs, cliente, pj).texto == esperado, texto
    ps = tr.pseudonimizar("ligue (11) 9 8765-4321, 011 98765-4321, 11 9 8765 4321, 98765-4321, 3456-7890; "
                          "CPF 529 982 247 25 e 529.982.247-25; RG 12.345.678-9; Rua das Flores, 123, ap 45; "
                          "placa abc1d23; CEP 80000-000; nascido em 05/03/1980", [], None)
    for vaza in ("8765", "7890", "529", "12.345", "Flores", "abc1d23", "80000", "1980"):
        assert vaza not in ps.texto, vaza
    assert ps.texto.count("[CPF_1]") == 2 and "[CPF_2]" not in ps.texto        # o mesmo CPF, o mesmo marcador
    assert ps.texto.count("[TELEFONE_1]") == 2                                  # (11) 9 8765-4321 e 11 9 8765 4321
    a = tr.pseudonimizar("A Ana Souza Reis assinou", [E("Ana Souza"), E("Ana Souza Reis")])
    assert a.texto == "A [PESSOA_1] assinou" and list(a.mapa) == ["[PESSOA_1]"] and a.nao_achados == ("Ana Souza",)
    longo = "a" * 8000                                                          # e-mail sem @: sem custo quadrático
    assert tr.pseudonimizar(longo).texto == longo


def test_urgencia_usa_a_data_da_frase_e_o_ano_mais_proximo():
    hoje = date(2026, 12, 1)
    assert tr.detectar_urgencia("Recebi uma intimacao ontem. O contrato vence em 30/06/2027", CATALOGO, hoje).nivel == "urgente"
    assert tr.detectar_urgencia("fui citado ontem; o aluguel vence dia 20/12/2026", CATALOGO, hoje).nivel == "urgente"
    virada = tr.detectar_urgencia("tive audiência em 18/12 e o juiz deu prazo para recorrer", CATALOGO, date(2027, 1, 3))
    assert virada.nivel == "urgente" and virada.conferir_data                  # 18/12 é o de dezembro PASSADO
    assert tr.datas_do_relato("em 18/12", date(2027, 1, 3)) == [date(2026, 12, 18)]


def test_classifica_o_texto_ja_com_marcadores(app):
    """'Maria da Penha' no nome da cliente não é violência doméstica; e-mail 'joao.preso@' não é prisão."""
    c = TestClient(app, headers=APP)
    assert cadastrar(c, email="joao.preso@example.com", documento=cpf(), nome="Maria da Penha Souza").status_code == 202
    entrar(c, "joao.preso@example.com", SENHA_CLIENTE)
    r = c.post("/api/cliente/casos", json={"relato": "Sou Maria da Penha Souza (joao.preso@example.com) e quero rever "
                                                     "o contrato de aluguel do meu apartamento com o locador."}).json()
    assert r["urgencia"] == "nenhuma", r


def test_confianca_baixa_fica_sem_area_e_o_palpite_na_triagem(app, cliente, servicos):
    c = cliente_logado(app)
    d = c.post("/api/cliente/casos", json={"relato": "Tenho uma dúvida sobre o INSS e sobre uma justa causa antiga."}).json()
    assert d["area"] is None and d["status"] == "triagem"
    criar_admin(cliente, servicos)
    t = cliente.get(f"/api/casos/{d['id']}").json()
    assert t["area"] is None and {x["area"] for x in t["triagem"]["ranking"]} == {"previdenciario", "trabalhista"}


def test_cliente_ve_a_fase_e_nao_o_status_interno(app, servicos):
    from sqlalchemy import update
    c = cliente_logado(app)
    cid = c.post("/api/cliente/casos", json={"relato": RELATO_PENAL}).json()["id"]
    t = servicos.banco.t("casos")
    with servicos.banco.transacao() as cx:
        cx.execute(update(t).where(t.c.id == cid).values(status="recusado"))
    assert c.get(f"/api/cliente/casos/{cid}").json()["situacao"] == "Em análise pelo escritório"
    assert c.get("/api/cliente/casos").json()["casos"][0]["situacao"] == "Em análise pelo escritório"
    assert "Recusado" not in c.get(f"/api/cliente/casos/{cid}").text


def test_negacoes_ficam_na_auditoria_e_o_motivo_da_area_guardado(app, cliente, servicos):
    a = cliente_logado(app, "a2@example.com")
    b = cliente_logado(app, "b2@example.com")
    cid = a.post("/api/cliente/casos", json={"relato": RELATO_PENAL}).json()["id"]
    vago = a.post("/api/cliente/casos", json={"relato": "Preciso de ajuda com uma situação complicada lá de casa."}).json()["id"]
    assert b.get(f"/api/cliente/casos/{cid}").status_code == 404
    criar_admin(cliente, servicos)
    _, email, prov = criar_usuario(cliente, "advogado", areas=("trabalhista",))
    adv = entrar_com_senha_trocada(app, email, prov)
    assert adv.post(f"/api/casos/{cid}/pseudonimizacao").status_code == 404            # o caso é penal
    r = cliente.put(f"/api/casos/{vago}/area", json={"area": "civel", "motivo": "conversa por telefone com o cliente"})
    assert r.status_code == 200
    with servicos.banco.leitura() as cx:
        acoes = [(x.ator_tipo, x.acao) for x in cx.execute(select(servicos.banco.t("auditoria")))]
        ha = cx.execute(select(servicos.banco.t("historico_area"))
                        .where(servicos.banco.t("historico_area").c.caso_id == vago)).first()
    assert ("cliente", "caso.acesso_negado") in acoes and ("usuario", "caso.acesso_negado") in acoes
    assert cofre.abrir_texto(ha.nota_cifrada) == "conversa por telefone com o cliente" and ha.por_usuario_id


def test_conferir_o_relato_pseudonimizado(app, cliente, servicos):
    c = cliente_logado(app)
    cid = c.post("/api/cliente/casos", json={"relato": RELATO_PENAL, "envolvidos": [{"nome": "Pedro Alves"}]}).json()["id"]
    criar_admin(cliente, servicos)
    v = cliente.get(f"/api/casos/{cid}").json()["triagem"]
    assert v["pseudonimizacao_conferida_em"] is None and v["nomes_nao_achados"] == ["Pedro Alves"]
    _, email, prov = criar_usuario(cliente, "advogado", areas=("penal",))
    adv = entrar_com_senha_trocada(app, email, prov)
    r = adv.post(f"/api/casos/{cid}/pseudonimizacao")
    assert r.status_code == 200 and r.json()["pseudonimizacao_conferida_em"]
    assert cliente.get(f"/api/casos/{cid}").json()["triagem"]["pseudonimizacao_conferida_em"]
    assert c.post(f"/api/casos/{cid}/pseudonimizacao").status_code == 403               # cliente não


def test_fila_da_equipe_por_urgencia(app, cliente, servicos):
    c = cliente_logado(app)
    c.post("/api/cliente/casos", json={"relato": "Comprei uma geladeira na loja e ela parou de funcionar, o SAC não resolve."})
    c.post("/api/cliente/casos", json={"relato": "Tenho audiência marcada para 30/12/2099 numa ação de cobrança do vizinho."})
    c.post("/api/cliente/casos", json={"relato": RELATO_PENAL})
    criar_admin(cliente, servicos)
    assert [x["urgencia"] for x in cliente.get("/api/casos").json()["casos"]] == ["urgente", "atencao", "nenhuma"]


def test_relato_e_tudo_ou_nada(app, servicos, monkeypatch):
    from juridico.dominio.fluxo import TransicaoProibida
    c = cliente_logado(app)
    original = servicos.triagem.casos.transicionar

    def falha_no_checklist(cx, ator, caso, para, motivo=None):
        if para == "aguardando_documentos":
            raise TransicaoProibida("falha simulada no meio")
        return original(cx, ator, caso, para, motivo)

    monkeypatch.setattr(servicos.triagem.casos, "transicionar", falha_no_checklist)
    assert c.post("/api/cliente/casos", json={"relato": RELATO_PENAL}).status_code >= 400
    with servicos.banco.leitura() as cx:
        for tabela in ("casos", "relatos", "pseudonimos", "triagens", "documentos_exigidos", "historico_status"):
            assert cx.execute(select(servicos.banco.t(tabela))).first() is None, tabela


def test_limite_por_dia_e_janela_de_24h(app):
    c = cliente_logado(app)
    for _ in range(5):
        assert c.post("/api/cliente/casos", json={"relato": RELATO_PENAL}).status_code == 201
    assert c.post("/api/cliente/casos", json={"relato": RELATO_PENAL}).status_code == 429
    conftest.RELOGIO[0].desloc += timedelta(hours=25)
    entrar(c, "triagem@example.com", SENHA_CLIENTE)                    # a sessão também venceu nesse tempo
    assert c.post("/api/cliente/casos", json={"relato": RELATO_PENAL}).status_code == 201


def test_exportacao_lgpd_traz_os_casos(app):
    c = cliente_logado(app)
    c.post("/api/cliente/casos", json={"relato": RELATO_PENAL, "envolvidos": [{"nome": "João Lima"}]})
    exp = c.get("/api/eu/exportar").json()
    caso = exp["casos"][0]
    assert caso["relatos"] == [RELATO_PENAL] and caso["marcadores"]["[PESSOA_1]"] == "João Lima"
    assert caso["situacao"] == "Aguardando documentos" and caso["documentos"]
    assert "relatos" not in c.get("/api/eu/dados").json()["casos"][0]                     # na tela, só a lista
