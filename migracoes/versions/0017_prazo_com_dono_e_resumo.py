"""Sessão 29: o prazo com responsável e data interna, e o resumo da manhã por e-mail.

Revisão: 0017
Anterior: 0016
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0017_prazo_com_dono_e_resumo.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
