"""Banco: SQLite (o que temos neste computador) pelo SQLAlchemy Core, com migrações Alembic. PostgreSQL pela
`JURIDICO_BANCO_URL` (sessão 10): as mesmas migrações e a mesma suíte de testes rodam nele na integração contínua.

- `db/schema.sql` é a referência; a migração 0001 aplica uma cópia CONGELADA dele (`migracoes/versions/0001_inicial.sql`),
  e cada mudança futura vira uma migração nova (um teste confere que as migrações dão o mesmo banco que o schema.sql,
  regras e dados fixos inclusive).
- As tabelas são lidas do próprio banco (`MetaData.reflect`): nenhuma coluna é repetida em Python.
- SQLite: chaves estrangeiras LIGADAS em toda conexão e WAL. `transacao()` abre `BEGIN IMMEDIATE` (as escritas ficam
  em fila — a auditoria numera os registros em sequência); `leitura()` abre `BEGIN` comum e NÃO segura a trava de
  escrita (no WAL, quem lê não atrapalha quem escreve).
- `hide_parameters`: o texto de um erro do banco NUNCA traz os valores (e-mail, nome, hash) — vai para o log sem eles.
- `transacao().apos_commit(f)`: roda `f` só depois do commit (a âncora da auditoria usa isso).
"""
from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import MetaData, Table, create_engine, event
from sqlalchemy.engine import Connection, Engine

from ..config import RAIZ

MIGRACOES = RAIZ / "migracoes"
log = logging.getLogger(__name__)


def instrucoes(sql: str) -> list[str]:
    """Separa um arquivo SQL em instruções (tira comentários `--`; o schema não tem ';' dentro de texto)."""
    sem_comentario = "\n".join(re.sub(r"--.*$", "", linha) for linha in sql.splitlines())
    return [s.strip() for s in sem_comentario.split(";") if s.strip()]


def _sqlite(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _ao_conectar(dbapi, _registro):
        dbapi.isolation_level = None          # quem abre a transação é o evento "begin" abaixo
        cur = dbapi.cursor()
        cur.execute("PRAGMA foreign_keys = ON")
        cur.execute("PRAGMA busy_timeout = 15000")
        if not str(engine.url.database or "").startswith(":memory:"):
            cur.execute("PRAGMA journal_mode = WAL")
        cur.close()

    @event.listens_for(engine, "begin")
    def _ao_comecar(conn):
        conn.exec_driver_sql("BEGIN" if conn.get_execution_options().get("leitura") else "BEGIN IMMEDIATE")


def versoes_do_programa() -> list[str]:
    """As migrações que este programa conhece, da mais nova para a mais antiga."""
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRACOES))
    return [r.revision for r in ScriptDirectory.from_config(cfg).walk_revisions()]


class Banco:
    def __init__(self, url: str):
        self.url = url
        sqlite = url.startswith("sqlite")
        self.engine = create_engine(url, hide_parameters=True,
                                    connect_args={"check_same_thread": False} if sqlite else {})
        if sqlite:
            _sqlite(self.engine)
        self.meta = MetaData()

    @classmethod
    def em_arquivo(cls, caminho: Path) -> "Banco":
        caminho.parent.mkdir(parents=True, exist_ok=True)
        return cls(f"sqlite:///{caminho.as_posix()}")

    def migrar(self) -> None:
        cfg = Config()
        cfg.set_main_option("script_location", str(MIGRACOES))
        with self.engine.begin() as conn:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
        self.meta = MetaData()
        self.meta.reflect(bind=self.engine)

    def t(self, nome: str) -> Table:
        return self.meta.tables[nome]

    @contextmanager
    def transacao(self):
        """Tudo ou nada: o status, o histórico e a auditoria de uma mudança vão juntos.
        `conn.info["apos_commit"]` recebe funções que só rodam se o commit der certo."""
        with self.engine.connect() as conn:
            conn.info["apos_commit"] = []
            try:
                with conn.begin():
                    yield conn
                pendentes = list(conn.info["apos_commit"])
            finally:
                conn.info.pop("apos_commit", None)
        for f in pendentes:
            try:
                f()
            except Exception:  # noqa: BLE001 — o commit já aconteceu; a falha do gancho vai para o log
                log.exception("ação depois do commit falhou")

    @contextmanager
    def leitura(self):
        with self.engine.connect().execution_options(leitura=True) as conn:
            try:
                yield conn
            finally:
                conn.rollback()

    def fechar(self) -> None:
        self.engine.dispose()


def serializar_escrita(conn: Connection, tabela: str) -> None:
    """Antes de todo "confere e depois grava" que não pode correr em paralelo: o "último número" para gerar o próximo
    (auditoria, número do caso), o limite de tentativas de login e o "ainda não há administrador" do primeiro acesso.
    SQLite: nada a fazer — toda escrita já é `BEGIN IMMEDIATE`, uma de cada vez. PostgreSQL (sessão 10): as transações
    rodam em paralelo; `SHARE ROW EXCLUSIVE` conflita consigo mesmo, então quem confere espera a vez, e a leitura comum
    continua livre. Foi a suíte rodando no PostgreSQL que achou as duas corridas do login e do primeiro acesso."""
    if not re.fullmatch(r"[a-z_]+", tabela):          # o nome vai no SQL: só os nossos, nunca algo vindo de fora
        raise ValueError("nome de tabela inválido")
    if conn.dialect.name == "postgresql":
        conn.exec_driver_sql(f"LOCK TABLE {tabela} IN SHARE ROW EXCLUSIVE MODE")


def apos_commit(conn: Connection, f) -> None:
    """Agenda `f` para depois do commit da transação aberta por `Banco.transacao` (fora dela, roda na hora)."""
    lista = conn.info.get("apos_commit")
    if lista is None:
        f()
    else:
        lista.append(f)


__all__ = ["Banco", "Connection", "apos_commit", "instrucoes", "serializar_escrita"]
