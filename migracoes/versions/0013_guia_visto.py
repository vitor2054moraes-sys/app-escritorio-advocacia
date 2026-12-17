"""Sessão 17: o guia de primeiro acesso marcado na conta (tabela guias_vistos).

Revisão: 0013
Anterior: 0012
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0013_guia_visto.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
