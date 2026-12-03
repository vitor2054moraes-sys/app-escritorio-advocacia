"""Sessão 10 (módulo 3): o motivo de cada afirmação da IA ficar pendente (escrito pelo verificador de fontes).

Revisão: 0009
Anterior: 0008
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0009_motivo_pendencia.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
