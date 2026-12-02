"""Módulo 2: coleta de documentos por foto (OCR do Windows) e serviços por área no painel do cliente.

Revisão: 0007
Anterior: 0006
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0007_coleta_servicos.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
