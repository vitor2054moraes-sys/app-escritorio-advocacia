"""OCR trocável (sessão 10): a coleta pede `ler(...)` e não sabe quem lê.

Implementações:
- **`windows`** (padrão no Windows): `Windows.Media.Ocr` pelo PowerShell que já vem no sistema (`ocr_windows.py`).
  Nenhuma cópia do documento em claro no disco.
- **`tesseract`** (padrão nos outros sistemas: Linux, contêiner, nuvem): o Tesseract (`apt install tesseract-ocr
  tesseract-ocr-por poppler-utils`), com o PDF desenhado pelo `pdftoppm` (`ocr_tesseract.py`).
- Um serviço gerenciado (Textract, Document AI…) entra como outra classe com os mesmos `nome`, `disponivel()` e `ler()`.

Escolha: `JURIDICO_OCR=windows|tesseract`; sem ela, `windows` no Windows e `tesseract` nos outros sistemas.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol

PAGINAS_MAX = 5
TIPOS = {"image/jpeg": "imagem", "image/png": "imagem", "application/pdf": "pdf"}


class OcrFalhou(RuntimeError):
    """O OCR não rodou (sem o programa, sem o idioma, arquivo que não abre, demorou demais)."""


@dataclass(frozen=True)
class Leitura:
    paginas: tuple[tuple[str, ...], ...]     # linhas de cada página lida
    idioma: str
    total_paginas: int                       # do PDF inteiro (lê no máximo PAGINAS_MAX)

    @property
    def texto(self) -> str:
        return "\n\n".join("\n".join(p) for p in self.paginas)


class LeitorOcr(Protocol):
    nome: str

    def disponivel(self) -> bool: ...

    def ler(self, dados: bytes, tipo_mime: str, idioma: str = "pt-BR", paginas: int = PAGINAS_MAX) -> Leitura: ...


def nome_padrao() -> str:
    escolhido = os.environ.get("JURIDICO_OCR", "").strip().lower()
    if escolhido and escolhido not in ("windows", "tesseract"):
        raise ValueError(f"JURIDICO_OCR desconhecido: {escolhido!r} (use windows ou tesseract)")
    return escolhido or ("windows" if os.name == "nt" else "tesseract")


def leitor(nome: str | None = None) -> LeitorOcr:
    nome = nome or nome_padrao()
    if nome == "windows":
        from . import ocr_windows
        return ocr_windows.LEITOR
    if nome == "tesseract":
        from . import ocr_tesseract
        return ocr_tesseract.LEITOR
    raise ValueError(f"OCR desconhecido: {nome}")


def disponivel() -> bool:
    return leitor().disponivel()


def ler(dados: bytes, tipo_mime: str, idioma: str = "pt-BR", paginas: int = PAGINAS_MAX) -> Leitura:
    """O OCR escolhido para este computador (a coleta chama isto)."""
    return leitor().ler(dados, tipo_mime, idioma, paginas)
