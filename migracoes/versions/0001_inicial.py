"""Esquema inicial: aplica a cópia congelada do db/schema.sql (rascunho 2026-11-27, sessão 03).

Revisão: 0001
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0001_inicial.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
