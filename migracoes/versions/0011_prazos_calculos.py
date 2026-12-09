"""Sessão 13 (módulo 5): prazos e cálculos guardados no caso, feriados e séries do Banco Central.

Revisão: 0011
Anterior: 0010
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0011_prazos_calculos.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
