r"""Cópia de segurança LOCAL (sessão 08 — achado da revisão: o site real não tinha cópia nenhuma).

O que vai numa cópia (pasta datada em `%LOCALAPPDATA%\AppAdvocacia\copias\AAAA-MM-DD_HHMMSS`):
- o banco, pela API de backup do próprio SQLite (consistente com o site no ar: não é copiar o arquivo no meio de uma
  gravação) e conferido com `PRAGMA integrity_check`;
- os arquivos cifrados dos documentos (`arquivos/*.cofre` e os antigos `*.dpapi`), as chaves (`chaves/*.chave`, cifradas
  pelo cofre) e a âncora
  da auditoria;
- um `copia.json` com a data, o tamanho, a versão do banco e o resultado da conferência.
Guarda as COPIAS_MAX mais novas. Roda ao subir o site e a cada INTERVALO_H horas (linha de execução de fundo).

LIMITE (importante): as chaves e os dados cifrados usam o DPAPI do Windows — a cópia só abre NESTE computador, com ESTA
conta do Windows. Ela protege contra arquivo corrompido, apagado por engano ou atualização que deu errado; não contra
perder o computador. Para isso é preciso uma chave de recuperação fora do DPAPI (decisão do usuário, ver o bilhete).

Restaurar (à mão, com o site FECHADO): copiar `juridico.db` para `banco\`, os `.chave` para `chaves\`, a âncora para
`chaves\` e os `.cofre`/`.dpapi` para `arquivos\`.

PostgreSQL (`JURIDICO_BANCO_URL`, sessão 10): o banco NÃO fica na pasta local, então esta cópia não se aplica; o backup
é o do servidor (pg_dump agendado ou o backup gerenciado da nuvem). `fazer` recusa com `CopiaNaoSeAplica`.
"""
from __future__ import annotations

import json
import logging
import shutil
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from .. import config, locais

COPIAS_MAX = 14
INTERVALO_H = 24
log = logging.getLogger("juridico")


def pasta(local: locais.Local) -> Path:
    return local.raiz / "copias"


def listar(local: locais.Local) -> list[Path]:
    p = pasta(local)
    return sorted((x for x in p.iterdir() if x.is_dir() and (x / "copia.json").exists()), reverse=True) if p.exists() else []


def ultima(local: locais.Local) -> dict | None:
    for x in listar(local):
        try:
            return {**json.loads((x / "copia.json").read_text(encoding="utf-8")), "pasta": x.name}
        except (OSError, ValueError):
            continue
    return None


class CopiaNaoSeAplica(RuntimeError):
    """O banco não é o SQLite da pasta local (PostgreSQL): o backup é o do servidor."""


def aplica() -> bool:
    return config.banco_url() is None


def fazer(local: locais.Local, agora: datetime | None = None) -> Path:
    if not aplica():
        raise CopiaNaoSeAplica("com PostgreSQL o backup é o do servidor (pg_dump agendado ou o backup gerenciado)")
    agora = agora or datetime.now(timezone.utc)
    nome = agora.astimezone().strftime("%Y-%m-%d_%H%M%S")
    base = pasta(local)
    base.mkdir(parents=True, exist_ok=True)
    tmp = base / f".{nome}.parcial"
    shutil.rmtree(tmp, ignore_errors=True)
    tmp.mkdir()
    try:
        origem = sqlite3.connect(local.banco)
        destino = sqlite3.connect(tmp / "juridico.db")
        try:
            origem.backup(destino)
            integridade = destino.execute("PRAGMA integrity_check").fetchone()[0]
            versao = destino.execute("SELECT version_num FROM alembic_version").fetchone()[0]
        finally:
            destino.close()
            origem.close()
        if integridade != "ok":
            raise RuntimeError(f"a cópia do banco não passou na conferência: {integridade}")
        arquivos = 0
        if local.arquivos.exists():
            (tmp / "arquivos").mkdir()
            for a in [*local.arquivos.glob("*.cofre"), *local.arquivos.glob("*.dpapi")]:
                shutil.copy2(a, tmp / "arquivos" / a.name)
                arquivos += 1
        (tmp / "chaves").mkdir()
        for a in local.chaves.glob("*"):
            if a.is_file() and not a.name.endswith(".tmp"):
                shutil.copy2(a, tmp / "chaves" / a.name)
        (tmp / "copia.json").write_text(json.dumps({
            "criada_em": agora.isoformat(timespec="seconds"), "versao_banco": versao, "integridade": integridade,
            "banco_bytes": (tmp / "juridico.db").stat().st_size, "arquivos": arquivos}, ensure_ascii=False), encoding="utf-8")
        final = base / nome
        if final.exists():
            shutil.rmtree(final)
        tmp.rename(final)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    for velha in listar(local)[COPIAS_MAX:]:
        shutil.rmtree(velha, ignore_errors=True)
    return final


def precisa(local: locais.Local, agora: datetime | None = None) -> bool:
    u = ultima(local)
    if u is None:
        return True
    agora = agora or datetime.now(timezone.utc)
    return (agora - datetime.fromisoformat(u["criada_em"])).total_seconds() >= INTERVALO_H * 3600


class Agendador:
    """Linha de execução de fundo: confere a cada hora; faz a cópia quando a última tem mais de INTERVALO_H horas."""

    def __init__(self, local: locais.Local):
        self.local = local
        self.parar = threading.Event()
        self.thread: threading.Thread | None = None

    def _laco(self) -> None:
        while not self.parar.is_set():
            try:
                if precisa(self.local):
                    log.info("cópia de segurança feita em %s", fazer(self.local).name)
            except Exception:   # noqa: BLE001 — falhar a cópia não derruba o site; fica no registro
                log.exception("a cópia de segurança falhou")
            self.parar.wait(3600)

    def iniciar(self) -> None:
        if not aplica():
            log.info("cópia de segurança local desligada: o banco é externo (backup do servidor)")
            return
        if self.thread is None or not self.thread.is_alive():
            self.thread = threading.Thread(target=self._laco, name="copia-seguranca", daemon=True)
            self.thread.start()
