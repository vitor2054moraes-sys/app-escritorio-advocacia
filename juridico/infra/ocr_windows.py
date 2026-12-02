"""OCR do próprio Windows (Windows.Media.Ocr) — módulo 2 (coleta). Nada instalado além do Windows ("use o que já temos").

O arquivo vai em BASE64 pela entrada padrão do PowerShell que já vem no Windows (`recursos/ocr_windows.ps1`): nenhuma
cópia do documento em claro no disco. Imagem (JPEG/PNG, com a orientação EXIF da foto do celular) ou PDF (até
PAGINAS_MAX páginas, desenhadas pelo Windows.Data.Pdf). O resultado volta em JSON pela saída padrão.

Testado em 02/12/2026 (Windows 11, pt-BR): uma imagem de 1400×600 é lida em ~1 s.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path


def _system32() -> Path:
    """A pasta System32 pela API do Windows (GetSystemDirectoryW) — não pela variável de ambiente SystemRoot: quem
    mexesse no ambiente do app escolheria qual programa roda (achado do Semgrep, sessão 07)."""
    if os.name == "nt":
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        n = ctypes.windll.kernel32.GetSystemDirectoryW(buf, 260)
        if 0 < n < 260:
            return Path(buf.value)
    return Path(r"C:\Windows\System32")


POWERSHELL = _system32() / "WindowsPowerShell" / "v1.0" / "powershell.exe"
_IDIOMA = re.compile(r"^[a-z]{2,3}(-[A-Z]{2})?$")
SCRIPT = Path(__file__).resolve().parent.parent / "recursos" / "ocr_windows.ps1"
PAGINAS_MAX = 5
TEMPO_MAX_S = 120
TIPOS = {"image/jpeg": "imagem", "image/png": "imagem", "application/pdf": "pdf"}
_SEM_JANELA = getattr(subprocess, "CREATE_NO_WINDOW", 0)     # o app roda com pythonw: o PowerShell também sem janela


class OcrFalhou(RuntimeError):
    """O OCR não rodou (sem Windows, sem idioma, arquivo que o Windows não abre, demorou demais)."""


@dataclass(frozen=True)
class Leitura:
    paginas: tuple[tuple[str, ...], ...]     # linhas de cada página lida
    idioma: str
    total_paginas: int                       # do PDF inteiro (lê no máximo PAGINAS_MAX)

    @property
    def texto(self) -> str:
        return "\n\n".join("\n".join(p) for p in self.paginas)


def disponivel() -> bool:
    return os.name == "nt" and POWERSHELL.exists() and SCRIPT.exists()


def ler(dados: bytes, tipo_mime: str, idioma: str = "pt-BR", paginas: int = PAGINAS_MAX) -> Leitura:
    tipo = TIPOS.get(tipo_mime)
    if tipo is None:
        raise OcrFalhou(f"tipo de arquivo sem OCR: {tipo_mime}")
    if not disponivel():
        raise OcrFalhou("o OCR do Windows não está disponível neste computador")
    if not _IDIOMA.match(idioma or "") or not 1 <= int(paginas) <= 20:
        raise OcrFalhou("idioma ou número de páginas inválido")
    try:
        r = subprocess.run([str(POWERSHELL), "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                            "-File", str(SCRIPT), "-Tipo", tipo, "-Idioma", idioma, "-Paginas", str(int(paginas))],
                           input=base64.b64encode(dados), capture_output=True, timeout=TEMPO_MAX_S,
                           creationflags=_SEM_JANELA, check=False)
    except subprocess.TimeoutExpired as e:
        raise OcrFalhou(f"o OCR passou de {TEMPO_MAX_S} s") from e
    except OSError as e:
        raise OcrFalhou(f"o PowerShell não abriu: {e}") from e
    try:
        saida = json.loads(r.stdout.decode("utf-8-sig") or "{}")
    except ValueError as e:
        raise OcrFalhou("resposta do OCR ilegível") from e
    if not saida.get("ok"):
        raise OcrFalhou(str(saida.get("erro") or f"o OCR terminou com o código {r.returncode}")[:300])
    pags = tuple(tuple(str(x) for x in (p.get("linhas") or [])) for p in saida.get("paginas") or [])
    return Leitura(pags, str(saida.get("idioma") or idioma), int(saida.get("total_paginas") or len(pags)))
