"""Gera `juridico/dados/senhas_comuns.txt`: as senhas mais vazadas que CABEM na nossa política (12 a 128 caracteres),
para recusar no cadastro e na troca (OWASP ASVS 5.0, 6.2.4: conferir contra pelo menos as 3000 mais usadas que
obedecem à política).

Fonte: SecLists (github.com/danielmiessler/SecLists, licença MIT), baixado só para leitura em `repos/seguranca/seclists`
(fora do git): `Pwdb_top-1000000.txt` (ordenado por frequência), `100k-most-used-passwords-NCSC.txt` e a lista em
português. O arquivo gerado tem só as senhas (minúsculas, sem repetição), na ordem de frequência.

    py -3.12 tools/gerar_senhas_comuns.py
"""
from __future__ import annotations

import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
BASE = RAIZ / "repos" / "seguranca" / "seclists" / "Passwords" / "Common-Credentials"
FONTES = ("Pwdb_top-1000000.txt", "100k-most-used-passwords-NCSC.txt",
          "Language-Specific/Portugese_Pwdb_common-password-list-top-150.txt")
DESTINO = RAIZ / "juridico" / "dados" / "senhas_comuns.txt"
QUANTAS = 5000
MIN, MAX = 12, 128


def gerar() -> int:
    vistas: dict[str, None] = {}
    for nome in FONTES:
        for linha in (BASE / nome).read_text(encoding="utf-8", errors="ignore").splitlines():
            s = linha.strip().lower()
            # fora: o que parece e-mail ou CPF/CNPJ (a guarda de privacidade do git recusaria, com razão)
            if "@" in s or re.fullmatch(r"\d{11}|\d{14}", s):
                continue
            if MIN <= len(s) <= MAX and s not in vistas:
                vistas[s] = None
            if len(vistas) >= QUANTAS:
                break
        if len(vistas) >= QUANTAS:
            break
    DESTINO.parent.mkdir(parents=True, exist_ok=True)
    cab = ["# Senhas mais vazadas com 12+ caracteres — gerado por tools/gerar_senhas_comuns.py",
           "# Fonte: SecLists (github.com/danielmiessler/SecLists), licença MIT, Copyright (c) 2018 Daniel Miessler"]
    DESTINO.write_text("\n".join(cab + list(vistas)) + "\n", encoding="utf-8")
    return len(vistas)


if __name__ == "__main__":
    print(f"{gerar()} senhas em {DESTINO}")
