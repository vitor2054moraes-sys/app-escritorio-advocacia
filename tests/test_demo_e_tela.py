"""Demonstração com dados fictícios e a tela de conferência provisória."""
import json
import re
import shutil

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from conftest import APP, codigo_primeiro_acesso, criar_admin
from juridico import demo, locais
from juridico.api.app import criar_app, montar_servicos
from juridico.config import RAIZ


@pytest.fixture
def casos_teste(tmp_path, monkeypatch):
    """Dois casos: um com resposta do advogado-agente (o exemplo do modelo) e um sem resposta ainda."""
    pasta = tmp_path / "casos"
    (pasta / "respostas").mkdir(parents=True)
    for area in ("consumidor", "civel"):
        shutil.copy(RAIZ / "casos_ficticios" / f"{area}.json", pasta / f"{area}.json")
    exemplo = json.loads((RAIZ / "docs" / "exemplo_resposta.json").read_text(encoding="utf-8"))
    (pasta / "respostas" / "consumidor.json").write_text(json.dumps(exemplo, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(demo, "CASOS", pasta)
    return pasta


def test_demo_so_monta_em_pasta_demo(tmp_path):
    with pytest.raises(RuntimeError, match="-demo"):
        demo.carregar(locais.Local(tmp_path / "AppAdvocacia"))


def test_demo_passa_pelo_fluxo_de_verdade(tmp_path, casos_teste, monkeypatch):
    monkeypatch.setattr(demo, "AREA_PRONTA_PARA_IA", "nenhuma")       # todos os casos com resposta já analisados
    local = locais.Local(tmp_path / "AppAdvocacia-demo")
    r = demo.carregar(local)
    por_area = {c["area"]: c for c in r["casos"]}
    assert por_area["consumidor"]["status"] == "em_revisao" and por_area["consumidor"]["analise"]
    assert por_area["civel"]["status"] == "aguardando_documentos" and not por_area["civel"]["analise"]
    texto = (local.raiz / "acesso-demo.txt").read_text(encoding="utf-8")
    assert "admin@demo.invalid" in texto and texto.count("@demo.invalid") == 14      # 13 da equipe + o cliente
    assert "chave do aplicativo:" in texto
    s = montar_servicos(local)
    assert s.auditoria.verificar()["ok"]
    h = s.banco.t("historico_status")
    with s.banco.leitura() as c:
        caminhos = [(x.de, x.para) for x in c.execute(select(h).order_by(h.c.caso_id, h.c.ordem))]
    assert ("pendente", "em_revisao") in caminhos and ("documentos_completos", "em_analise") in caminhos
    s.banco.fechar()


def test_demo_tem_um_caso_pronto_para_o_advogado_pedir_a_analise(tmp_path, casos_teste):
    """Sessão 10 (módulo 3): o caso de consumidor espera o advogado; a análise usa a resposta gravada (sem custo)."""
    local = locais.Local(tmp_path / "AppAdvocacia-demo")
    r = demo.carregar(local)
    por_area = {c["area"]: c for c in r["casos"]}
    assert por_area["consumidor"]["status"] == "documentos_completos" and not por_area["consumidor"]["analise"]
    from juridico.infra.ia import IaGravada
    s = montar_servicos(local, modelo_ia=IaGravada())
    u = s.banco.t("usuarios")
    with s.banco.leitura() as c:
        adv = s.contas.usuario(c.execute(select(u.c.id).where(u.c.email == "consumidor@demo.invalid")).scalar())
    caso = next(c for c in s.casos.listar(adv) if c["area"] == "consumidor")
    s.analise.analisar(adv, caso["id"])
    assert s.fila.rodar_pendentes() == 1               # sessão 13: a chamada da IA roda na fila
    visto = s.casos.ver(adv, caso["id"])
    assert visto["status"] == "pendente" and visto["analise"]["modelo"].startswith("resposta gravada")
    assert all(a["verificacao"] == "pendente" for a in visto["analise"]["afirmacoes"])
    assert s.auditoria.verificar()["ok"]
    s.banco.fechar()


def test_demo_acompanha_dois_processos_ficticios_sem_sair_do_computador(tmp_path, casos_teste):
    """Sessão 15 (módulo 7): o DataJud GRAVADO; um processo com andamento novo (o alerta) e um não encontrado."""
    local = locais.Local(tmp_path / "AppAdvocacia-demo")
    demo.carregar(local)
    s = montar_servicos(local, consulta_datajud=demo.DATAJUD)
    u = s.banco.t("usuarios")
    with s.banco.leitura() as c:
        adv = s.contas.usuario(c.execute(select(u.c.id).where(u.c.email == "consumidor@demo.invalid")).scalar())
    caso = next(c for c in s.casos.listar(adv) if c["area"] == "consumidor")
    v = s.processos.listar(adv, caso["id"])
    assert v["datajud"]["modo"] == "gravado" and len(v["alertas"]) == 1
    assert sorted(p["situacao"] for p in v["processos"]) == ["encontrado", "nao_encontrado"]
    assert s.auditoria.verificar()["ok"]
    s.banco.fechar()


def test_demo_admin_ve_tudo_e_advogado_so_a_area(tmp_path, casos_teste, monkeypatch):
    monkeypatch.setattr(demo, "AREA_PRONTA_PARA_IA", "nenhuma")
    local = locais.Local(tmp_path / "AppAdvocacia-demo")
    demo.carregar(local)
    senhas = {}
    linhas = (local.raiz / "acesso-demo.txt").read_text(encoding="utf-8").splitlines()
    for i, ln in enumerate(linhas):
        if ln.strip().startswith("e-mail:"):
            senhas[ln.split(":", 1)[1].strip()] = linhas[i + 1].split(":", 1)[1].strip()
    app = criar_app(montar_servicos(local), hosts_extra=("testserver",))

    assert demo.segredo_demo(local)

    def entrar(email):
        c = TestClient(app, headers=APP)
        r = c.post("/api/auth/entrar", json={"email": email, "senha": senhas[email]})
        assert r.status_code == 200 and r.json()["etapa"] == "segundo_fator", r.text   # a equipe já tem o fator
        # o mesmo código serve para contas diferentes (o "não repetir" é por conta)
        r = c.post("/api/auth/segundo-fator", json={"desafio": r.json()["desafio"], "codigo": demo.codigo_agora(local)})
        assert r.status_code == 200, r.text
        c.headers["X-Advocacia-Chave"] = r.json()["chave_sessao"]
        return c
    admin, consumidor, penal = entrar("admin@demo.invalid"), entrar("consumidor@demo.invalid"), entrar("penal@demo.invalid")
    assert len(admin.get("/api/casos").json()["casos"]) == 2
    assert [c["area"] for c in consumidor.get("/api/casos").json()["casos"]] == ["consumidor"]
    assert penal.get("/api/casos").json()["casos"] == []
    cid = consumidor.get("/api/casos").json()["casos"][0]["id"]
    caso = admin.get(f"/api/casos/{cid}").json()
    assert caso["analise"]["resposta"]["caso_id"] == "caso-exemplo-0001" and caso["relato"].startswith("Comprei")
    visto = consumidor.get(f"/api/casos/{cid}").json()
    assert visto["status"] == "em_revisao" and visto["analise"]["afirmacoes"]          # a revisão (módulo 4) é dela
    assert not {"aprovado", "correcao_solicitada"} & {p["para"] for p in visto["proximas"]}   # nunca pela rota genérica
    cli = TestClient(app, headers=APP)       # o cliente fictício entra e cai no cadastro do segundo fator
    r = cli.post("/api/auth/entrar", json={"email": "cliente@demo.invalid", "senha": senhas["cliente@demo.invalid"]})
    assert r.status_code == 200 and r.json()["papel"] == "cliente" and r.json()["cadastrar_segundo_fator"] is True


def test_tela_servida_com_os_cabecalhos(cliente):
    r = cliente.get("/")
    assert r.status_code == 200 and "App de Advocacia" in r.text and "default-src 'self'" in r.headers["content-security-policy"]
    js = cliente.get("/app.js")
    assert js.status_code == 200 and "X-Advocacia-Chave" in js.text
    assert cliente.get("/api/nao-existe").json()["erro"] == "rota da API não encontrada"   # a tela não engole a API


def test_tela_entra_sem_innerhtml():
    js = (RAIZ / "web_simples" / "app.js").read_text(encoding="utf-8")
    codigo = "\n".join(ln for ln in js.splitlines() if not ln.strip().startswith("//"))
    assert "innerHTML" not in codigo and "insertAdjacentHTML" not in codigo and "eval(" not in codigo


def test_termo_servido_tem_a_versao_que_o_cadastro_grava(cliente):
    from juridico.casos_de_uso.contas import VERSAO_TERMO
    r = cliente.get("/termo.html")
    assert r.status_code == 200 and VERSAO_TERMO in r.text and "art. 18" in r.text
    js = cliente.get("/app.js").text
    assert all(x in js for x in ("#/cadastro", "#/esqueci", "/api/auth/segundo-fator", "textContent"))
    assert not re.search(r"\.innerHTML|outerHTML|insertAdjacentHTML|document\.write", js)   # só textContent


def test_tela_achata_listas_e_o_hidden_vale(cliente):
    """Achados das capturas de tela da sessão 04: a análise aparecia como "[object HTMLDivElement]", um "null" solto
    aparecia nas telas do admin e o menu (com "Sair") aparecia para quem não entrou."""
    js = cliente.get("/app.js").text
    corpo = js[js.index("function mostrar"):js.index("function erro")]
    assert ".flat(Infinity)" in corpo and "f !== null" in corpo
    assert "[hidden] { display: none !important; }" in cliente.get("/estilo.css").text


def test_tela_tem_o_botao_do_primeiro_acesso(cliente, servicos):
    """Sessão 06 (pedido do usuário: "inclua um botão de primeiro acesso para criar a conta adm"). O botão só aparece
    sem administrador; o código continua só no arquivo deste computador — nem a página nem a API o mostram."""
    js = cliente.get("/app.js").text
    assert all(x in js for x in ("#/primeiro-acesso", "/api/auth/primeiro-acesso", "Primeiro acesso: criar a conta de administrador",
                                 "primeiro-acesso.txt"))
    bloco = js[js.index("function blocoPrimeiroAcesso"):js.index("function telaEntrar")]
    assert "if (!PRIMEIRO_PENDENTE) return null;" in bloco               # com administrador, o botão some
    assert "PRIMEIRO_PENDENTE = !!estado.primeiro_acesso_pendente;" in js
    assert cliente.get("/api/auth/estado").json()["primeiro_acesso_pendente"] is True
    codigo = codigo_primeiro_acesso(servicos)
    for caminho in ("/", "/app.js", "/estilo.css", "/api/auth/estado"):
        assert codigo not in cliente.get(caminho).text
    criar_admin(cliente, servicos)
    assert cliente.get("/api/auth/estado").json()["primeiro_acesso_pendente"] is False


def test_tela_tem_os_servicos_e_o_envio_de_documentos(cliente):
    """Sessão 07: os cartões de serviço no painel do cliente, a câmera/arquivo no caso e a conferência da equipe."""
    js = cliente.get("/app.js").text
    assert all(x in js for x in ("cartoesServicos", "#/novo/", "getUserMedia", "enviarBytes", "/documentos?",
                                 "blocoColeta", "/checklist/", "/area/confirmar", "readAsDataURL"))
    assert not re.search(r"\.innerHTML|outerHTML|insertAdjacentHTML|document\.write", js)
    assert ".servicos" in cliente.get("/estilo.css").text

def test_tela_tem_o_guia_de_primeiro_acesso(cliente):
    """Sessão 16 (pedido do usuário: "avisos de primeiro acesso para que um iniciante entenda o que é cada botão"): um
    guia por grupo de papel, que abre sozinho só na primeira vez e reabre pelo botão "Guia". Sessão 17: a marca "já
    viu" fica NA CONTA (servidor); o navegador só apaga a marca antiga."""
    html, js = cliente.get("/").text, cliente.get("/app.js").text
    assert 'id="b-guia"' in html and 'id="guia" role="dialog"' in html
    for grupo in ("cliente", "equipe", "admin"):
        assert f"  {grupo}: [" in js, grupo
    assert not re.search(r"localStorage\.(?:setItem|getItem)", js)       # nada do guia (nem outra coisa) no navegador
    assert 'api("POST", "/api/auth/guia-visto")' in js and "if (pronto && !EU.guia_visto) abrirGuia();" in js
    ids = set(re.findall(r'id="([^"]+)"', html)) | set(re.findall(r'id: "([^"]+)"', js))
    for alvo in re.findall(r'alvo: "#([A-Za-z][\w-]*)"', js):            # todo passo aponta para algo que existe
        assert alvo in ids, alvo
    assert ".guia-alvo" in cliente.get("/estilo.css").text
    assert not re.search(r"\.innerHTML|outerHTML|insertAdjacentHTML|document\.write", js)


def test_tela_abre_com_a_apresentacao(cliente):
    """20/12/2026 (pedido do usuário): a apresentação abre toda vez que o site abre, antes da entrada; "Entrar" chama o
    iniciar() de sempre. O script novo segue as regras da tela: só textContent e nada guardado no navegador."""
    html = cliente.get("/").text
    assert '<body class="apresentando">' in html and 'id="apresentacao"' in html and "data-entrar" in html
    assert html.index("/apresentacao.js") < html.index("/app.js")          # define apresentar() antes do app.js usar
    js = cliente.get("/apresentacao.js")
    assert js.status_code == 200 and "function apresentar(seguir)" in js.text
    assert not re.search(r"\.innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(", js.text)
    assert not re.search(r"localStorage|sessionStorage|document\.cookie", js.text)
    assert "prefers-reduced-motion" in js.text and "prefers-reduced-motion" in cliente.get("/apresentacao.css").text
    assert 'apresentar(iniciar);' in cliente.get("/app.js").text
    # 21/12/2026: as fontes saem do próprio site (a CSP só aceita font-src 'self'), com o tipo certo e a licença junto
    for fonte in ("Literata", "HankenGrotesk"):
        r = cliente.get(f"/fontes/{fonte}-latin.woff2")
        assert r.status_code == 200 and r.headers["content-type"] == "font/woff2" and r.content[:4] == b"wOF2"
        assert f'href="/fontes/{fonte}-latin.woff2"' in html
        assert "SIL OPEN FONT LICENSE" in cliente.get(f"/fontes/OFL-{fonte}.txt").text
