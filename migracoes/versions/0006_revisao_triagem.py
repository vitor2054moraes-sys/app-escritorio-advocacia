"""Revisão do módulo 1: motivo da área, conferência do relato pseudonimizado e nomes não achados.

Revisão: 0006
Anterior: 0005
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0006_revisao_triagem.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
