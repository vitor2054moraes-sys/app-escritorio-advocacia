"""Módulo 2 — coleta: o cliente fotografa os documentos, o sistema guarda cifrado, lê (OCR do Windows) e identifica; a
equipe confere. E os serviços por área no painel do cliente (sessão 07, pedido do usuário)."""
import os
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from conftest import APP, criar_admin, criar_usuario, entrar, entrar_com_senha_trocada
from juridico.casos_de_uso import coleta as uc_coleta
from juridico.casos_de_uso.areas import carregar_catalogo
from juridico.dominio import identificacao as idf
from juridico.infra import cofre, ocr_windows
from juridico.api import rotas
from test_cadastro_e_segundo_fator import SENHA_CLIENTE, caixa, cadastrar

CATALOGO = carregar_catalogo()
CPF_CLIENTE = "52998224725"
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4          # basta a assinatura: o OCR é trocado nos testes
JPG = b"\xff\xd8\xff\xe0" + bytes(200)
RG = ("REPUBLICA FEDERATIVA DO BRASIL\nCARTEIRA DE IDENTIDADE\nREGISTRO GERAL 12.345.678-9\nNOME MARIA TESTE\n"
      "FILIACAO JOSE TESTE\nNATURALIDADE CURITIBA-PR\nCPF 529.982.247-25")
CONTA_LUZ = "COPEL DISTRIBUICAO\nCONTA DE ENERGIA ELETRICA\nUNIDADE CONSUMIDORA 1234\nCONSUMO 230 KWH\nVENCIMENTO 10/12/2026"
CTPS = "CARTEIRA DE TRABALHO E PREVIDENCIA SOCIAL\nCTPS DIGITAL\nCONTRATO DE TRABALHO\nDATA DE ADMISSAO 01/02/2020"
RELATO_TRABALHO = ("Fui demitido sem justa causa da empresa onde trabalhei por três anos e não recebi a rescisão nem as "
                   "horas extras que fazia todo mês.")


# ------------------------------------------------------------------ puro: identificação
@pytest.mark.parametrize("texto, esperado", [
    (RG, "identidade"),
    ("CARTEIRA NACIONAL DE HABILITACAO\nPERMISSAO PARA DIRIGIR\nDETRAN-PR\nFILIACAO", "identidade"),
    (CONTA_LUZ, "comprovante_residencia"),
    (CTPS, "ctps"),
    ("RECIBO DE PAGAMENTO DE SALARIO\nSALARIO BASE 3.000,00\nTOTAL DE VENCIMENTOS\nLIQUIDO A RECEBER", "holerites"),
    ("DANFE - DOCUMENTO AUXILIAR DA NOTA FISCAL ELETRONICA\nCHAVE DE ACESSO 4126...", "nota_fiscal"),
    ("REPUBLICA FEDERATIVA DO BRASIL\nREGISTRO CIVIL DAS PESSOAS NATURAIS\nCERTIDÃO DE CASAMENTO\nREGIME DE BENS", "certidao_casamento"),
    ("PODER JUDICIARIO\nMANDADO DE CITAÇÃO\nO OFICIAL DE JUSTIÇA ... FICA CITADO para contestar", "citacao_intimacao"),
    ("POLÍCIA CIVIL DO PARANÁ\nBOLETIM DE OCORRÊNCIA Nº 2026/123\nNATUREZA DA OCORRÊNCIA: FURTO", "boletim_ocorrencia"),
    ("CONTRATO DE LOCAÇÃO RESIDENCIAL\nLOCADOR: ...\nLOCATÁRIO: ...\nCLÁUSULA 1ª - DO ALUGUEL", "contrato_locacao"),
])
def test_identifica_o_tipo_pelo_texto_lido(texto, esperado):
    ident = idf.identificar(texto)
    assert ident.codigo == esperado and ident.confianca in ("alta", "media") and ident.sinais


def test_sem_sinais_suficientes_nao_identifica_e_o_catalogo_bate():
    assert idf.identificar("").codigo is None
    assert idf.identificar("Bom dia, segue a foto do que conversamos ontem.").codigo is None
    assert idf.identificar("VENCIMENTO 10/12").codigo is None              # um sinal fraco só: não basta
    docs = CATALOGO["documentos"]
    assert set(idf.SINAIS) <= set(docs) and idf.DO_TITULAR <= set(docs)
    assert set(docs) - set(idf.SINAIS) == {"comunicacoes", "fotos_videos"}    # sem texto típico: nunca identificados
    # o contrato de locação também serve onde se pede "o contrato do caso"
    assert idf.coerente(idf.identificar("CONTRATO DE LOCAÇÃO\nLOCADOR\nLOCATÁRIO\nCLÁUSULA 2"), "contrato_objeto")
    assert not idf.coerente(idf.identificar(CONTA_LUZ), "identidade")


def test_numeros_de_documento_validos_no_texto():
    cpfs, cnpjs = idf.numeros("CPF 529.982.247-25 e outro 529 982 247 25; errado 111.111.111-11 e 123.456.789-00; "
                              "CNPJ 11.222.333/0001-81")
    assert cpfs == ["52998224725"] and cnpjs == ["11222333000181"]


# ------------------------------------------------------------------ pela API (OCR trocado por um falso)
class OcrFalso:
    def __init__(self):
        self.texto, self.falhar, self.chamadas = RG, False, 0

    def __call__(self, dados, mime):
        self.chamadas += 1
        if self.falhar:
            raise ocr_windows.OcrFalhou("foto ilegível")
        return ocr_windows.Leitura((tuple(self.texto.splitlines()),), "pt-BR", 1)


@pytest.fixture
def ocr(servicos):
    falso = OcrFalso()
    servicos.coleta.ocr = falso
    return falso


def cliente_com_caso(app, email="coleta@example.com", servico="trabalho", relato=RELATO_TRABALHO, documento=CPF_CLIENTE):
    c = TestClient(app, headers=APP)
    assert cadastrar(c, email=email, documento=documento).status_code == 202
    entrar(c, email, SENHA_CLIENTE)
    r = c.post("/api/cliente/casos", json={"relato": relato, "servico": servico})
    assert r.status_code == 201, r.text
    return c, r.json()


def enviar(c, caso_id, dados=PNG, item=None, nome="foto.png"):
    params = {"nome": nome, **({"item": item} if item else {})}
    return c.post(f"/api/cliente/casos/{caso_id}/documentos", params=params, content=dados,
                  headers={"Content-Type": "application/octet-stream"})


def test_foto_identificada_entra_no_item_certo_cifrada(app, servicos, ocr):
    c, caso = cliente_com_caso(app)
    assert (caso["area"], caso["status"]) == ("trabalhista", "aguardando_documentos")
    r = enviar(c, caso["id"])                                  # "o sistema identifica": sem item
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["item"] == "identidade" and d["identificado"]["codigo"] == "identidade" and "Identificamos" in d["mensagem"]
    b = servicos.banco
    with b.leitura() as cx:
        doc = cx.execute(select(b.t("documentos"))).first()
        item = cx.execute(select(b.t("documentos_exigidos")).where(b.t("documentos_exigidos").c.codigo == "identidade")).first()
        audit = " ".join(x.detalhe_json or "" for x in cx.execute(select(b.t("auditoria"))))
    assert item.status == "recebido" and doc.exigido_id == item.id
    assert doc.documento_confere == "confere" and doc.identificado_confianca == "alta" and doc.ocr_status == "feito"
    assert cofre.protegido(doc.nome_arquivo_cifrado) and cofre.protegido(doc.texto_extraido_cifrado)
    assert cofre.abrir_texto(doc.texto_extraido_cifrado) == RG and doc.tipo_mime == "image/png"
    # o arquivo no disco: cifrado, com nome opaco, fora da pasta do projeto
    arquivo = servicos.local.arquivos / f"{doc.chave_armazenamento}.dpapi"
    bruto = arquivo.read_bytes()
    assert PNG not in bruto and cofre.abrir(bruto) == PNG and "foto" not in arquivo.name
    assert "529" not in audit and "MARIA" not in audit and "foto.png" not in audit      # nada pessoal na auditoria
    # o cliente vê o que mandou e em que pé está (sem o texto lido)
    meu = c.get(f"/api/cliente/casos/{caso['id']}").json()
    assert meu["servico"] == "Problema no trabalho ou demissão" and meu["recebe_documentos"]
    assert meu["documentos"][0]["item"] == "identidade" and "texto" not in meu["documentos"][0]
    assert next(i for i in meu["checklist"] if i["codigo"] == "identidade")["status"] == "recebido"


def test_foto_no_item_errado_avisa_e_ocr_falho_nao_perde_o_arquivo(app, servicos, ocr):
    c, caso = cliente_com_caso(app)
    ocr.texto = CONTA_LUZ
    d = enviar(c, caso["id"], item="ctps").json()
    assert d["item"] == "ctps" and d["coerente"] is False and "parece comprovante" in d["mensagem"]
    ocr.falhar = True
    d = enviar(c, caso["id"], dados=JPG, item="identidade", nome="rg.jpg").json()
    assert d["ocr"] == "falhou" and d["item"] == "identidade" and "não conseguimos ler" in d["mensagem"]
    with servicos.banco.leitura() as cx:
        docs = cx.execute(select(servicos.banco.t("documentos"))).all()
    assert len(docs) == 2 and {x.ocr_status for x in docs} == {"feito", "falhou"}


def test_tipo_tamanho_dono_e_limite(app, servicos, ocr, monkeypatch):
    c, caso = cliente_com_caso(app)
    assert enviar(c, caso["id"], dados=b"GIF89a" + bytes(50)).status_code == 422           # pelos bytes, não pelo nome
    assert enviar(c, caso["id"], dados=b"").status_code == 422
    assert enviar(c, caso["id"], item="inventado").status_code == 422
    monkeypatch.setattr(uc_coleta, "TAMANHO_MAX", 500)
    monkeypatch.setattr(rotas, "TAMANHO_MAX", 500)
    assert enviar(c, caso["id"]).status_code == 413
    monkeypatch.undo()
    servicos.coleta.ocr = ocr
    # caso de outro cliente: 404 e a tentativa na auditoria
    outro, _ = cliente_com_caso(app, email="outro@example.com", documento="11144477735")
    assert enviar(outro, caso["id"]).status_code == 404
    with servicos.banco.leitura() as cx:
        negadas = [x for x in cx.execute(select(servicos.banco.t("auditoria"))) if x.acao == "caso.acesso_negado"]
    assert negadas and "documentos" in negadas[-1].detalhe_json
    # limite por dia
    monkeypatch.setattr(uc_coleta, "ENVIOS_POR_DIA", 1)
    assert enviar(c, caso["id"]).status_code == 201
    assert enviar(c, caso["id"]).status_code == 429
    # a equipe não envia pelo portal do cliente
    assert TestClient(app, headers=APP).post(f"/api/cliente/casos/{caso['id']}/documentos", content=PNG).status_code == 401


def test_equipe_confere_e_o_caso_fica_completo(app, cliente, servicos, ocr):
    c, caso = cliente_com_caso(app)
    criar_admin(cliente, servicos)
    _, email_adv, prov = criar_usuario(cliente, "advogado", areas=("trabalhista",))
    adv = entrar_com_senha_trocada(app, email_adv, prov)
    _, email_as, prov_as = criar_usuario(cliente, "assistente", areas=("trabalhista",))
    assis = entrar_com_senha_trocada(app, email_as, prov_as)
    _, email_out, prov_out = criar_usuario(cliente, "advogado", areas=("consumidor",))
    de_fora = entrar_com_senha_trocada(app, email_out, prov_out)
    rg = enviar(c, caso["id"]).json()["id"]
    ocr.texto = CTPS
    enviar(c, caso["id"])
    v = adv.get(f"/api/casos/{caso['id']}").json()["coleta"]
    assert {d["item"] for d in v["documentos"]} == {"identidade", "ctps"}
    doc_rg = next(d for d in v["documentos"] if d["id"] == rg)
    assert doc_rg["texto"] == RG and doc_rg["documento_confere"] == "confere" and doc_rg["identificado"]["confianca"] == "alta"
    # ver o arquivo: o original, com a leitura registrada; quem não é da área não vê
    r = adv.get(f"/api/casos/{caso['id']}/documentos/{rg}/arquivo")
    assert r.status_code == 200 and r.content == PNG and r.headers["content-type"] == "image/png"
    assert de_fora.get(f"/api/casos/{caso['id']}/documentos/{rg}/arquivo").status_code == 404
    assert c.get(f"/api/casos/{caso['id']}/documentos/{rg}/arquivo").status_code == 403
    # validar sem documento não vale; recusar e dispensar exigem motivo; dispensar só o advogado
    url = f"/api/casos/{caso['id']}/checklist"
    assert adv.post(f"{url}/comprovante_residencia", json={"decisao": "validar"}).status_code == 422
    assert adv.post(f"{url}/comprovante_residencia", json={"decisao": "dispensar"}).status_code == 422
    assert assis.post(f"{url}/comprovante_residencia", json={"decisao": "dispensar", "motivo": "x"}).status_code == 403
    assert assis.post(f"{url}/identidade", json={"decisao": "validar"}).json()["status"] == "validado"
    r = adv.post(f"{url}/ctps", json={"decisao": "recusar", "motivo": "foto cortada, mande a página do contrato"})
    assert r.json()["status"] == "recusado"
    assert any("foto cortada" in m and "Carteira de Trabalho" in m for m in caixa(servicos))      # o cliente é avisado
    meu = c.get(f"/api/cliente/casos/{caso['id']}").json()
    assert any(d["situacao"].startswith("Recusado: foto cortada") for d in meu["documentos"])
    ocr.texto = CTPS
    enviar(c, caso["id"], item="ctps")
    assert adv.post(f"{url}/ctps", json={"decisao": "validar"}).json()["caso_status"] == "aguardando_documentos"
    r = adv.post(f"{url}/comprovante_residencia", json={"decisao": "dispensar", "motivo": "endereço já no contrato"})
    assert r.json()["caso_status"] == "documentos_completos"          # todos os obrigatórios: o caso avança sozinho
    # recusar um obrigatório de caso completo reabre a coleta — só o advogado
    assert assis.post(f"{url}/identidade", json={"decisao": "recusar", "motivo": "vencido"}).status_code == 403
    r = adv.post(f"{url}/identidade", json={"decisao": "recusar", "motivo": "documento vencido"})
    assert r.json()["caso_status"] == "aguardando_documentos"
    # o cliente não apaga o que já foi validado; apaga o resto e o item volta a pendente
    ctps_validado = next(d["id"] for d in meu["documentos"] if d["item"] == "ctps")
    assert c.delete(f"/api/cliente/casos/{caso['id']}/documentos/{ctps_validado}").status_code == 422
    novo = enviar(c, caso["id"], item="identidade").json()["id"]
    assert c.delete(f"/api/cliente/casos/{caso['id']}/documentos/{novo}").status_code == 200
    with servicos.banco.leitura() as cx:
        apagado = cx.execute(select(servicos.banco.t("documentos")).where(servicos.banco.t("documentos").c.id == novo)).first()
    assert apagado.apagado_em and apagado.texto_extraido_cifrado is None
    assert not (servicos.local.arquivos / f"{apagado.chave_armazenamento}.dpapi").exists()


def test_documento_sem_item_a_equipe_poe_no_lugar(app, cliente, servicos, ocr):
    c, caso = cliente_com_caso(app)
    ocr.texto = "Bom dia, segue a foto."
    d = enviar(c, caso["id"]).json()
    assert d["item"] is None and d["identificado"] is None
    criar_admin(cliente, servicos)
    r = cliente.post(f"/api/casos/{caso['id']}/checklist/comprovante_residencia",
                     json={"decisao": "validar", "documento_id": d["id"]})
    assert r.status_code == 200 and r.json()["status"] == "validado"


# ------------------------------------------------------------------ serviços por área
def test_servico_abre_o_caso_na_area_e_a_equipe_confirma(app, cliente, servicos, ocr):
    c = TestClient(app, headers=APP)
    assert cadastrar(c, email="servico@example.com", documento=CPF_CLIENTE).status_code == 202
    entrar(c, "servico@example.com", SENHA_CLIENTE)
    f = c.get("/api/triagem/formulario").json()
    codigos = {s["codigo"]: s for s in f["servicos"]}
    areas = {a["codigo"] for a in CATALOGO["areas"]}
    assert len(codigos) == 12 and all(s["area"] in areas and s["perguntas"] for s in codigos.values())
    assert c.post("/api/cliente/casos", json={"relato": RELATO_TRABALHO, "servico": "inventado"}).status_code == 422
    # o relato combina com o serviço: área com confiança alta
    r = c.post("/api/cliente/casos", json={"relato": RELATO_TRABALHO, "servico": "trabalho"}).json()
    assert (r["area"], r["confianca"], r["servico"]) == ("trabalhista", "alta", "trabalho")
    # o relato é de consumo, o serviço escolhido foi INSS: a área do serviço, confiança baixa, a equipe confirma
    relato = "Comprei uma geladeira que veio com defeito e a loja não quer trocar o produto nem devolver o dinheiro."
    r = c.post("/api/cliente/casos", json={"relato": relato, "servico": "inss"}).json()
    assert (r["area"], r["confianca"], r["status"]) == ("previdenciario", "baixa", "aguardando_documentos")
    criar_admin(cliente, servicos)
    v = cliente.get(f"/api/casos/{r['id']}").json()["triagem"]
    assert v["servico"]["codigo"] == "inss" and v["area_a_confirmar"] and v["area_classificada"] == "consumidor"
    assert cliente.post(f"/api/casos/{r['id']}/area/confirmar").json()["area_confianca"] == "alta"
    assert not cliente.get(f"/api/casos/{r['id']}").json()["triagem"]["area_a_confirmar"]


def test_exportacao_traz_os_documentos_enviados_e_camera_so_no_proprio_site(app, servicos, ocr):
    c, caso = cliente_com_caso(app)
    enviar(c, caso["id"], nome="meu-rg.png")
    dados = c.get("/api/eu/exportar").json()
    enviados = dados["casos"][0]["documentos_enviados"]
    assert enviados == [{"nome": "meu-rg.png", "tipo": "image/png", "enviado_em": enviados[0]["enviado_em"],
                         "identificado_como": "identidade"}]
    assert "camera=(self)" in c.get("/").headers["permissions-policy"]


# ------------------------------------------------------------------ o OCR de verdade (Windows)
def _png_com_texto(linhas: list[str]) -> bytes:
    script = ("Add-Type -AssemblyName System.Drawing; $b = New-Object System.Drawing.Bitmap 1400, 700; "
              "$g = [System.Drawing.Graphics]::FromImage($b); $g.Clear([System.Drawing.Color]::White); "
              "$f = New-Object System.Drawing.Font('Arial', 34); $y = 30; "
              + "".join(f"$g.DrawString('{x}', $f, [System.Drawing.Brushes]::Black, 40, $y); $y += 100; " for x in linhas)
              + "$m = New-Object System.IO.MemoryStream; $b.Save($m, [System.Drawing.Imaging.ImageFormat]::Png); "
              "[Console]::Out.Write([Convert]::ToBase64String($m.ToArray()))")
    import base64
    r = subprocess.run([str(ocr_windows.POWERSHELL), "-NoProfile", "-NonInteractive", "-Command", script],
                       capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return base64.b64decode(r.stdout)


def _pdf_com_texto(linhas: list[str]) -> bytes:
    """Um PDF mínimo (Helvetica), montado à mão com os deslocamentos certos na tabela xref."""
    corpo = "BT /F1 26 Tf 40 520 Td " + " ".join(f"({x}) Tj 0 -46 Td" for x in linhas) + " ET"
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 600] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            f"<< /Length {len(corpo)} >>\nstream\n{corpo}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    saida, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(saida))
        saida += f"{i} 0 obj\n{o}\nendobj\n".encode("latin-1")
    xref = len(saida)
    saida += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + "".join(f"{o:010d} 00000 n \n" for o in offs).encode()
    saida += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return saida


@pytest.mark.skipif(not ocr_windows.disponivel(), reason="OCR do Windows indisponível")
def test_ocr_do_windows_le_foto_e_pdf_de_verdade():
    foto = _png_com_texto(["REPUBLICA FEDERATIVA DO BRASIL", "CARTEIRA DE IDENTIDADE", "FILIACAO JOSE TESTE",
                           "CPF 529.982.247-25"])
    leitura = ocr_windows.ler(foto, "image/png")
    assert leitura.idioma.lower().startswith("pt") and idf.identificar(leitura.texto).codigo == "identidade"
    assert idf.numeros(leitura.texto)[0] == ["52998224725"]
    pdf = _pdf_com_texto(["CERTIDAO DE CASAMENTO", "REGISTRO CIVIL DAS PESSOAS NATURAIS", "REGIME DE BENS: COMUNHAO PARCIAL"])
    leitura = ocr_windows.ler(pdf, "application/pdf")
    assert leitura.total_paginas == 1 and idf.identificar(leitura.texto).codigo == "certidao_casamento"
    with pytest.raises(ocr_windows.OcrFalhou):
        ocr_windows.ler(b"\x89PNG\r\n\x1a\nnao e imagem", "image/png")
