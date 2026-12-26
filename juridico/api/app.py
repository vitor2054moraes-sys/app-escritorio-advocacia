"""Aplicação FastAPI.

    python -m juridico app        # http://127.0.0.1:8790

Segurança (app local, dados sob sigilo profissional):
- escuta só em 127.0.0.1 e só aceita ser chamado como 127.0.0.1/localhost (bloqueia DNS rebinding);
- pedido vindo de outro site é recusado (`Sec-Fetch-Site`), e o que não é leitura exige o cabeçalho do app
  (anti-CSRF); sem CORS: nenhuma outra origem lê as respostas;
- cabeçalhos de segurança e CSP sem fontes externas; `/api` nunca vai para cache;
- erro interno vai para o log, não para a tela; erro de validação não devolve o que foi enviado (pode ser uma senha);
- toda rota de /api tem política declarada, senão o app não sobe (`politica.conferir`).
"""
from __future__ import annotations

import logging
import mimetypes
from dataclasses import dataclass

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .. import config, locais
from ..casos_de_uso import areas as uc_areas
from ..casos_de_uso.agenda import Agenda
from ..casos_de_uso.analise import Analise
from ..casos_de_uso.calculos import Calculos
from ..infra.fila import Fila
from ..infra.fontes_publicas import FontesPublicas
from ..casos_de_uso.casos import Casos, CasoNaoEncontrado
from ..casos_de_uso.coleta import Coleta
from ..casos_de_uso.exemplos import Exemplos
from ..casos_de_uso.intimacoes import Intimacoes
from ..casos_de_uso.contas import Contas, ErroConta
from ..casos_de_uso.contato import Contato
from ..casos_de_uso.painel import Painel
from ..casos_de_uso.privacidade import Privacidade
from ..casos_de_uso.processos import Processos
from ..casos_de_uso.monitoramento import Certidoes, LeisVigiadas
from ..casos_de_uso.resumo import Resumo
from ..casos_de_uso.revisao import Revisao
from ..casos_de_uso.triagem import Triagem
from ..dominio.fluxo import ErroFluxo
from ..infra import chaves, copia_seguranca, datajud, djen, ia, leis, mensagens
from ..infra.auditoria import Auditoria
from ..infra.banco import Banco
from . import politica, rotas

log = logging.getLogger("juridico")
ROTEADORES = (rotas.api,)
LEITURA = ("GET", "HEAD", "OPTIONS")
ORIGEM_OK = ("same-origin", "none")
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "font-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
       "object-src 'none'")
CABECALHOS = {
    "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
    # câmera SÓ para a própria página (sessão 07: o cliente fotografa os documentos); o resto continua desligado
    "Permissions-Policy": "camera=(self), microphone=(), geolocation=(), payment=(), usb=()",
    "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Resource-Policy": "same-origin",
    "Content-Security-Policy": CSP,
}


@dataclass
class Servicos:
    local: locais.Local
    banco: Banco
    auditoria: Auditoria
    contas: Contas
    casos: Casos
    privacidade: Privacidade
    triagem: Triagem
    coleta: Coleta
    exemplos: Exemplos
    analise: Analise
    revisao: Revisao
    fila: Fila
    calculos: Calculos
    processos: Processos
    certidoes: Certidoes
    leis_vigiadas: LeisVigiadas
    intimacoes: Intimacoes
    agenda: Agenda
    resumo: Resumo
    contato: Contato
    painel: Painel


def _banco_novo(banco: Banco) -> bool:
    from sqlalchemy import func, select
    with banco.leitura() as c:
        return not any(c.execute(select(func.count()).select_from(banco.t(t))).scalar() for t in ("usuarios", "auditoria"))


def montar_servicos(local: locais.Local | None = None, modelo_ia="escolher", mcp_leis="escolher",
                    consulta_datajud="escolher", consulta_djen="escolher") -> Servicos:
    """`modelo_ia`: "escolher" (pela chave/ambiente: `infra/ia.escolher`), None (desligada) ou um modelo pronto
    (a demonstração passa as respostas gravadas; os testes, um falso). `mcp_leis` (sessão 14): "escolher"
    (`JURIDICO_LEIS` e o `uvx`: `infra/leis.Leis.do_ambiente`), None (desligado) ou um adaptador pronto.
    `consulta_datajud` (sessão 15): "escolher" (`JURIDICO_DATAJUD` e a chave do `.env`: `infra/datajud.escolher`),
    None (desligado) ou um adaptador pronto (a demonstração passa o gravado, com dados fictícios). `consulta_djen`
    (sessão 27): "escolher" (`JURIDICO_DJEN`: `infra/djen.escolher`), None (desligado) ou um adaptador pronto."""
    local = (local or locais.padrao()).criar()
    url = config.banco_url()
    if not url:
        copia_seguranca.antes_de_atualizar(local)      # sessão 29: a migração não tem volta sem uma cópia
    banco = Banco(url) if url else Banco.em_arquivo(local.banco)
    banco.migrar()
    uc_areas.sincronizar(banco)
    novo = _banco_novo(banco)      # chave nova só com banco novo (senão: "restaure a pasta de chaves")
    auditoria = Auditoria(banco, chaves.carregar(local.chaves, "auditoria", criar=novo), local.ancora_auditoria)
    entregador = mensagens.entregador(local.raiz)
    contas = Contas(banco, auditoria, local, chaves.carregar(local.chaves, "dados", criar=novo), entregador)
    contas.garantir_codigo_primeiro_acesso()
    casos = Casos(banco, auditoria)
    privacidade = Privacidade(banco, auditoria, contas)
    triagem = Triagem(banco, auditoria, casos, privacidade)
    coleta = Coleta(banco, auditoria, casos, contas, privacidade, local.arquivos, triagem.catalogo)
    exemplos = Exemplos(banco, auditoria, contas, casos, triagem, coleta, local)
    modelo = ia.escolher(local.raiz) if modelo_ia == "escolher" else modelo_ia
    fila = Fila(banco)     # sessão 13: a chamada da IA roda em segundo plano (o servidor liga o trabalhador)
    conferencia_leis = leis.Leis.do_ambiente() if mcp_leis == "escolher" else mcp_leis
    analise = Analise(banco, auditoria, casos, privacidade, modelo, fila, conferencia_leis)
    revisao = Revisao(banco, auditoria, casos, contas, triagem.catalogo, analise.schema, analise.fontes)
    calculos = Calculos(banco, auditoria, casos, FontesPublicas(banco))   # sessão 13: módulo 5 (prazos e cálculos)
    dj = datajud.escolher(local.raiz) if consulta_datajud == "escolher" else consulta_datajud
    processos = Processos(banco, auditoria, casos, fila, dj)              # sessão 15: módulo 7 (DataJud)
    # sessão 19: módulo 7 parte 2 (certidões e as leis citadas vigiadas)
    certidoes = Certidoes(banco, auditoria, casos, contas, fila, analise.fontes)
    leis_vigiadas = LeisVigiadas(banco, auditoria, casos, contas, fila, analise.fontes, conferencia_leis)
    # sessão 27: as intimações do DJEN (só a OAB que o próprio advogado ligar) e a agenda de todos os prazos
    intimacoes = Intimacoes(banco, auditoria, casos, contas, calculos, fila,
                            djen.escolher() if consulta_djen == "escolher" else consulta_djen)
    agenda = Agenda(banco, auditoria, casos, calculos)
    resumo = Resumo(banco, auditoria, contas, agenda, intimacoes, entregador, fila)   # sessão 29: a manhã de quem ligar
    return Servicos(local, banco, auditoria, contas, casos, privacidade, triagem, coleta, exemplos, analise, revisao,
                    fila, calculos, processos, certidoes, leis_vigiadas, intimacoes, agenda, resumo,
                    Contato(banco, casos), Painel(banco, agenda))     # sessão 30


# telemetria do FastAPI DESLIGADA de forma explícita (hoje não exportaria nada — só o opentelemetry-api está instalado —,
# mas com um SDK e as variáveis OTEL_* passaria a mandar mensagens e pilhas de erro para fora)
SEM_TELEMETRIA = {"tracing": False, "metrics": False, "logs": False, "operation_spans": False, "auto_configure": False}


def criar_app(servicos: Servicos | None = None, hosts_extra: tuple[str, ...] = (),
              url_publica: str | None = None) -> FastAPI:
    app = FastAPI(title=config.NOME, version=config.VERSAO, docs_url=None, redoc_url=None, openapi_url=None,
                  telemetry=SEM_TELEMETRIA)
    app.state.servicos = servicos or montar_servicos()
    # o endereço dos links nas mensagens (esqueci a senha, cadastro): FIXO, nunca tirado do cabeçalho Host
    app.state.url_publica = url_publica or f"http://{config.HOST}:{config.PORTA}"
    # `hosts_extra`: só os testes passam "testserver" (o host do TestClient)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", *hosts_extra])

    @app.middleware("http")
    async def _origem_e_csrf(request: Request, chamar):
        if request.url.path.startswith("/api/"):
            site = request.headers.get("sec-fetch-site")
            if site is not None and site not in ORIGEM_OK:
                return JSONResponse({"erro": "pedido de outro site recusado"}, status_code=403)
            if request.method not in LEITURA and request.headers.get(config.CABECALHO_APP) != "1":
                return JSONResponse({"erro": "pedido sem o cabeçalho do app"}, status_code=403)
        return await chamar(request)

    @app.middleware("http")
    async def _cabecalhos(request: Request, chamar):
        resp = await chamar(request)
        for k, v in CABECALHOS.items():
            resp.headers.setdefault(k, v)
        if request.url.path.startswith("/api/"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    def _erro(status: int, msg: str, **extra):
        # os cabeçalhos vão aqui também: o tratador de erro geral roda FORA dos middlewares do app
        return JSONResponse({"erro": msg, **extra}, status_code=status, headers={**CABECALHOS, "Cache-Control": "no-store"})

    @app.exception_handler(HTTPException)
    async def _http(_r: Request, e: HTTPException):
        corpo = e.detail if isinstance(e.detail, dict) else {"erro": str(e.detail)}
        return JSONResponse(corpo, status_code=e.status_code)

    @app.exception_handler(RequestValidationError)
    async def _validacao(_r: Request, e: RequestValidationError):
        campos = sorted({".".join(str(x) for x in err.get("loc", [])[1:]) for err in e.errors()})
        return _erro(422, "dados inválidos", campos=campos)

    @app.exception_handler(ErroConta)
    async def _conta(_r: Request, e: ErroConta):
        return _erro(e.status_http, str(e))

    @app.exception_handler(ErroFluxo)
    async def _fluxo(_r: Request, e: ErroFluxo):
        return _erro(e.status_http, str(e), **({"problemas": e.problemas} if hasattr(e, "problemas") else {}))

    @app.exception_handler(CasoNaoEncontrado)
    async def _nao_achado(_r: Request, e: CasoNaoEncontrado):
        return _erro(404, str(e))

    @app.exception_handler(Exception)
    async def _geral(r: Request, e: Exception):
        log.exception("erro interno em %s %s", r.method, r.url.path)
        return _erro(500, "erro interno — o detalhe ficou registrado no log")

    for rt in ROTEADORES:
        app.include_router(rt)

    @app.get("/api/{resto:path}", include_in_schema=False, dependencies=[Depends(politica.publica())])
    def _api_desconhecida(resto: str):
        return _erro(404, "rota da API não encontrada")

    sem = politica.conferir(app, ROTEADORES)
    if sem:
        raise RuntimeError(f"rota(s) sem política de acesso declarada: {sem}")
    # tela de conferência provisória (HTML + JS sem build; a tela de verdade é o módulo 1). Só arquivos estáticos:
    # todo dado vem da API, que exige sessão.
    tela = config.RAIZ / "web_simples"
    # as fontes da apresentação (21/12/2026): o Python do Windows não conhece .woff2 e mandaria application/octet-stream,
    # o que não combina com o nosniff do cabeçalho
    mimetypes.add_type("font/woff2", ".woff2")
    if tela.exists():
        app.mount("/", StaticFiles(directory=tela, html=True), name="tela")
    return app
