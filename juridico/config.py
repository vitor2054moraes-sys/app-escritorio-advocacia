"""Configuração fixa (nada de segredo aqui: segredos ficam no `.env`, chaves no cofre da pasta local)."""
from __future__ import annotations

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
