"""Sessão 10: o app fora do Windows — cofre, OCR e banco trocáveis.

Neste computador (Windows, sem Tesseract, sem `cryptography`, sem PostgreSQL) rodam as partes simuladas; na integração
contínua (`.github/workflows/ci.yml`) rodam as de verdade: AES-GCM e Tesseract no Linux, a suíte inteira no PostgreSQL.
"""
import base64
import importlib.util
import secrets
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from conftest import PG_URL, SO_SQLITE
from juridico import locais
from juridico.api.app import montar_servicos
from juridico.dominio import identificacao as idf
from juridico.infra import cofre, copia_seguranca, ocr, ocr_tesseract
from juridico.infra.banco import Banco, travar_para_numerar

FIXTURES = Path(__file__).parent / "fixtures"
TEM_CRYPTOGRAPHY = importlib.util.find_spec("cryptography") is not None


@pytest.fixture
def cofre_limpo(monkeypatch):
    cofre.esquecer()
    yield monkeypatch
    cofre.esquecer()


# ------------------------------------------------------------------ cofre
def test_cada_valor_diz_quem_o_cifrou():
    nome = cofre.obter().nome
    guardado = cofre.proteger_texto("Maria Fictícia")
    assert guardado.startswith(f"{nome}:") and "Maria" not in guardado and cofre.protegido(guardado)
    assert cofre.abrir_texto(guardado) == "Maria Fictícia"
    bruto = cofre.proteger(b"%PDF-1.4 documento")
    assert bruto.startswith(cofre.CABECALHO + nome.encode() + b":") and b"documento" not in bruto
    assert cofre.abrir(bruto) == b"%PDF-1.4 documento"
    assert not cofre.protegido("texto em claro") and not cofre.protegido("outro:abc")


@pytest.mark.skipif(sys.platform != "win32", reason="DPAPI só no Windows")
def test_arquivo_antigo_dpapi_puro_continua_abrindo():
    antigo = cofre.CofreDpapi().proteger(b"chave de antes da sessao 10")      # sem o cabecalho JCF1
    assert cofre.abrir(antigo) == b"chave de antes da sessao 10"


@pytest.mark.skipif(not TEM_CRYPTOGRAPHY, reason="a biblioteca cryptography fica só no Linux/nuvem")
def test_aes_gcm_cifra_autentica_e_recusa_chave_errada():
    chave = secrets.token_bytes(32)
    c = cofre.CofreAesGcm(chave)
    a, b = c.proteger(b"segredo"), c.proteger(b"segredo")
    assert a != b and c.abrir(a) == b"segredo"                                  # nonce aleatório a cada vez
    alterado = a[:-1] + bytes([a[-1] ^ 1])
    with pytest.raises(ValueError, match="alterado"):
        c.abrir(alterado)                                                       # a tag do GCM pega 1 bit trocado
    with pytest.raises(ValueError, match="OUTRA chave"):
        cofre.CofreAesGcm(secrets.token_bytes(32)).abrir(a)


@pytest.mark.skipif(not TEM_CRYPTOGRAPHY, reason="a biblioteca cryptography fica só no Linux/nuvem")
def test_aes_gcm_pela_variavel_de_ambiente(cofre_limpo, tmp_path):
    chave = cofre.nova_chave_mestra()
    cofre_limpo.setenv("JURIDICO_COFRE", "aesgcm")
    cofre_limpo.setenv("JURIDICO_CHAVE_MESTRA", chave)
    assert cofre.abrir_texto(cofre.proteger_texto("x")) == "x" and cofre.obter().nome == "aesgcm"
    cofre.esquecer()                                                            # agora pelo arquivo do "secret"
    cofre_limpo.delenv("JURIDICO_CHAVE_MESTRA")
    (tmp_path / "chave").write_text(chave + "\n", encoding="ascii")
    cofre_limpo.setenv("JURIDICO_CHAVE_MESTRA_ARQUIVO", str(tmp_path / "chave"))
    assert cofre.abrir(cofre.proteger(b"y")) == b"y"


def test_sem_chave_mestra_o_cofre_recusa_em_vez_de_gravar_em_claro(cofre_limpo):
    cofre_limpo.setenv("JURIDICO_COFRE", "aesgcm")
    cofre_limpo.delenv("JURIDICO_CHAVE_MESTRA", raising=False)
    cofre_limpo.delenv("JURIDICO_CHAVE_MESTRA_ARQUIVO", raising=False)
    assert not cofre.disponivel()
    with pytest.raises(cofre.CofreIndisponivel):
        cofre.proteger_texto("nome do cliente")
    cofre_limpo.setenv("JURIDICO_COFRE", "rot13")
    cofre.esquecer()
    with pytest.raises(cofre.CofreIndisponivel):
        cofre.obter()


# ------------------------------------------------------------------ OCR
def test_escolha_do_ocr(monkeypatch):
    monkeypatch.setenv("JURIDICO_OCR", "tesseract")
    assert ocr.leitor().nome == "tesseract"
    monkeypatch.setenv("JURIDICO_OCR", "windows")
    assert ocr.leitor().nome == "windows"
    monkeypatch.setenv("JURIDICO_OCR", "nuvem-qualquer")
    with pytest.raises(ValueError):
        ocr.leitor()


def test_tesseract_le_a_imagem_pela_entrada_padrao(monkeypatch):
    chamadas = []

    def falso(cmd, input=None, **_kw):
        chamadas.append((cmd, input))
        return subprocess.CompletedProcess(cmd, 0, b"CARTEIRA DE IDENTIDADE\n\n  CPF 529.982.247-25 \n", b"")

    monkeypatch.setenv("JURIDICO_TESSERACT", "/usr/bin/tesseract")
    monkeypatch.setattr(ocr_tesseract.subprocess, "run", falso)
    leitura = ocr_tesseract.LEITOR.ler(b"\x89PNG...", "image/png")
    assert chamadas == [(["/usr/bin/tesseract", "stdin", "stdout", "-l", "por"], b"\x89PNG...")]   # nada em disco
    assert leitura.paginas == (("CARTEIRA DE IDENTIDADE", "CPF 529.982.247-25"),) and leitura.total_paginas == 1
    with pytest.raises(ocr.OcrFalhou):
        ocr_tesseract.LEITOR.ler(b"x", "image/png", idioma="xx-YY")             # idioma fora da lista fechada
    with pytest.raises(ocr.OcrFalhou):
        ocr_tesseract.LEITOR.ler(b"x", "image/gif")


def test_tesseract_le_o_pdf_e_apaga_as_paginas(monkeypatch, tmp_path):
    (tmp_path / "pdfinfo").write_text("", encoding="ascii")                      # "instalado" ao lado do pdftoppm
    monkeypatch.setenv("JURIDICO_TESSERACT", "tesseract")
    monkeypatch.setenv("JURIDICO_PDFTOPPM", str(tmp_path / "pdftoppm"))
    pastas = []

    def falso(cmd, entrada=None):
        if cmd[0].endswith("pdfinfo"):
            return b"Title: x\nPages:          7\n"
        if cmd[0].endswith("pdftoppm"):
            raiz = Path(cmd[-1])
            pastas.append(raiz.parent)
            for n in (1, 2):
                (raiz.parent / f"pag-{n}.png").write_bytes(b"png")
            return b""
        return f"pagina {Path(cmd[1]).stem}\n".encode()

    monkeypatch.setattr(ocr_tesseract, "_rodar", falso)
    leitura = ocr_tesseract.LEITOR.ler(b"%PDF-1.4", "application/pdf", paginas=2)
    assert leitura.paginas == (("pagina pag-1",), ("pagina pag-2",)) and leitura.total_paginas == 7
    assert pastas and not pastas[0].exists()                                     # as páginas desenhadas somem


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="Tesseract não instalado (roda no Linux da integração)")
def test_tesseract_de_verdade_le_e_identifica_o_documento():
    leitura = ocr_tesseract.LEITOR.ler((FIXTURES / "ocr_rg_ficticio.png").read_bytes(), "image/png")
    assert idf.identificar(leitura.texto).codigo == "identidade"
    assert idf.numeros(leitura.texto)[0] == ["52998224725"]
    if shutil.which("pdftoppm"):
        from test_coleta import _pdf_com_texto
        pdf = _pdf_com_texto(["CERTIDAO DE CASAMENTO", "REGISTRO CIVIL DAS PESSOAS NATURAIS",
                              "REGIME DE BENS: COMUNHAO PARCIAL"])
        leitura = ocr_tesseract.LEITOR.ler(pdf, "application/pdf")
        assert leitura.total_paginas == 1 and idf.identificar(leitura.texto).codigo == "certidao_casamento"


# ------------------------------------------------------------------ banco
@SO_SQLITE
def test_banco_url_troca_o_banco_e_desliga_a_copia_local(monkeypatch, tmp_path):
    outro = tmp_path / "servidor" / "outro.db"
    outro.parent.mkdir()
    monkeypatch.setenv("JURIDICO_BANCO_URL", f"sqlite:///{outro.as_posix()}")
    s = montar_servicos(locais.Local(tmp_path / "local"))
    try:
        assert outro.exists() and not s.local.banco.exists()
        assert not copia_seguranca.aplica()
        with pytest.raises(copia_seguranca.CopiaNaoSeAplica):
            copia_seguranca.fazer(s.local)
    finally:
        s.banco.fechar()


def test_trava_de_numeracao_so_aceita_nome_de_tabela():
    b = Banco("sqlite:///:memory:")
    with b.engine.connect() as c:
        travar_para_numerar(c, "auditoria")                                     # no SQLite não faz nada
        with pytest.raises(ValueError):
            travar_para_numerar(c, "auditoria; DROP TABLE casos")
    b.fechar()


def test_auditoria_numera_sem_buraco_com_escritas_ao_mesmo_tempo(servicos):
    """No SQLite o BEGIN IMMEDIATE põe as escritas em fila; no PostgreSQL é a trava da sessão 10. Sem ela, duas
    transações liam o mesmo "último" e uma falhava (seq repetido) ou a cadeia quebrava."""
    antes = servicos.auditoria.verificar()["total"]
    erros = []

    def escrever(n):
        try:
            for i in range(10):
                with servicos.banco.transacao() as c:
                    servicos.auditoria.registrar(c, ator_tipo="sistema", ator_id=None, acao="teste.concorrencia",
                                                 detalhe={"fio": n, "i": i})
        except Exception as e:  # noqa: BLE001
            erros.append(repr(e))

    fios = [threading.Thread(target=escrever, args=(n,)) for n in range(6)]
    for f in fios:
        f.start()
    for f in fios:
        f.join()
    assert not erros
    v = servicos.auditoria.verificar()
    assert v["ok"] and v["total"] == antes + 60


@pytest.mark.skipif(not PG_URL, reason="só quando a suíte roda no PostgreSQL")
def test_esta_suite_roda_mesmo_no_postgresql(servicos):
    assert servicos.banco.engine.dialect.name == "postgresql"


def test_chave_mestra_nova_tem_32_bytes():
    assert len(base64.b64decode(cofre.nova_chave_mestra())) == 32
