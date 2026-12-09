"""Sessão 15 (módulo 7): processos do caso no DataJud — monitoramentos e alertas refeitos.

Revisão: 0012
Anterior: 0011
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0012_processos.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
