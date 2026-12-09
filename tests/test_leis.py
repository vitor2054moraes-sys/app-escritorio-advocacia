"""Sessão 14 — MCP "leis": a conferência das leis do catálogo e do trecho que a IA citou (regras 4 e 6).

Nenhum teste roda o leis-mcp de verdade: o executor é falso e devolve o JSON no formato do `read` (conferido contra o
leis-mcp 0.3.0 em 09/12/2026)."""
import copy
import json
import subprocess
import sys

import pytest
from sqlalchemy import select

from juridico.config import RAIZ
from juridico.dominio import verificacao
from juridico.infra import leis
from juridico.infra.leis import ArtigoInvalido, Leis, LeisIndisponivel, Pedido
from test_analise import EXEMPLO, IaFalsa, _analisar, _caso_pronto, _usuario

FONTES = {f["id"]: f for f in json.loads((RAIZ / "docs" / "fontes.json").read_text(encoding="utf-8"))["fontes"]}
CDC = FONTES["cdc"]
TEXTO_18 = ("**Art. 18.** Os fornecedores de produtos de consumo duráveis ou não duráveis respondem solidariamente "
            "pelos vícios de qualidade ou quantidade que os tornem impróprios ou inadequados ao consumo")
TEXTO_26 = ("**Art. 26.** O direito de reclamar pelos vícios aparentes ou de fácil constatação caduca em:\n\n"
            "I - trinta dias, tratando-se de fornecimento de serviço e de produtos não duráveis;")


def resposta(texto, urn=CDC["urn_lexml"], citacao="art. 18", titulo="Lei nº 8.078 de 11/09/1990", **mudar):
    r = {"norma": {"titulo": titulo, "urn": urn, "revogada": False},
         "dispositivo": {"citacao": citacao, "texto": texto},
         "vigencia": {"estado": "sem_revogacao_registrada"},
         "redacao": {"capturada_em": "2026-10-13", "commit_acervo": "c9f21b4ab11aa0d7ca6fe861d75028e94219c2d6"},
         "vigencia_online": {"dispositivo": {"situacao": "sem eventos registrados no Senado"}},
         "avisos": [], "fonte": f"https://normas.leg.br/?urn={urn}"}
    for chave, valor in mudar.items():
        parte, campo = chave.split("__")
        r[parte][campo] = valor
    return r


class Executor:
    """Faz o papel do `subprocess.run`: (norma, artigo) -> resposta, None (não existe) ou uma exceção."""

    def __init__(self, respostas, erro=None):
        self.respostas, self.erro, self.chamadas = respostas, erro, []

    def __call__(self, comando, **kw):
        self.chamadas.append((comando, kw))
        if self.erro:
            raise self.erro
        norma, artigo = comando[4], comando[5]
        r = self.respostas.get((norma, artigo), "ausente")
        if r == "ausente":
            return subprocess.CompletedProcess(comando, 2, b"", f"erro: Art. {artigo} não encontrado.".encode())
        if isinstance(r, bytes):
            return subprocess.CompletedProcess(comando, 0, r, b"")
        if isinstance(r, tuple):
            return subprocess.CompletedProcess(comando, r[0], b"", r[1].encode())
        return subprocess.CompletedProcess(comando, 0, json.dumps(r).encode("utf-8"), b"")


def _leis(respostas, erro=None):
    ex = Executor(respostas, erro)
    return Leis(["uvx", "-q", "leis-mcp@0.3.0", "read"], executar=ex), ex


# ------------------------------------------------------------------ o artigo
@pytest.mark.parametrize("texto, esperado", [
    ("art. 5º", [["5"]]),
    ("arts. 186 e 927", [["186"], ["927"]]),
    ("arts. 12 a 14", [["12"], ["13"], ["14"]]),
    ("arts. 1.711 a 1.722", [[str(n)] for n in range(1711, 1723)]),
    ("arts. 1 a 40", [["1"], ["40"]]),                               # intervalo grande: só as pontas
    ("art. 914 e seguintes", [["914"]]),
    ("art. 7º, II", [["7", "-c", "II"]]),
    ("art. 6º, inciso VIII", [["6", "-c", "VIII"]]),
    ("Art. 42, parágrafo único", [["42", "-p", "único"]]),
    ("art. 14, § 3º, II", [["14", "-p", "3", "-c", "II"]]),
    ("Art. 1.003, § 5º", [["1003", "-p", "5"]]),
    ("art. 798-A", [["798-A"]]),
    ("art. 5º, caput", [["5"]]),
    ("art. 1º, III, a)", [["1", "-c", "III", "-s", "a"]]),
])
def test_artigo_vira_argumentos_fechados(texto, esperado):
    assert [p.argumentos() for p in leis.pedidos(texto)] == esperado


@pytest.mark.parametrize("texto", ["", "art. 5º do CDC", "arts. 10 a 5", "arts. 12 a 14, II", "--help", "art. 5; rm -rf /",
                                   "art. 5º -p 1", "súmula 375"])
def test_artigo_fora_do_formato_e_recusado(texto):
    with pytest.raises(ArtigoInvalido):
        leis.pedidos(texto)


@pytest.mark.parametrize("texto, artigo", [
    ("art. 219, caput e parágrafo único", "219"), ("art. 13, I e II", "13"), ("art. 310, caput, I a III", "310"),
    ("art. 917, III e §§ 2º a 4º", "917"), ("art. 1.584, § 2º (parte final)", "1584"), ("art. 180, caput (pena)", "180"),
    ("art. 16, caput e incisos I a III", "16"), ("art. 29-A, caput e § 2º", "29-A"),
])
def test_varias_partes_de_um_artigo_viram_o_artigo_inteiro_so_no_que_a_ia_escreve(texto, artigo):
    assert [p.argumentos() for p in leis.pedidos(texto, flexivel=True)] == [[artigo]]
    with pytest.raises(ArtigoInvalido):
        leis.pedidos(texto)                                              # o catálogo continua no formato fechado


@pytest.mark.parametrize("texto", ["arts. 1.711, caput, e 1.715, caput", "art. 5º, 12", "art. 5º; --help",
                                   "art. 5º, caput (texto livre qualquer)"])
def test_flexivel_nao_aceita_outro_artigo_nem_texto_livre(texto):
    with pytest.raises(ArtigoInvalido):
        leis.pedidos(texto, flexivel=True)


def test_um_nivel_acima_nunca_o_artigo_inteiro():
    assert Pedido("53", None, "I", "a").acima() == Pedido("53", None, "I")
    assert Pedido("206", "5", "I").acima() == Pedido("206", "5")
    assert Pedido("6", None, "VIII").acima() is None and Pedido("206", "5").acima() is None


def test_norma_vem_do_catalogo_e_a_versao_do_mcp_json():
    assert leis.norma_do_catalogo(FONTES["cf"]) == "constituição"
    assert leis.norma_do_catalogo(FONTES["cc"]) == "Lei nº 10.406/2002"
    assert leis.norma_do_catalogo(FONTES["clt"]) == "Decreto-Lei nº 5.452/1943"
    with pytest.raises(ArtigoInvalido):
        leis.norma_do_catalogo(FONTES["ced_oab"])                       # resolução da OAB: conferência manual
    assert leis.pacote() == "leis-mcp@0.3.0"
    assert leis.conferivel(CDC) and not leis.conferivel(FONTES["ced_oab"]) and not leis.conferivel(FONTES["stj_sumula_375"])


def test_ligado_so_com_uvx_e_sem_o_desligado(monkeypatch):
    monkeypatch.setenv("JURIDICO_LEIS", "desligado")
    monkeypatch.setattr(leis.shutil, "which", lambda nome: "C:/uv/uvx.exe")
    assert Leis.do_ambiente() is None
    monkeypatch.delenv("JURIDICO_LEIS")
    assert Leis.do_ambiente().comando == ["C:/uv/uvx.exe", "-q", "leis-mcp@0.3.0", "read"]
    monkeypatch.setattr(leis.shutil, "which", lambda nome: None)
    assert Leis.do_ambiente() is None                                    # sem uvx: desligado, sem erro


# ------------------------------------------------------------------ a resposta
def test_julgar_confere_urn_revogacao_e_texto():
    p = Pedido("18")
    assert leis.julgar(CDC, p, resposta(TEXTO_18)).ok
    ok = leis.julgar(CDC, p, resposta(TEXTO_18))
    assert ok.acervo == "c9f21b4ab11a" and ok.capturada_em == "2026-10-13" and ok.fonte.endswith(CDC["urn_lexml"])
    casos = {
        "não é a do catálogo": resposta(TEXTO_18, urn="urn:lex:br:federal:lei:1991-10-18;8245"),
        "revogada ou sem vigência": resposta(TEXTO_18, norma__revogada=True),
        "divergem": resposta(TEXTO_18, vigencia__estado="conflitante"),
        "revogado segundo o próprio texto": resposta(TEXTO_18, dispositivo__situacao={"revogado": True}),
        "vetado": resposta(TEXTO_18, dispositivo__situacao={"vetado": True}),
        "registra o dispositivo como revogado": resposta(TEXTO_18, vigencia_online__dispositivo={"situacao": "revogado"}),
        "sem texto": resposta(""),
    }
    for motivo, r in casos.items():
        j = leis.julgar(CDC, p, r)
        assert not j.ok and motivo in j.motivo, motivo


def test_constituicao_confere_pelo_titulo():
    cf = FONTES["cf"]
    r = resposta("**Art. 5º** Todos são iguais perante a lei", urn=None, titulo=cf["referencia"])
    assert leis.julgar(cf, Pedido("5"), r).ok
    r["norma"]["titulo"] = "Constituição do Estado de São Paulo"
    assert not leis.julgar(cf, Pedido("5"), r).ok


def test_trecho_tem_que_estar_no_texto_palavra_por_palavra():
    assert leis.trecho_no_texto("respondem solidariamente pelos vícios de qualidade ou quantidade", TEXTO_18)
    assert leis.trecho_no_texto("  RESPONDEM   solidariamente\npelos vícios ", TEXTO_18)          # espaço e maiúscula
    assert leis.trecho_no_texto("Art. 18. Os fornecedores de produtos", TEXTO_18)                 # sem o negrito
    assert leis.trecho_no_texto("Os fornecedores [...] respondem solidariamente", TEXTO_18)      # reticências, na ordem
    assert not leis.trecho_no_texto("respondem solidariamente [...] Os fornecedores", TEXTO_18)  # fora de ordem
    assert not leis.trecho_no_texto("respondem subsidiariamente pelos vícios", TEXTO_18)         # palavra trocada
    assert not leis.trecho_no_texto("vícios", TEXTO_18)                                           # curto demais
    assert not leis.trecho_no_texto(None, TEXTO_18)
    # "§ 3 o" (como o Planalto escreve) e "1°" (o sinal de grau) são o mesmo "3º" e "1º" do acervo
    assert leis.trecho_no_texto("§ 3 o Em três anos: (...) V - a pretensão", "§ 3º Em três anos:\n\nV - a pretensão")
    assert leis.trecho_no_texto("das alternativas do § 1° deste artigo", "das alternativas do § 1º deste artigo")
    assert not leis.trecho_no_texto("das alternativas do § 2º deste artigo", "das alternativas do § 1º deste artigo")
    assert leis.trecho_no_texto("prevista no caput , não haverá condenação", "prevista no caput, não haverá condenação")
    assert not leis.trecho_no_texto("se homem, e 60 (sessenta), se mulher", "se homem e 60 (sessenta), se mulher")


# ------------------------------------------------------------------ o adaptador
def test_ler_monta_o_comando_e_guarda_na_memoria():
    l, ex = _leis({("Lei nº 8.078/1990", "26"): resposta(TEXTO_26, citacao="art. 26, I")})
    r = l.ler("Lei nº 8.078/1990", Pedido("26", inciso="I"))
    assert r["dispositivo"]["citacao"] == "art. 26, I"
    comando, kw = ex.chamadas[0]
    assert comando == ["uvx", "-q", "leis-mcp@0.3.0", "read", "Lei nº 8.078/1990", "26", "-c", "I"]
    assert kw["env"]["PYTHONIOENCODING"] == "utf-8" and kw["timeout"] == leis.TEMPO_S and "shell" not in kw
    l.ler("Lei nº 8.078/1990", Pedido("26", inciso="I"))
    assert len(ex.chamadas) == 1                                                  # a segunda veio da memória


def test_ler_trata_artigo_inexistente_erro_e_resposta_quebrada():
    l, _ = _leis({("Lei nº 8.078/1990", "8"): b"isto nao e json",
                  ("Lei nº 8.078/1990", "9"): (2, "erro: Não entendi a referência 'x'."),
                  ("Lei nº 8.078/1990", "11"): (2, "erro: Não encontrei artigos em x.md (formato não reconhecido)."),
                  ("Lei nº 8.078/1990", "10"): (1, "Traceback: rede fora")})
    assert l.ler("Lei nº 8.078/1990", Pedido("9999")) is None
    with pytest.raises(LeisIndisponivel):
        l.ler("Lei nº 8.078/1990", Pedido("8"))
    with pytest.raises(ArtigoInvalido):
        l.ler("Lei nº 8.078/1990", Pedido("9"))
    with pytest.raises(ArtigoInvalido, match="formato legível"):          # a Lei 14.133 no acervo de 2026-10
        l.ler("Lei nº 8.078/1990", Pedido("11"))
    with pytest.raises(LeisIndisponivel):
        l.ler("Lei nº 8.078/1990", Pedido("10"))
    for erro in (subprocess.TimeoutExpired("uvx", 90), FileNotFoundError("uvx")):
        l2, _ = _leis({}, erro)
        with pytest.raises(LeisIndisponivel):
            l2.ler("Lei nº 8.078/1990", Pedido("18"))


def test_conferir_afirmacao():
    l, _ = _leis({("Lei nº 8.078/1990", "18"): resposta(TEXTO_18),
                  ("Lei nº 8.078/1990", "26"): resposta(TEXTO_26, citacao="art. 26, I")})
    ok, motivo, leitura = l.conferir_afirmacao(CDC, "art. 18", "respondem solidariamente pelos vícios")
    assert ok and motivo is None and leitura.fonte.startswith("https://normas.leg.br/")
    assert l.conferir_afirmacao(CDC, "art. 26, I", "trinta dias, tratando-se de fornecimento de serviço")[0]
    assert l.conferir_afirmacao(CDC, "art. 18", None)[1] == "sem trecho citado para conferir no texto da lei"
    assert "não está no texto" in l.conferir_afirmacao(CDC, "art. 18", "respondem só se houver culpa provada")[1]
    assert "não existe nesta norma" in l.conferir_afirmacao(CDC, "art. 999", "qualquer coisa bem comprida aqui")[1]
    assert "não lê" in l.conferir_afirmacao(CDC, "art. 18 do CDC", "respondem solidariamente pelos vícios")[1]
    assert l.conferir_afirmacao(CDC, "art. 18, caput e § 1º", "respondem solidariamente pelos vícios")[0]  # artigo inteiro


def test_trecho_com_o_cabecalho_do_paragrafo_sobe_um_nivel():
    cc = FONTES["cc"]
    so_inciso = resposta("I - a pretensão de cobrança de dívidas líquidas constantes de instrumento público ou particular;",
                         urn=cc["urn_lexml"], citacao="art. 206, § 5º, I")
    paragrafo = resposta("§ 5º Em cinco anos:\n\nI - a pretensão de cobrança de dívidas líquidas constantes de instrumento "
                         "público ou particular;\n\nII - a pretensão dos profissionais liberais", urn=cc["urn_lexml"],
                         citacao="art. 206, § 5º")
    l, ex = _leis({("Lei nº 10.406/2002", "206"): so_inciso})
    trecho = "§ 5º Em cinco anos: I - a pretensão de cobrança de dívidas líquidas"
    assert not l.conferir_afirmacao(cc, "art. 206, § 5º, I", trecho)[0]          # o inciso sozinho não tem o "§ 5º"

    def por_argumentos(comando, **kw):
        r = paragrafo if comando[5:] == ["206", "-p", "5"] else so_inciso
        return subprocess.CompletedProcess(comando, 0, json.dumps(r).encode("utf-8"), b"")
    l2 = Leis(["uvx", "-q", "leis-mcp@0.3.0", "read"], executar=por_argumentos)
    ok, _, leitura = l2.conferir_afirmacao(cc, "art. 206, § 5º, I", trecho)
    assert ok and leitura.citacao == "art. 206, § 5º"
    # mas o trecho de OUTRO parágrafo do artigo não passa: a subida para no parágrafo citado
    assert not l2.conferir_afirmacao(cc, "art. 206, § 5º, I", "Prescreve em dez anos a pretensão qualquer")[0]


def test_ferramenta_do_catalogo_grava_so_a_verificacao(tmp_path, monkeypatch):
    sys.path.insert(0, str(RAIZ / "tools"))
    import conferir_fontes
    catalogo = tmp_path / "fontes.json"
    original = (RAIZ / "docs" / "fontes.json").read_text(encoding="utf-8")
    catalogo.write_text(original, encoding="utf-8")
    monkeypatch.setattr(conferir_fontes, "CATALOGO", catalogo)
    nova = {"status": "pendente", "como": "mcp_leis", "verificado_em": None, "problema": "teste"}
    conferir_fontes.gravar({"cdc": nova})
    depois = catalogo.read_text(encoding="utf-8")
    assert json.loads(depois)["fontes"][[f["id"] for f in json.loads(depois)["fontes"]].index("cdc")]["verificacao"] == nova
    linhas_antes, linhas_depois = original.splitlines(), depois.splitlines()
    assert len(linhas_antes) == len(linhas_depois)
    assert sum(a != b for a, b in zip(linhas_antes, linhas_depois)) == 1           # só a linha do CDC mudou

    l, _ = _leis({("Lei nº 8.078/1990", n): resposta(f"**Art. {n}.** texto do artigo {n} da lei", citacao=f"art. {n}")
                  for n in ("6", "12", "13", "14", "18", "26", "27", "42")})
    v, linhas = conferir_fontes.conferir_fonte(l, CDC)
    assert v["status"] == "verificada" and v["acervo"] == "c9f21b4ab11a" and len(linhas) == 8
    l2, _ = _leis({})
    v2, _ = conferir_fontes.conferir_fonte(l2, CDC)
    assert v2["status"] == "pendente" and "não existe nesta norma" in v2["problema"] and v2["verificado_em"] is None


# ------------------------------------------------------------------ na análise da IA (módulo 3)
def _com_afirmacoes(*afirmacoes):
    dados = copy.deepcopy(EXEMPLO)
    dados["afirmacoes"] = [dict({"verificacao": "pendente", "trecho_citado": None}, **a) for a in afirmacoes]
    return dados


def _afirmacoes_no_banco(servicos):
    af = servicos.banco.t("afirmacoes")
    with servicos.banco.leitura() as c:
        return {r.codigo: r for r in c.execute(select(af))}


def test_analise_confere_o_trecho_no_mcp_leis(servicos):
    servicos.analise.leis, _ = _leis({("Lei nº 8.078/1990", "18"): resposta(TEXTO_18)})
    servicos.analise.modelo = IaFalsa(_com_afirmacoes(
        {"id": "A1", "texto": "Os fornecedores respondem juntos.", "fonte_id": "cdc", "artigo": "art. 18",
         "trecho_citado": "respondem solidariamente pelos vícios de qualidade"},
        {"id": "A2", "texto": "Inventada.", "fonte_id": "cdc", "artigo": "art. 18",
         "trecho_citado": "respondem apenas quando houver culpa"},
        {"id": "A3", "texto": "Súmula.", "fonte_id": "stj_sumula_375", "artigo": "Súmula 375",
         "trecho_citado": "O reconhecimento da fraude à execução depende do registro da penhora"}))
    cid, _ = _caso_pronto(servicos)
    visto = _analisar(servicos, _usuario(servicos, "advogado", ["consumidor"]), cid)
    assert visto["status"] == "pendente"                                   # A2 e A3 ainda pendentes
    b = _afirmacoes_no_banco(servicos)
    assert (b["A1"].verificacao, b["A1"].verificada_por) == ("verificada", "mcp_leis")
    assert b["A1"].verificada_em and b["A1"].url_oficial.startswith("https://normas.leg.br/")
    assert b["A2"].verificacao == "pendente" and "não está no texto" in b["A2"].motivo_pendencia
    assert b["A2"].verificada_por is None and b["A3"].verificacao == "pendente"         # súmula: não é do MCP "leis"
    au = servicos.banco.t("auditoria")
    with servicos.banco.leitura() as c:
        d = json.loads(c.execute(select(au.c.detalhe_json).where(au.c.acao == "analise.gerada")).scalar())
    assert d["conferidas_mcp_leis"] == 1 and d["pendentes"] == 2


def test_tudo_conferido_vai_para_a_revisao(servicos):
    servicos.analise.leis, _ = _leis({("Lei nº 8.078/1990", "18"): resposta(TEXTO_18)})
    servicos.analise.modelo = IaFalsa(_com_afirmacoes(
        {"id": "A1", "texto": "Respondem juntos.", "fonte_id": "cdc", "artigo": "art. 18",
         "trecho_citado": "respondem solidariamente pelos vícios de qualidade"}))
    cid, _ = _caso_pronto(servicos)
    assert _analisar(servicos, _usuario(servicos, "advogado", ["consumidor"]), cid)["status"] == "em_revisao"


def test_mcp_fora_do_ar_deixa_pendente_com_o_motivo(servicos):
    servicos.analise.leis, _ = _leis({}, OSError("sem rede"))
    servicos.analise.modelo = IaFalsa(_com_afirmacoes(
        {"id": "A1", "texto": "x", "fonte_id": "cdc", "artigo": "art. 18", "trecho_citado": "respondem solidariamente pelos"}))
    cid, _ = _caso_pronto(servicos)
    assert _analisar(servicos, _usuario(servicos, "advogado", ["consumidor"]), cid)["status"] == "pendente"
    assert "não respondeu" in _afirmacoes_no_banco(servicos)["A1"].motivo_pendencia


def test_id_repetido_ou_ausente_nao_herda_conferencia(servicos):
    servicos.analise.leis, _ = _leis({("Lei nº 8.078/1990", "18"): resposta(TEXTO_18)})
    servicos.analise.modelo = IaFalsa(_com_afirmacoes(
        {"id": "A1", "texto": "ok", "fonte_id": "cdc", "artigo": "art. 18",
         "trecho_citado": "respondem solidariamente pelos vícios de qualidade"},
        {"id": "A1", "texto": "repetida", "fonte_id": "stj_sumula_375", "artigo": "Súmula 375", "trecho_citado": None}))
    cid, _ = _caso_pronto(servicos)
    _analisar(servicos, _usuario(servicos, "advogado", ["consumidor"]), cid)
    assert all(r.verificacao == "pendente" for r in _afirmacoes_no_banco(servicos).values())
    # sem id: o verificador inventa "A1", que nunca casa com a conferência de outra afirmação
    r = verificacao.verificar({"afirmacoes": [{"texto": "sem id", "fonte_id": "cdc", "artigo": "art. 18"}]}, FONTES,
                              {"A1": "mcp_leis"})
    assert r[0].codigo == "A1" and r[0].verificacao == "pendente"
