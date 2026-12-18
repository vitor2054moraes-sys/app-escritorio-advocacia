"""Sessão 18: pedidos de bloqueio e de compartilhamento (LGPD art. 18, IV e VII) na tabela pedidos_titular.

Revisão: 0014
Anterior: 0013
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0014_pedidos_bloqueio_compartilhamento.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
