"""Política de acesso: toda rota de /api declara quem pode usá-la — e o app NÃO SOBE se alguma não declarar.

    @rota.get("/x")
    def x(u: Usuario = Depends(exige("advogado", "assistente"))): ...

- `publica()`: sem login (saúde, estado, entrar, primeiro acesso).
- `exige(*papeis)`: sessão válida (o cookie E a chave de pedido no cabeçalho `X-Advocacia-Chave`) e um dos papéis
  (vazio = qualquer papel logado). Com a senha provisória ainda não trocada OU sem o segundo fator cadastrado, só
  passa o que tiver `com_pendencia=True` (trocar a senha, cadastrar o segundo fator, sair).
"""
from __future__ import annotations

from fastapi import HTTPException, Request
from fastapi.routing import APIRoute

from .. import config
from ..casos_de_uso.contas import Usuario


class Politica:
    def __init__(self, papeis: tuple[str, ...] = (), publica: bool = False, com_pendencia: bool = False):
        self.papeis = papeis
        self.publica = publica
        self.com_pendencia = com_pendencia

    def __call__(self, request: Request) -> Usuario | None:
        if self.publica:
            return None
        contas = request.app.state.servicos.contas
        u = contas.validar_sessao(request.cookies.get(config.COOKIE_SESSAO), request.headers.get(config.CABECALHO_CHAVE))
        if u is None:
            raise HTTPException(401, {"erro": "faça login para continuar", "codigo": "sem_sessao"})
        if u.trocar_senha and not self.com_pendencia:
            raise HTTPException(403, {"erro": "troque a senha provisória primeiro", "codigo": "trocar_senha"})
        if u.cadastrar_segundo_fator and not self.com_pendencia:
            raise HTTPException(403, {"erro": "cadastre a verificação em duas etapas primeiro",
                                      "codigo": "cadastrar_segundo_fator"})
        if self.papeis and u.papel not in self.papeis:
            raise HTTPException(403, {"erro": "seu papel não tem acesso a isto", "codigo": "papel"})
        request.state.usuario = u
        return u


def publica() -> Politica:
    return Politica(publica=True)


def exige(*papeis: str, com_pendencia: bool = False) -> Politica:
    return Politica(tuple(papeis), com_pendencia=com_pendencia)


def politica_da_rota(rota: APIRoute) -> Politica | None:
    pilha = list(rota.dependant.dependencies)
    while pilha:
        d = pilha.pop()
        if isinstance(d.call, Politica):
            return d.call
        pilha.extend(d.dependencies)
    return None


def rotas_api(app, roteadores) -> list[APIRoute]:
    """Todas as rotas de /api: as do app e as de cada roteador incluído. (Pelos roteadores, e não por `app.routes`:
    nesta versão do FastAPI o roteador incluído aparece como um bloco só, e olhar só o app deixaria a checagem vazia.)"""
    todas = [r for r in app.routes if isinstance(r, APIRoute)]
    for rt in roteadores:
        todas += [r for r in rt.routes if isinstance(r, APIRoute)]
    return [r for r in todas if r.path.startswith("/api")]


def conferir(app, roteadores) -> list[str]:
    """As rotas de /api SEM política declarada (deve ser vazio — `criar_app` recusa subir se não for)."""
    return [f"{sorted(r.methods)} {r.path}" for r in rotas_api(app, roteadores) if politica_da_rota(r) is None]
