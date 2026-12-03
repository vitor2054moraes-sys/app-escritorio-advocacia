"""OCR com o Tesseract (sessão 10): a implementação para Linux, contêiner e nuvem (`ocr.py`).

- Imagem (JPEG/PNG): entra pela ENTRADA PADRÃO do `tesseract` (`tesseract stdin stdout`), sem arquivo em disco.
- PDF: o `pdftoppm` (poppler) desenha até PAGINAS_MAX páginas em PNG e o Tesseract lê cada uma. O `pdftoppm` precisa de
  arquivos: eles ficam numa pasta temporária PRIVADA (permissão só do dono), em `/dev/shm` (memória) quando existe, e
  somem logo depois da leitura. O `pdfinfo` conta as páginas do PDF inteiro.
- Os programas vêm do PATH ou de `JURIDICO_TESSERACT` / `JURIDICO_PDFTOPPM`; nada é montado com texto vindo de fora (o
  idioma passa por uma lista fechada).

Instalar (Debian/Ubuntu): `apt install tesseract-ocr tesseract-ocr-por poppler-utils`.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from .ocr import PAGINAS_MAX, TIPOS, Leitura, OcrFalhou

IDIOMAS = {"pt-BR": "por", "pt": "por", "en-US": "eng", "en": "eng", "es-ES": "spa", "es": "spa"}
TEMPO_MAX_S = 120
RESOLUCAO_PDF = 200


def _programa(nome: str, variavel: str) -> str | None:
    return os.environ.get(variavel) or shutil.which(nome)


def _rodar(cmd: list[str], entrada: bytes | None = None) -> bytes:
    try:
        r = subprocess.run(cmd, input=entrada, capture_output=True, timeout=TEMPO_MAX_S, check=False)
    except subprocess.TimeoutExpired as e:
        raise OcrFalhou(f"o OCR passou de {TEMPO_MAX_S} s") from e
    except OSError as e:
        raise OcrFalhou(f"{Path(cmd[0]).name} não abriu: {e}") from e
    if r.returncode != 0:
        erro = r.stderr.decode("utf-8", "replace").strip().splitlines()
        raise OcrFalhou(f"{Path(cmd[0]).name} falhou: {(erro[-1] if erro else r.returncode)}"[:300])
    return r.stdout


def _linhas(texto: bytes) -> tuple[str, ...]:
    return tuple(ln.strip() for ln in texto.decode("utf-8", "replace").splitlines() if ln.strip())


class LeitorTesseract:
    nome = "tesseract"

    def disponivel(self) -> bool:
        return _programa("tesseract", "JURIDICO_TESSERACT") is not None

    def ler(self, dados: bytes, tipo_mime: str, idioma: str = "pt-BR", paginas: int = PAGINAS_MAX) -> Leitura:
        tipo = TIPOS.get(tipo_mime)
        if tipo is None:
            raise OcrFalhou(f"tipo de arquivo sem OCR: {tipo_mime}")
        lingua = IDIOMAS.get(idioma)
        if lingua is None or not 1 <= int(paginas) <= 20:
            raise OcrFalhou("idioma ou número de páginas inválido")
        tess = _programa("tesseract", "JURIDICO_TESSERACT")
        if tess is None:
            raise OcrFalhou("o Tesseract não está instalado (apt install tesseract-ocr tesseract-ocr-por)")
        if tipo == "imagem":
            return Leitura((_linhas(_rodar([tess, "stdin", "stdout", "-l", lingua], dados)),), idioma, 1)
        return self._pdf(tess, dados, lingua, idioma, int(paginas))

    def _pdf(self, tess: str, dados: bytes, lingua: str, idioma: str, paginas: int) -> Leitura:
        desenhar = _programa("pdftoppm", "JURIDICO_PDFTOPPM")
        if desenhar is None:
            raise OcrFalhou("o pdftoppm não está instalado (apt install poppler-utils)")
        memoria = "/dev/shm" if Path("/dev/shm").is_dir() else None
        with tempfile.TemporaryDirectory(prefix="ocr-", dir=memoria) as pasta:   # mkdtemp: permissão 0700
            pdf = Path(pasta) / "doc.pdf"
            pdf.write_bytes(dados)
            total = self._total_paginas(desenhar, pdf)
            _rodar([desenhar, "-r", str(RESOLUCAO_PDF), "-png", "-f", "1", "-l", str(paginas), str(pdf),
                    str(Path(pasta) / "pag")])
            imagens = sorted(Path(pasta).glob("pag-*.png"), key=lambda p: int(re.findall(r"\d+", p.stem)[-1]))
            if not imagens:
                raise OcrFalhou("o PDF não tem páginas que dê para desenhar")
            lidas = tuple(_linhas(_rodar([tess, str(img), "stdout", "-l", lingua])) for img in imagens)
        return Leitura(lidas, idioma, max(total, len(lidas)))

    @staticmethod
    def _total_paginas(desenhar: str, pdf: Path) -> int:
        info = Path(desenhar).with_name("pdfinfo")
        if not info.exists() and not shutil.which("pdfinfo"):
            return 0
        try:
            saida = _rodar([str(info) if info.exists() else "pdfinfo", str(pdf)]).decode("utf-8", "replace")
        except OcrFalhou:
            return 0
        m = re.search(r"^Pages:\s+(\d+)", saida, re.M)
        return int(m.group(1)) if m else 0


LEITOR = LeitorTesseract()
