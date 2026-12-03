"""Sessão 11 (módulo 4): quem conferiu cada fonte e a mensagem enviada ao cliente (cifrada).

Revisão: 0010
Anterior: 0009
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0010_revisao.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
