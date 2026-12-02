"""Chaves do app (32 bytes aleatórios), guardadas cifradas pelo DPAPI do Windows na pasta local.

- `auditoria`: assina a cadeia de auditoria (HMAC) e a âncora do último registro.
- `dados`: HMAC de identificadores para busca sem guardar o valor em claro (e-mail nas tentativas de login, CPF/CNPJ).
Chave nova só nasce com BANCO NOVO. Banco com dados e chave faltando = o app não sobe ("restaure a pasta de chaves"):
gerar outra em silêncio faria a auditoria antiga parecer adulterada e mudaria todos os HMAC.
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from pathlib import Path

from . import cofre

NOMES = ("auditoria", "dados")


class ChaveAusente(RuntimeError):
    pass


def carregar(pasta: Path, nome: str, criar: bool = True) -> bytes:
    if nome not in NOMES:
        raise ValueError(f"chave desconhecida: {nome}")
    arq = pasta / f"{nome}.chave"
    if arq.exists():
        chave = cofre.abrir(arq.read_bytes())
        if len(chave) != 32:
            raise ValueError(f"chave {nome} corrompida")
        return chave
    if not criar:
        raise ChaveAusente(f"a chave '{nome}' sumiu de {pasta} mas o banco já tem dados: restaure a pasta de chaves do "
                           "backup (sem ela a auditoria antiga não confere)")
    pasta.mkdir(parents=True, exist_ok=True)
    chave = secrets.token_bytes(32)
    tmp = arq.with_suffix(".tmp")
    tmp.write_bytes(cofre.proteger(chave))
    tmp.replace(arq)
    return chave


def hmac_hex(chave: bytes, valor: str) -> str:
    return hmac.new(chave, valor.encode("utf-8"), hashlib.sha256).hexdigest()
