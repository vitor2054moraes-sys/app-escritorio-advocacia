"""Senhas: hash com scrypt (memória alta, resistente a GPU) e política de senha.

- Hash: `scrypt$N$r$p$sal$hash` (base64). Parâmetros no próprio texto: dá para
  endurecer depois e re-hashear no próximo login (`precisa_rehash`).
  Padrão OWASP para scrypt: N=2^17, r=8, p=1 (~128 MiB, ~0,3 s por tentativa).
- Comparação em tempo constante (`hmac.compare_digest`).
- Política (NIST SP 800-63B): de 12 a 128 caracteres, sem regras de
  composição, recusa senhas comuns, repetidas ou com o nome/e-mail da pessoa. Sem troca
  periódica obrigatória (troca só com suspeita de comprometimento ou senha provisória).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import string
import threading
from functools import lru_cache
from pathlib import Path

N, R, P = 2 ** 17, 8, 1
# cada scrypt usa ~128 MiB: no máximo 4 ao mesmo tempo (muitos logins juntos não derrubam o app por falta de memória)
_SIMULTANEOS = threading.BoundedSemaphore(4)
TAMANHO = 32
MIN_SENHA, MAX_SENHA = 12, 128

# amostra das senhas mais vazadas (listas públicas) + variações comuns em português
COMUNS = {
    "123456789012", "1234567890123", "123456789123", "qwertyuiopas", "qwerty123456", "password1234",
    "password123!", "senha1234567", "senha123456!", "minhasenha123", "iloveyou1234", "admin1234567",
    "administrador", "abcdefghijkl", "abc123456789", "111111111111", "000000000000", "123123123123",
    "aaaaaaaaaaaa", "trocar123456", "mudar1234567", "bemvindo1234", "brasil123456", "flamengo1234",
    "corinthians1", "palmeiras123", "advocacia123", "juridico1234", "letmein12345", "welcome12345",
    "football1234", "monkey123456", "dragon123456", "sunshine1234", "princess1234", "trustno11234",
}


@lru_cache(maxsize=1)
def vazadas() -> frozenset[str]:
    """As 5000 senhas mais vazadas que cabem na política (SecLists, MIT) — ASVS 5.0, 6.2.4.
    Arquivo gerado por tools/gerar_senhas_comuns.py; sem ele, fica só a amostra COMUNS."""
    arq = Path(__file__).resolve().parent.parent / "dados" / "senhas_comuns.txt"
    if not arq.exists():
        return frozenset()
    return frozenset(x for x in arq.read_text(encoding="utf-8").splitlines() if x and not x.startswith("#"))


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode("ascii")


def gerar_hash(senha: str) -> str:
    sal = secrets.token_bytes(16)
    with _SIMULTANEOS:
        h = hashlib.scrypt(senha.encode("utf-8"), salt=sal, n=N, r=R, p=P, maxmem=256 * 1024 * 1024, dklen=TAMANHO)
    return f"scrypt${N}${R}${P}${_b64(sal)}${_b64(h)}"


def verificar(senha: str, guardado: str) -> bool:
    try:
        alg, n, r, p, sal, h = guardado.split("$")
        if alg != "scrypt":
            return False
        with _SIMULTANEOS:
            calc = hashlib.scrypt(senha.encode("utf-8"), salt=base64.b64decode(sal), n=int(n), r=int(r), p=int(p),
                                  maxmem=256 * 1024 * 1024, dklen=len(base64.b64decode(h)))
        return hmac.compare_digest(calc, base64.b64decode(h))
    except (ValueError, TypeError):
        return False


def precisa_rehash(guardado: str) -> bool:
    try:
        _alg, n, r, p, *_ = guardado.split("$")
        return (int(n), int(r), int(p)) != (N, R, P)
    except ValueError:
        return True


_FALSO: str | None = None


def hash_falso() -> str:
    """Para usuário inexistente: o login gasta o mesmo tempo (não revela quem tem conta)."""
    global _FALSO
    if _FALSO is None or precisa_rehash(_FALSO):
        _FALSO = gerar_hash(secrets.token_urlsafe(16))
    return _FALSO


def problemas(senha: str, email: str = "", nome: str = "") -> list[str]:
    """Lista vazia = senha aceita."""
    erros = []
    if len(senha) < MIN_SENHA:
        erros.append(f"use pelo menos {MIN_SENHA} caracteres (uma frase curta funciona bem)")
    if len(senha) > MAX_SENHA:
        erros.append(f"use no máximo {MAX_SENHA} caracteres")
    baixa = senha.lower()
    if baixa in COMUNS or baixa in vazadas() or len(set(baixa)) <= 2:
        erros.append("essa senha é comum ou repetitiva demais")
    partes = [email.split("@")[0].lower()] + [x.lower() for x in nome.split() if len(x) >= 4]
    if any(len(x) >= 4 and x in baixa for x in partes):
        erros.append("não use o seu nome ou e-mail na senha")
    return erros


def senha_provisoria() -> str:
    """16 caracteres aleatórios, legíveis (sem 0/O/1/l). Mostrada uma vez; troca obrigatória no 1º login."""
    alfabeto = "".join(c for c in string.ascii_letters + string.digits if c not in "0O1lI")
    return "-".join("".join(secrets.choice(alfabeto) for _ in range(4)) for _ in range(4))
