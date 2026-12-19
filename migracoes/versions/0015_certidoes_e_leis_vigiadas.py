"""Sessão 19: módulo 7 parte 2 — certidões do caso e as leis citadas vigiadas (e os alertas que apontam para elas).

Revisão: 0015
Anterior: 0014
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0015_certidoes_e_leis_vigiadas.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
