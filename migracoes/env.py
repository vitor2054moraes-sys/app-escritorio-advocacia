"""Ambiente do Alembic: sempre recebe a conexão aberta pelo app (juridico/infra/banco.py → Banco.migrar)."""
from alembic import context

conn = context.config.attributes["connection"]
context.configure(connection=conn, target_metadata=None, render_as_batch=True)
with context.begin_transaction():
    context.run_migrations()
