"""Sessão 08: a lista do que é exemplo de demonstração no site real (para apagar depois).

Revisão: 0008
Anterior: 0007
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0008_dados_exemplo.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
