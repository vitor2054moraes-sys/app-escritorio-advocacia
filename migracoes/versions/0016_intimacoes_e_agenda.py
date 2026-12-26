"""Sessão 27: intimações do DJEN, agenda de prazos (prazo cumprido) e o tipo novo na fila.

Revisão: 0016
Anterior: 0015
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0016_intimacoes_e_agenda.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
