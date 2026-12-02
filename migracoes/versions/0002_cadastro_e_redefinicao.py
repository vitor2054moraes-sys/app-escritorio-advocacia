"""Cadastro do cliente (busca pelo HMAC do e-mail) e pedidos de redefinição de senha.

Revisão: 0002
Anterior: 0001
"""
from pathlib import Path

from alembic import op

from juridico.infra.banco import instrucoes

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    sql = (Path(__file__).with_name("0002_cadastro_e_redefinicao.sql")).read_text(encoding="utf-8")
    bind = op.get_bind()
    for instrucao in instrucoes(sql):
        bind.exec_driver_sql(instrucao)


def downgrade() -> None:
    raise NotImplementedError("sem volta: restaure o backup")
