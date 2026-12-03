r"""Onde os dados LOCAIS deste computador ficam: %LOCALAPPDATA%\AppAdvocacia — fora do OneDrive e do git.

Nada de cliente (banco, documentos, chaves, logs) fica na pasta do projeto. Os testes criam um `Local` numa pasta
temporária.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path



@dataclass(frozen=True)
class Local:
    raiz: Path

    @property
    def banco(self) -> Path:
        return self.raiz / "banco" / "juridico.db"

    @property
    def chaves(self) -> Path:
        return self.raiz / "chaves"

    @property
    def arquivos(self) -> Path:
        return self.raiz / "arquivos"

    @property
    def logs(self) -> Path:
        return self.raiz / "logs"

    @property
    def ancora_auditoria(self) -> Path:
        return self.chaves / "auditoria.ancora"

    @property
    def primeiro_acesso(self) -> Path:
        return self.raiz / "primeiro-acesso.txt"

    def criar(self) -> "Local":
        for p in (self.banco.parent, self.chaves, self.arquivos, self.logs):
            p.mkdir(parents=True, exist_ok=True)
        return self


def padrao() -> Local:
    """Windows: %LOCALAPPDATA%. Sessão 10: `JURIDICO_PASTA_DADOS` (o volume do contêiner/servidor) vale em qualquer
    sistema; no Linux sem ela, `$XDG_DATA_HOME` ou `~/.local/share`."""
    pasta = os.environ.get("JURIDICO_PASTA_DADOS")
    if pasta:
        return Local(Path(pasta))
    base = os.environ.get("LOCALAPPDATA")
    if not base and os.name != "nt":
        base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    if not base:
        raise RuntimeError("LOCALAPPDATA não definido: os dados do app não podem ir para a pasta do projeto (OneDrive). "
                           "Rode o app na sessão normal do Windows.")
    return Local(Path(base) / "AppAdvocacia")
