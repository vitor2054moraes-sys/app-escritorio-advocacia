"""Cadastro do cliente confirmado pelo e-mail e contador de falhas seguidas do segundo fator.

Revisão: 0004
Anterior: 0003
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0004_confirmacao_e_falhas.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
