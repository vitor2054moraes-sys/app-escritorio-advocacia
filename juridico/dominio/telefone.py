"""Telefone digitado à mão → o número no formato do link do WhatsApp (só dígitos, com o código do país). Puro."""
from __future__ import annotations

import re


def para_whatsapp(texto: str | None) -> str | None:
    """"(43) 99999-8888" → "5543999998888". None = não dá para saber o número (falta o DDD, dígito a mais…).
    Número de fora do Brasil só com o "+" e o código do país, senão a conta adivinharia."""
    bruto = (texto or "").strip()
    d = re.sub(r"\D", "", bruto)
    if bruto.startswith("+") and not d.startswith("55"):
        return d if 8 <= len(d) <= 15 else None
    if len(d) in (12, 13) and d.startswith("55"):
        d = d[2:]
    elif len(d) in (11, 12) and d.startswith("0"):                # "0 43 99999-8888"
        d = d[1:]
    if len(d) not in (10, 11) or d[0] == "0" or d[1] == "0" or (len(d) == 11 and d[2] != "9"):
        return None
    return "55" + d
