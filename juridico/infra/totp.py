"""Segundo fator: código de 6 dígitos que muda a cada 30 s (TOTP, RFC 6238) — Google/Microsoft Authenticator, Authy,
2FAS, Aegis etc. Adaptado do outro projeto do usuário (mesma RFC; nenhum código compartilhado em tempo de execução).

- Semente de 160 bits do gerador seguro (`secrets`), guardada CIFRADA (DPAPI) no banco.          (ASVS 5.0 6.5.3)
- Tolerância de ±1 passo (relógio do celular adiantado/atrasado); o passo aceito fica gravado e nenhum código igual ou
  anterior vale de novo — o código é de USO ÚNICO.                                                   (ASVS 6.5.1)
- A hora é a do servidor (`relogio`), nunca a que o navegador manda.                                 (ASVS 6.5.8)
- Códigos de recuperação: 10 por conta, 120 bits cada (24 letras/números em 6 grupos), de uso único. Com 120 bits
  (≥ 112) basta um HMAC com a chave de dados para guardar; o código em claro aparece UMA vez.          (ASVS 6.5.2)
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import io
import re
import secrets
import struct
from urllib.parse import quote

PASSO = 30
DIGITOS = 6
EMISSOR = "App de Advocacia"
CODIGOS_RECUPERACAO = 10
_ALFABETO_REC = "abcdefghijklmnopqrstuvwxyz234567"    # base32 minúsculo: 5 bits por caractere, 24 × 5 = 120 bits


def novo_segredo() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _chave(segredo: str) -> bytes:
    return base64.b32decode(segredo + "=" * (-len(segredo) % 8), casefold=True)


def passo_de(instante: float) -> int:
    return int(instante // PASSO)


def codigo(segredo: str, passo: int) -> str:
    h = hmac.new(_chave(segredo), struct.pack(">Q", passo), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    n = (struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 10 ** DIGITOS
    return f"{n:0{DIGITOS}d}"


def parece_totp(informado: str) -> bool:
    return bool(re.fullmatch(r"[0-9]{6}", re.sub(r"\s", "", informado or "")))   # [0-9]: \d aceita dígito árabe


def verificar(segredo: str, informado: str, instante: float, ultimo_passo: int | None = None) -> int | None:
    """Devolve o passo aceito (gravar como `ultimo_passo`) ou None. Confere os 3 passos sempre (tempo igual)."""
    informado = re.sub(r"\s", "", informado or "")
    if not re.fullmatch(r"[0-9]{6}", informado):      # só ASCII (o compare_digest recusa texto não ASCII)
        return None
    atual = passo_de(instante)
    aceito = None
    for passo in (atual - 1, atual, atual + 1):
        bate = hmac.compare_digest(codigo(segredo, passo), informado)
        if bate and (ultimo_passo is None or passo > ultimo_passo) and aceito is None:
            aceito = passo
    return aceito


def uri(segredo: str, conta: str) -> str:
    """otpauth:// para o aplicativo. `conta` é só um rótulo na tela do celular (não usamos o e-mail aqui)."""
    rotulo = quote(f"{EMISSOR}:{conta}")
    return f"otpauth://totp/{rotulo}?secret={segredo}&issuer={quote(EMISSOR)}&algorithm=SHA1&digits={DIGITOS}&period={PASSO}"


def qr_svg_data_uri(texto: str) -> str:
    """QR code do `uri` como imagem SVG embutida (data:), sem nada externo — a CSP só aceita imagem própria ou data:."""
    import segno   # requirements.txt (Python puro, sem dependências)
    buf = io.BytesIO()
    segno.make(texto, error="m").save(buf, kind="svg", scale=5, border=2, xmldecl=False, svgns=True)
    return "data:image/svg+xml;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


# ---------------------------------------------------------------- códigos de recuperação
def novo_codigo_recuperacao() -> str:
    c = "".join(secrets.choice(_ALFABETO_REC) for _ in range(24))
    return "-".join(c[i:i + 4] for i in range(0, 24, 4))


def normalizar_recuperacao(informado: str) -> str | None:
    c = re.sub(r"[\s\-]", "", (informado or "").lower())
    return c if re.fullmatch(f"[{_ALFABETO_REC}]{{24}}", c) else None
