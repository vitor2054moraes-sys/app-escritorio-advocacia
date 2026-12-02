"""Triagem (módulo 1): resultado do classificador e o selo "identidade conferida" do cliente.

Revisão: 0005
Anterior: 0004
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0005_triagem.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
