"""Segundo fator (TOTP e códigos de recuperação), desafio do login em duas etapas e texto do pedido do titular.

Revisão: 0003
Anterior: 0002
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0003_segundo_fator_e_lgpd.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
