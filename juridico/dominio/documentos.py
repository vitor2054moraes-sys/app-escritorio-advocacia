"""CPF e CNPJ — puro. Validação LOCAL pelos dígitos verificadores (nada é consultado fora; regra 13).

`normalizar` tira pontos, traços e barras. CPF com todos os dígitos iguais (111.111.111-11) é inválido mesmo com o
dígito "certo". Não confere se o documento EXISTE na Receita — só se é bem formado.
"""
from __future__ import annotations

import re


def normalizar(texto: str) -> str:
    return re.sub(r"[.\-/\s]", "", texto or "")


def _dv(numeros: str, pesos: list[int]) -> int:
    resto = sum(int(n) * p for n, p in zip(numeros, pesos)) % 11
    return 0 if resto < 2 else 11 - resto


def cpf_valido(texto: str) -> bool:
    c = normalizar(texto)
    if not re.fullmatch(r"[0-9]{11}", c) or len(set(c)) == 1:      # [0-9]: \d aceitaria dígito árabe (outro HMAC)
        return False
    d1 = _dv(c[:9], list(range(10, 1, -1)))
    d2 = _dv(c[:9] + str(d1), list(range(11, 1, -1)))
    return c[9:] == f"{d1}{d2}"


def cnpj_valido(texto: str) -> bool:
    c = normalizar(texto)
    if not re.fullmatch(r"[0-9]{14}", c) or len(set(c)) == 1:
        return False
    p1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    d1 = _dv(c[:12], p1)
    d2 = _dv(c[:12] + str(d1), [6] + p1)
    return c[12:] == f"{d1}{d2}"


def validar(tipo: str, texto: str) -> str:
    """Devolve o documento só com dígitos, ou ValueError com a mensagem para a tela."""
    c = normalizar(texto)
    if tipo == "pf":
        if not cpf_valido(c):
            raise ValueError("CPF inválido (confira os números)")
    elif tipo == "pj":
        if not cnpj_valido(c):
            raise ValueError("CNPJ inválido (confira os números)")
    else:
        raise ValueError("tipo deve ser 'pf' (pessoa física) ou 'pj' (empresa)")
    return c
