"""Configuração fixa (nada de segredo aqui: segredos ficam no `.env`, chaves no cofre da pasta local)."""
from __future__ import annotations

import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
NOME = "App de Advocacia"
VERSAO = "0.1.0"
HOST = "127.0.0.1"            # só este computador
PORTA = 8790

COOKIE_SESSAO = "jm_sessao"
CABECALHO_APP = "x-advocacia-app"      # pedidos que não são leitura precisam dele (anti-CSRF)
CABECALHO_CHAVE = "x-advocacia-chave"  # a chave de pedido da sessão, em todo pedido logado (cookie sozinho não basta)
SESSAO_INATIVIDADE_MIN = 30
SESSAO_MAX_HORAS = 12
LOGIN_MAX_FALHAS = 5
LOGIN_JANELA_MIN = 15


def banco_url() -> str | None:
    """Sessão 10: `JURIDICO_BANCO_URL` (ex.: postgresql+psycopg://usuario:senha@servidor/juridico) troca o SQLite local
    por outro banco; sem ela, o SQLite da pasta local. A senha do banco fica no ambiente/gerenciador de segredos."""
    return os.environ.get("JURIDICO_BANCO_URL") or None
