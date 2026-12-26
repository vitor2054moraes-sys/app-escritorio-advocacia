"""Rotas HTTP do módulo 0. Finas: validam a forma do pedido e chamam os casos de uso.
Rotas `def` (não `async`): o FastAPI as roda numa linha de execução separada, e o banco não trava o servidor."""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .. import config
from ..casos_de_uso import areas as uc_areas
from ..casos_de_uso.casos import Ator
from ..casos_de_uso.coleta import TAMANHO_MAX, ArquivoGrande
from ..casos_de_uso.contas import Desafio, Sessao, Usuario
from ..casos_de_uso.triagem import Envolvido
from .politica import exige, publica

api = APIRouter(prefix="/api")


def _servicos(request: Request):
    return request.app.state.servicos


def _usuario_publico(u: Usuario) -> dict:
    return {"id": u.id, "nome": u.nome, "papel": u.papel, "trocar_senha": u.trocar_senha, "areas": sorted(u.areas),
            "cadastrar_segundo_fator": u.cadastrar_segundo_fator, "guia_visto": u.guia_visto}


def _url_base(request: Request) -> str:
    # URL FIXA do app (porta inclusive), nunca a do cabeçalho Host: o TrustedHost confere o nome mas não a porta, e um
    # programa local poderia pôr outra porta no link do e-mail e roubar o token (revisão de segurança, sessão 04)
    return request.app.state.url_publica


def _abrir_sessao(request: Request, response: Response, s: Sessao) -> dict:
    _servicos(request).contas.sair(request.cookies.get(config.COOKIE_SESSAO))   # a sessão anterior deste navegador acaba
    response.set_cookie(config.COOKIE_SESSAO, s.token, httponly=True, samesite="strict", secure=False, path="/",
                        max_age=config.SESSAO_MAX_HORAS * 3600)   # secure=False: o app é http em 127.0.0.1
    # a chave de pedido vai no corpo: a tela guarda no sessionStorage e manda no cabeçalho X-Advocacia-Chave
    return {**_usuario_publico(s.usuario), "etapa": "pronto", "chave_sessao": s.chave}


# ------------------------------------------------------------------ público
@api.get("/saude", dependencies=[Depends(publica())])
def saude():
    return {"ok": True, "nome": config.NOME, "versao": config.VERSAO}


@api.get("/auth/estado", dependencies=[Depends(publica())])
def estado(request: Request):
    s = _servicos(request)
    u = s.contas.validar_sessao(request.cookies.get(config.COOKIE_SESSAO), request.headers.get(config.CABECALHO_CHAVE))
    return {"primeiro_acesso_pendente": s.contas.primeiro_acesso_pendente(), "logado": u is not None,
            "usuario": _usuario_publico(u) if u else None}


class PedidoPrimeiroAcesso(BaseModel):
    codigo: str = Field(max_length=40, pattern=r"^[0-9A-Fa-f]{6}-[0-9A-Fa-f]{6}-[0-9A-Fa-f]{6}$")
    nome: str = Field(min_length=1, max_length=120)
    email: str = Field(max_length=200)
    senha: str = Field(max_length=200)


@api.post("/auth/primeiro-acesso", status_code=201, dependencies=[Depends(publica())])
def primeiro_acesso(p: PedidoPrimeiroAcesso, request: Request):
    u = _servicos(request).contas.criar_primeiro_admin(p.codigo, p.nome, p.email, p.senha)
    return _usuario_publico(u)


class PedidoEntrar(BaseModel):
    email: str = Field(max_length=200)
    senha: str = Field(max_length=200)


@api.post("/auth/entrar", dependencies=[Depends(publica())])
def entrar(p: PedidoEntrar, request: Request, response: Response):
    r = _servicos(request).contas.entrar(p.email, p.senha)
    if isinstance(r, Desafio):     # falta o código do aplicativo (2ª etapa)
        return {"etapa": "segundo_fator", "desafio": r.token}
    return _abrir_sessao(request, response, r)


class PedidoSegundoFator(BaseModel):
    desafio: str = Field(max_length=100)
    codigo: str = Field(max_length=40)


@api.post("/auth/segundo-fator", dependencies=[Depends(publica())])
def segundo_fator(p: PedidoSegundoFator, request: Request, response: Response):
    return _abrir_sessao(request, response, _servicos(request).contas.concluir_segundo_fator(p.desafio, p.codigo))


@api.post("/auth/segundo-fator/iniciar")
def iniciar_segundo_fator(request: Request, u: Usuario = Depends(exige(com_pendencia=True))):
    d = _servicos(request).contas.iniciar_segundo_fator(u)
    return {"segredo": d["segredo"], "uri": d["uri"], "qr": d["qr"]}


class PedidoCodigo(BaseModel):
    codigo: str = Field(max_length=40)


@api.post("/auth/segundo-fator/confirmar")
def confirmar_segundo_fator(p: PedidoCodigo, request: Request, response: Response,
                            u: Usuario = Depends(exige(com_pendencia=True))):
    codigos, sessao = _servicos(request).contas.confirmar_segundo_fator(u, p.codigo)
    # sessão NOVA (cookie e chave): a que foi aberta só com a senha não vira sessão plena
    return {**_abrir_sessao(request, response, sessao), "codigos_recuperacao": codigos,
            "usuario": _usuario_publico(sessao.usuario),
            "aviso": "Guarde estes códigos fora do computador (papel ou gerenciador de senhas). Cada um vale uma vez."}


class PedidoNovosCodigos(BaseModel):
    senha: str = Field(max_length=200)
    codigo: str = Field(max_length=40)


@api.post("/auth/segundo-fator/novos-codigos")
def novos_codigos(p: PedidoNovosCodigos, request: Request, u: Usuario = Depends(exige())):
    return {"codigos_recuperacao": _servicos(request).contas.novos_codigos_recuperacao(u, p.senha, p.codigo)}


class PedidoCadastro(BaseModel):
    tipo: Literal["pf", "pj"]
    nome: str = Field(min_length=1, max_length=120)
    email: str = Field(max_length=200)
    documento: str = Field(max_length=20)
    telefone: str | None = Field(None, max_length=30)
    senha: str = Field(max_length=200)
    aceite_atendimento: bool
    aceite_ia: bool = False


@api.post("/auth/cadastro", status_code=202, dependencies=[Depends(publica())])
def cadastro(p: PedidoCadastro, request: Request):
    _servicos(request).contas.cadastrar_cliente(p.tipo, p.nome, p.email, p.documento, p.senha, p.aceite_atendimento,
                                                p.aceite_ia, p.telefone, url_base=_url_base(request))
    # a MESMA resposta sempre (não revela quem já é cliente): a conta só nasce pelo link mandado ao e-mail
    return {"mensagem": "Pronto. Mandamos uma mensagem para o seu e-mail: abra o link dela para criar a conta "
                        "(vale 2 horas). Se o e-mail já tinha conta, a mensagem explica o que fazer."}


class PedidoToken(BaseModel):
    token: str = Field(max_length=100)


@api.post("/auth/cadastro/confirmar", dependencies=[Depends(publica())])
def confirmar_cadastro(p: PedidoToken, request: Request):
    _servicos(request).contas.confirmar_cadastro(p.token, _url_base(request))
    return {"mensagem": "Conta criada. Entre com o seu e-mail e a senha que você escolheu."}


class PedidoEsqueci(BaseModel):
    email: str = Field(max_length=200)


@api.post("/auth/esqueci", status_code=202, dependencies=[Depends(publica())])
def esqueci(p: PedidoEsqueci, request: Request):
    _servicos(request).contas.pedir_redefinicao(p.email, _url_base(request))
    return {"mensagem": "Se houver uma conta com esse e-mail, mandamos um link para criar uma senha nova "
                        "(vale 30 minutos e só uma vez)."}


class PedidoRedefinir(BaseModel):
    token: str = Field(max_length=100)
    nova: str = Field(max_length=200)


@api.post("/auth/redefinir", dependencies=[Depends(publica())])
def redefinir(p: PedidoRedefinir, request: Request):
    _servicos(request).contas.redefinir_senha(p.token, p.nova)
    return {"mensagem": "Senha nova gravada. Entre com ela (o código do aplicativo continua valendo)."}


@api.post("/auth/guia-visto")
def guia_visto(request: Request, u: Usuario = Depends(exige())):
    """O guia de primeiro acesso foi concluído ou pulado: marca NA CONTA (sessão 17; antes, no navegador)."""
    _servicos(request).contas.marcar_guia(u)
    return {"ok": True}


@api.post("/auth/sair")
def sair(request: Request, response: Response, _u: Usuario = Depends(exige(com_pendencia=True))):
    _servicos(request).contas.sair(request.cookies.get(config.COOKIE_SESSAO))
    response.delete_cookie(config.COOKIE_SESSAO, path="/")
    return {"ok": True}


class PedidoTrocarSenha(BaseModel):
    atual: str = Field(max_length=200)
    nova: str = Field(max_length=200)


@api.post("/auth/trocar-senha")
def trocar_senha(p: PedidoTrocarSenha, request: Request, u: Usuario = Depends(exige(com_pendencia=True))):
    novo = _servicos(request).contas.trocar_senha(u, p.atual, p.nova, request.cookies.get(config.COOKIE_SESSAO))
    return _usuario_publico(novo)


# ------------------------------------------------------------------ usuários (administrador)
@api.get("/usuarios")
def usuarios(request: Request, u: Usuario = Depends(exige("admin"))):
    return {"usuarios": _servicos(request).contas.listar(u)}


class PedidoUsuario(BaseModel):
    nome: str = Field(min_length=1, max_length=120)
    email: str = Field(max_length=200)
    papel: Literal["admin", "advogado", "assistente", "contador", "cartorio"]
    oab_numero: str | None = Field(None, max_length=20)
    oab_uf: str | None = Field(None, max_length=2)
    areas: list[str] = Field(default_factory=list, max_length=20)


@api.post("/usuarios", status_code=201)
def criar_usuario(p: PedidoUsuario, request: Request, u: Usuario = Depends(exige("admin"))):
    novo, provisoria = _servicos(request).contas.criar_usuario(u, p.nome, p.email, p.papel, p.oab_numero, p.oab_uf, p.areas)
    return {"usuario": _usuario_publico(novo), "senha_provisoria": provisoria,
            "aviso": "Mostrada só agora. Entregue à pessoa por um canal seguro; ela troca no primeiro login."}


class PedidoAreas(BaseModel):
    areas: list[str] = Field(max_length=20)


@api.put("/usuarios/{uid}/areas")
def definir_areas(uid: str, p: PedidoAreas, request: Request, u: Usuario = Depends(exige("admin"))):
    return _usuario_publico(_servicos(request).contas.definir_areas(u, uid, p.areas))


@api.post("/usuarios/{uid}/senha-provisoria")
def nova_senha_provisoria(uid: str, request: Request, u: Usuario = Depends(exige("admin"))):
    return {"senha_provisoria": _servicos(request).contas.nova_senha_provisoria(u, uid),
            "aviso": "Mostrada só agora; vale 72 horas. As sessões da pessoa foram encerradas."}


@api.post("/usuarios/{uid}/zerar-segundo-fator")
def zerar_segundo_fator(uid: str, request: Request, u: Usuario = Depends(exige("admin"))):
    _servicos(request).contas.zerar_segundo_fator(u, uid)
    return {"ok": True, "aviso": "Feito. As sessões da pessoa caíram; no próximo login ela cadastra o aplicativo de novo."}


@api.post("/usuarios/{uid}/desativar")
def desativar(uid: str, request: Request, u: Usuario = Depends(exige("admin"))):
    _servicos(request).contas.desativar(u, uid)
    return {"ok": True}


# ------------------------------------------------------------------ áreas, fluxo, casos
@api.get("/areas")
def areas(request: Request, _u: Usuario = Depends(exige())):
    return {"areas": uc_areas.listar(_servicos(request).banco)}


@api.get("/fluxo")
def fluxo(request: Request, _u: Usuario = Depends(exige())):
    f = _servicos(request).casos.fluxo
    return {"transicoes": [{"de": t.de, "para": t.para, "quem": sorted(t.quem), "exige_motivo": t.exige_motivo,
                            "descricao": t.descricao} for t in f.todas()]}


@api.get("/casos")
def listar_casos(request: Request, u: Usuario = Depends(exige("admin", "advogado", "assistente"))):
    s = _servicos(request)
    casos = s.casos.listar(u)
    alertas = s.processos.nao_vistos_por_caso([c["id"] for c in casos])   # sessão 15: o selo de andamento novo
    return {"casos": [{**c, "alertas": alertas.get(c["id"], 0)} for c in casos]}


@api.get("/casos/{cid}")
def ver_caso(cid: str, request: Request, u: Usuario = Depends(exige("admin", "advogado", "assistente"))):
    s = _servicos(request)
    caso = s.casos.ver(u, cid)                     # confere o acesso e registra a leitura ANTES da triagem
    return {**caso, "triagem": s.triagem.ver_triagem(cid), "coleta": s.coleta.da_equipe(cid)}


# ------------------------------------------------------------------ triagem (módulo 1)
class EnvolvidoPedido(BaseModel):
    nome: str = Field(min_length=2, max_length=120)
    tipo: Literal["pessoa", "empresa"] = "pessoa"


class PedidoRelato(BaseModel):
    relato: str = Field(min_length=1, max_length=8000)
    envolvidos: list[EnvolvidoPedido] = Field(default_factory=list, max_length=20)
    area_sugerida: str | None = Field(None, max_length=40)
    servico: str | None = Field(None, max_length=40)     # sessão 07: o serviço escolhido no painel


@api.get("/triagem/formulario")
def triagem_formulario(request: Request, _u: Usuario = Depends(exige("cliente"))):
    return _servicos(request).triagem.formulario()


@api.post("/cliente/casos", status_code=201)
def enviar_relato(p: PedidoRelato, request: Request, u: Usuario = Depends(exige("cliente"))):
    return _servicos(request).triagem.enviar_relato(u, p.relato, [Envolvido(e.nome, e.tipo) for e in p.envolvidos],
                                                     p.area_sugerida or None, p.servico or None)


@api.get("/cliente/casos")
def meus_casos(request: Request, u: Usuario = Depends(exige("cliente"))):
    return {"casos": _servicos(request).triagem.meus_casos(u)}


@api.get("/cliente/casos/{cid}")
def meu_caso(cid: str, request: Request, u: Usuario = Depends(exige("cliente"))):
    s = _servicos(request)
    caso = s.triagem.meu_caso(u, cid)              # confere o dono (caso alheio: 404 e auditoria) ANTES dos documentos
    return {**caso, "documentos": s.coleta.do_cliente(cid)}


class PedidoArea(BaseModel):
    area: str = Field(min_length=1, max_length=40)
    motivo: str = Field(min_length=1, max_length=1000)


@api.put("/casos/{cid}/area")
def definir_area(cid: str, p: PedidoArea, request: Request, u: Usuario = Depends(exige("admin", "advogado"))):
    return _servicos(request).triagem.definir_area(u, cid, p.area, p.motivo)


@api.post("/casos/{cid}/area/confirmar")
def confirmar_area(cid: str, request: Request, u: Usuario = Depends(exige("admin", "advogado"))):
    return _servicos(request).triagem.confirmar_area(u, cid)


# ------------------------------------------------------------------ coleta (módulo 2): fotos e arquivos dos documentos
ITEM = r"^[a-z][a-z0-9_]{1,39}$"
ID = r"^[0-9a-f-]{36}$"


async def _corpo_limitado(request: Request, maximo: int) -> bytes:
    """O corpo do pedido com teto: recusa pelo Content-Length e, sem ele, para de ler ao passar do limite."""
    declarado = request.headers.get("content-length", "")
    if declarado.isdigit() and int(declarado) > maximo:
        raise ArquivoGrande(f"arquivo grande demais (até {maximo // (1024 * 1024)} MB)")
    partes, total = [], 0
    async for pedaco in request.stream():
        total += len(pedaco)
        if total > maximo:
            raise ArquivoGrande(f"arquivo grande demais (até {maximo // (1024 * 1024)} MB)")
        partes.append(pedaco)
    return b"".join(partes)


@api.post("/cliente/casos/{cid}/documentos", status_code=201)
async def enviar_documento(request: Request, cid: str = Path(..., pattern=ID),
                           item: str | None = Query(None, pattern=ITEM), nome: str | None = Query(None, max_length=200),
                           u: Usuario = Depends(exige("cliente"))):
    """O arquivo vai no CORPO (bytes da foto ou do PDF), sem formulário: o tipo é conferido pelos primeiros bytes."""
    dados = await _corpo_limitado(request, TAMANHO_MAX)
    return await run_in_threadpool(_servicos(request).coleta.enviar, u, cid, dados, nome, item)


@api.delete("/cliente/casos/{cid}/documentos/{did}")
def apagar_documento(request: Request, cid: str = Path(..., pattern=ID), did: str = Path(..., pattern=ID),
                     u: Usuario = Depends(exige("cliente"))):
    return _servicos(request).coleta.remover(u, cid, did)


@api.get("/casos/{cid}/documentos/{did}/arquivo")
def ver_arquivo(request: Request, cid: str = Path(..., pattern=ID), did: str = Path(..., pattern=ID),
                u: Usuario = Depends(exige("admin", "advogado", "assistente"))):
    dados, mime = _servicos(request).coleta.arquivo(u, cid, did)
    extensao = {"image/jpeg": "jpg", "image/png": "png", "application/pdf": "pdf"}[mime]
    return Response(dados, media_type=mime, headers={"Content-Disposition": f'inline; filename="documento.{extensao}"',
                                                     "Cache-Control": "no-store"})


class PedidoConferencia(BaseModel):
    decisao: Literal["validar", "recusar", "dispensar"]
    motivo: str | None = Field(None, max_length=1000)
    documento_id: str | None = Field(None, pattern=ID)


@api.post("/casos/{cid}/checklist/{item}")
def conferir_documento(p: PedidoConferencia, request: Request, cid: str = Path(..., pattern=ID),
                       item: str = Path(..., pattern=ITEM), u: Usuario = Depends(exige("admin", "advogado", "assistente"))):
    return _servicos(request).coleta.conferir(u, cid, item, p.decisao, p.motivo, p.documento_id)


# ------------------------------------------------------------------ cópia de segurança (sessão 08, só o administrador)
@api.get("/admin/copias")
def copias_estado(request: Request, _u: Usuario = Depends(exige("admin"))):
    from ..infra import copia_seguranca as cs, prova_da_copia
    local = _servicos(request).local
    return {"ultima": cs.ultima(local), "quantas": len(cs.listar(local)), "guarda": cs.COPIAS_MAX,
            "pasta": f"%LOCALAPPDATA%\\{local.raiz.name}\\copias", "aplica": cs.aplica(), "prova": prova_da_copia.ultima(local)}


@api.post("/admin/copias", status_code=201)
def copias_fazer(request: Request, u: Usuario = Depends(exige("admin"))):
    from ..infra import copia_seguranca as cs
    s = _servicos(request)
    try:
        feita = cs.fazer(s.local)
    except cs.CopiaNaoSeAplica as e:
        raise HTTPException(409, str(e)) from e
    with s.banco.transacao() as c:
        s.auditoria.registrar(c, ator_tipo="usuario", ator_id=u.id, acao="copia.feita", detalhe={"pasta": feita.name})
    return copias_estado(request, u)


@api.post("/admin/copias/prova")
def copias_provar(request: Request, u: Usuario = Depends(exige("admin"))):
    """Restaura a cópia mais nova numa pasta à parte, confere e apaga a pasta (sessão 30)."""
    from ..infra import copia_seguranca as cs, prova_da_copia
    s = _servicos(request)
    try:
        r = prova_da_copia.provar(s.local)
    except (cs.CopiaNaoSeAplica, prova_da_copia.SemCopia) as e:
        raise HTTPException(409, str(e)) from e
    s.contas.prova_da_copia(r, u)
    return copias_estado(request, u)


@api.get("/admin/painel")
def painel_do_escritorio(request: Request, u: Usuario = Depends(exige("admin"))):
    """O que atrasou, o que parou e quem está com o quê: só números e o número interno dos casos parados (sessão 30)."""
    return _servicos(request).painel.ver(u)


# ------------------------------------------------------------------ exemplos de demonstração (sessão 08, só o administrador)
@api.get("/admin/exemplos")
def exemplos_estado(request: Request, _u: Usuario = Depends(exige("admin"))):
    return _servicos(request).exemplos.estado()


@api.post("/admin/exemplos", status_code=201)
def exemplos_carregar(request: Request, u: Usuario = Depends(exige("admin"))):
    return _servicos(request).exemplos.carregar(u)


@api.delete("/admin/exemplos")
def exemplos_apagar(request: Request, u: Usuario = Depends(exige("admin"))):
    return _servicos(request).exemplos.apagar(u)


@api.post("/casos/{cid}/pseudonimizacao")
def conferir_pseudonimizacao(cid: str, request: Request, u: Usuario = Depends(exige("admin", "advogado"))):
    return _servicos(request).triagem.conferir_pseudonimizacao(u, cid)


@api.post("/clientes/{cliente_id}/identidade")
def conferir_identidade(cliente_id: str, request: Request, u: Usuario = Depends(exige("admin", "advogado"))):
    return _servicos(request).triagem.conferir_identidade(u, cliente_id)


class PedidoStatus(BaseModel):
    para: str = Field(min_length=1, max_length=40)
    motivo: str | None = Field(None, max_length=1000)


@api.post("/casos/{cid}/status")
def mudar_status(cid: str, p: PedidoStatus, request: Request,
                 u: Usuario = Depends(exige("admin", "advogado", "assistente"))):
    return _servicos(request).casos.mudar_status(Ator.de_usuario(u), cid, p.para, p.motivo, usuario=u)


# ------------------------------------------------------------------ auditoria
@api.get("/auditoria/verificar")
def verificar_auditoria(request: Request, _u: Usuario = Depends(exige("admin"))):
    return _servicos(request).auditoria.verificar()


# ------------------------------------------------------------------ LGPD: o titular (cliente) e o escritório (admin)
@api.get("/eu/dados")
def meus_dados(request: Request, u: Usuario = Depends(exige("cliente"))):
    return _servicos(request).privacidade.meus_dados(u)


@api.get("/eu/exportar")
def exportar_meus_dados(request: Request, u: Usuario = Depends(exige("cliente"))):
    dados = _servicos(request).privacidade.meus_dados(u, completo=True)
    return JSONResponse(dados, headers={"Content-Disposition": 'attachment; filename="meus-dados.json"'})


class PedidoConsentimento(BaseModel):
    finalidade: Literal["analise_por_ia", "comunicacao"]
    aceito: bool


@api.post("/eu/consentimentos")
def consentir(p: PedidoConsentimento, request: Request, u: Usuario = Depends(exige("cliente"))):
    return {"consentimentos": _servicos(request).privacidade.consentir(u, p.finalidade, p.aceito)}


class PedidoDoTitular(BaseModel):
    tipo: Literal["acesso", "correcao", "exclusao", "portabilidade", "revogacao", "bloqueio", "compartilhamento"]
    detalhe: str | None = Field(None, max_length=2000)


@api.post("/eu/pedidos", status_code=201)
def pedido_do_titular(p: PedidoDoTitular, request: Request, u: Usuario = Depends(exige("cliente"))):
    return _servicos(request).privacidade.pedir(u, p.tipo, p.detalhe)


@api.get("/lgpd/pedidos")
def pedidos_lgpd(request: Request, u: Usuario = Depends(exige("admin"))):
    return {"pedidos": _servicos(request).privacidade.pedidos_abertos(u)}


class PedidoConcluir(BaseModel):
    status: Literal["atendido", "negado_com_motivo"]
    motivo: str | None = Field(None, max_length=1000)


@api.post("/lgpd/pedidos/{pid}/concluir")
def concluir_pedido_lgpd(pid: str, p: PedidoConcluir, request: Request, u: Usuario = Depends(exige("admin"))):
    return _servicos(request).privacidade.concluir(u, pid, p.status, p.motivo)


# ------------------------------------------------------------------ análise da IA (sessão 10, módulo 3 mínimo)
@api.get("/ia")
def ia_situacao(request: Request, _u: Usuario = Depends(exige("admin", "advogado", "assistente"))):
    """Ligada pelo Claude, a demonstração com respostas gravadas ou desligada (e o que falta para ligar)."""
    return _servicos(request).analise.situacao()


@api.post("/casos/{cid}/analise")
async def pedir_analise(request: Request, cid: str = Path(..., pattern=ID),
                        u: Usuario = Depends(exige("admin", "advogado"))):
    """Sessão 13: registra o pedido e põe a chamada na fila em segundo plano; responde na hora ("Em análise")."""
    return await run_in_threadpool(_servicos(request).analise.analisar, u, cid)


@api.get("/casos/{cid}/analise/andamento")
def andamento_analise(request: Request, cid: str = Path(..., pattern=ID),
                      u: Usuario = Depends(exige("admin", "advogado", "assistente"))):
    """Sessão 13: só a situação do pedido (a tela consulta enquanto a tarefa roda), sem o conteúdo do caso."""
    return _servicos(request).analise.andamento(u, cid)


# ------------------------------------------------------------------ prazos e cálculos (sessão 13, módulo 5)
class PedidoPrazo(BaseModel):
    rito: Literal["cpc", "juizado", "clt", "cpp"]
    evento: Literal["diario", "portal", "ato"]
    data_evento: date
    dias: int = Field(..., ge=1, le=365)
    data_ciencia: date | None = None
    em_dobro: bool = False
    excecao_cpp: Literal["reu_preso", "maria_da_penha", "urgente"] | None = None
    descricao: str | None = Field(None, max_length=200)


class PedidoCorrecao(BaseModel):
    valor: Decimal = Field(..., gt=0, le=Decimal("1000000000000"), max_digits=15, decimal_places=2)
    data_inicial: date
    data_final: date
    regime: Literal["civel", "trabalhista", "fazenda", "tributario"] | None = None
    data_juros: date | None = None
    data_ajuizamento: date | None = None
    descricao: str | None = Field(None, max_length=200)


EQUIPE = ("admin", "advogado", "assistente")


@api.get("/casos/{cid}/calculos")
def listar_calculos(request: Request, cid: str = Path(..., pattern=ID), u: Usuario = Depends(exige(*EQUIPE))):
    """Os prazos (com a situação de hoje: no prazo, urgente, vencido) e as correções guardados no caso."""
    return _servicos(request).calculos.listar(u, cid)


@api.get("/casos/{cid}/calculos/opcoes")
def opcoes_calculos(request: Request, cid: str = Path(..., pattern=ID), u: Usuario = Depends(exige(*EQUIPE))):
    return _servicos(request).calculos.opcoes(u, cid)


@api.post("/casos/{cid}/calculos/prazo")
def calcular_prazo(p: PedidoPrazo, request: Request, cid: str = Path(..., pattern=ID),
                   u: Usuario = Depends(exige(*EQUIPE))):
    """A data-limite com a memória dia a dia (consulta a BrasilAPI só com o ano, se o ano ainda não estiver guardado)."""
    return _servicos(request).calculos.prazo(u, cid, **p.model_dump())


@api.post("/casos/{cid}/calculos/correcao")
def calcular_correcao(p: PedidoCorrecao, request: Request, cid: str = Path(..., pattern=ID),
                      u: Usuario = Depends(exige(*EQUIPE))):
    """Valor corrigido e juros com a memória mês a mês (consulta o Banco Central só com o código da série)."""
    return _servicos(request).calculos.correcao(u, cid, **p.model_dump())


# ------------------------------------------------------------------ processos do caso no DataJud (sessão 15, módulo 7)
class PedidoProcesso(BaseModel):
    numero: str = Field(..., min_length=20, max_length=40)


class PedidoAcompanhar(BaseModel):
    ativo: bool


@api.get("/casos/{cid}/processos")
def listar_processos(request: Request, cid: str = Path(..., pattern=ID), u: Usuario = Depends(exige(*EQUIPE))):
    """Os processos do caso, o último resultado guardado e os alertas não vistos. O cliente não vê (decisão 3)."""
    return _servicos(request).processos.listar(u, cid)


@api.post("/casos/{cid}/processos", status_code=201)
def cadastrar_processo(p: PedidoProcesso, request: Request, cid: str = Path(..., pattern=ID),
                       u: Usuario = Depends(exige(*EQUIPE))):
    """Confere os dígitos do CNJ aqui e põe a primeira consulta na fila; depois, uma por dia."""
    return _servicos(request).processos.cadastrar(u, cid, p.numero)


@api.post("/casos/{cid}/processos/{mid}/consultar")
def consultar_processo(request: Request, cid: str = Path(..., pattern=ID), mid: str = Path(..., pattern=ID),
                       u: Usuario = Depends(exige(*EQUIPE))):
    return _servicos(request).processos.consultar_agora(u, cid, mid)


@api.post("/casos/{cid}/processos/{mid}/acompanhar")
def acompanhar_processo(p: PedidoAcompanhar, request: Request, cid: str = Path(..., pattern=ID),
                        mid: str = Path(..., pattern=ID), u: Usuario = Depends(exige(*EQUIPE))):
    return _servicos(request).processos.acompanhar(u, cid, mid, p.ativo)


@api.post("/casos/{cid}/processos/{mid}/visto")
def processo_visto(request: Request, cid: str = Path(..., pattern=ID), mid: str = Path(..., pattern=ID),
                   u: Usuario = Depends(exige(*EQUIPE))):
    return _servicos(request).processos.marcar_visto(u, cid, mid)


@api.delete("/casos/{cid}/processos/{mid}")
def remover_processo(request: Request, cid: str = Path(..., pattern=ID), mid: str = Path(..., pattern=ID),
                     u: Usuario = Depends(exige(*EQUIPE))):
    """Para processo cadastrado por engano: apaga o número, o resultado e os alertas."""
    return _servicos(request).processos.remover(u, cid, mid)


# ------------------------------------------------------------------ certidões e leis citadas (sessão 19, módulo 7)
DATA = r"^\d{4}-\d{2}-\d{2}$"


class PedidoCertidao(BaseModel):
    fonte_id: str = Field(..., pattern=r"^[a-z0-9_]{1,60}$")
    resultado: Literal["negativa", "positiva", "positiva_com_efeito_de_negativa"]
    emitida_em: str = Field(..., pattern=DATA)
    valida_ate: str = Field(..., pattern=DATA)
    sobre: str | None = Field(None, max_length=120)
    substitui: str | None = Field(None, pattern=ID)


@api.get("/casos/{cid}/certidoes")
def listar_certidoes(request: Request, cid: str = Path(..., pattern=ID), u: Usuario = Depends(exige(*EQUIPE))):
    """As certidões do caso e os alertas de vencimento não vistos. O cliente não vê (resposta 2 de 18/12/2026)."""
    return _servicos(request).certidoes.listar(u, cid)


@api.post("/casos/{cid}/certidoes", status_code=201)
def registrar_certidao(p: PedidoCertidao, request: Request, cid: str = Path(..., pattern=ID),
                       u: Usuario = Depends(exige(*EQUIPE))):
    """A validade é a que a equipe digita (a que vem na certidão); o alerta sai 15 dias antes."""
    return _servicos(request).certidoes.registrar(u, cid, **p.model_dump())


@api.post("/casos/{cid}/certidoes/{xid}/desativar")
def desativar_certidao(request: Request, cid: str = Path(..., pattern=ID), xid: str = Path(..., pattern=ID),
                       u: Usuario = Depends(exige(*EQUIPE))):
    return _servicos(request).certidoes.desativar(u, cid, xid)


@api.delete("/casos/{cid}/certidoes/{xid}")
def remover_certidao(request: Request, cid: str = Path(..., pattern=ID), xid: str = Path(..., pattern=ID),
                     u: Usuario = Depends(exige(*EQUIPE))):
    """Cadastro por engano: apaga a certidão e os alertas dela."""
    return _servicos(request).certidoes.remover(u, cid, xid)


@api.get("/casos/{cid}/leis")
def listar_leis(request: Request, cid: str = Path(..., pattern=ID), u: Usuario = Depends(exige(*EQUIPE))):
    """Os artigos de lei citados na análise mais recente do caso e o que a leitura semanal achou."""
    return _servicos(request).leis_vigiadas.listar(u, cid)


@api.post("/casos/{cid}/alertas/{aid}/visto")
def alerta_visto(request: Request, cid: str = Path(..., pattern=ID), aid: str = Path(..., pattern=ID),
                 u: Usuario = Depends(exige(*EQUIPE))):
    """Marca um alerta de certidão ou de lei como visto (fica quem viu e quando)."""
    return _servicos(request).certidoes.equipe.marcar_visto(u, cid, aid)


@api.post("/casos/{cid}/contato")
def contato_do_cliente(request: Request, cid: str = Path(..., pattern=ID), u: Usuario = Depends(exige(*EQUIPE))):
    """O nome, o telefone e as mensagens prontas do cliente (sessão 30). POST porque cada pedido fica registrado."""
    return _servicos(request).contato.abrir(u, cid)


# ------------------------------------------------------------------ intimações do DJEN e agenda (sessão 27)
class PedidoLigar(BaseModel):
    ligar: bool


class PedidoLigarCaso(BaseModel):
    caso_id: str = Field(..., pattern=ID)


class PedidoPrazoIntimacao(BaseModel):
    rito: Literal["cpc", "juizado", "clt", "cpp"]
    dias: int = Field(..., ge=1, le=365)
    em_dobro: bool = False
    excecao_cpp: Literal["reu_preso", "maria_da_penha", "urgente"] | None = None
    descricao: str | None = Field(None, max_length=200)


class PedidoCumprido(BaseModel):
    cumprido: bool


@api.get("/intimacoes")
def painel_intimacoes(request: Request, filtro: Literal["novas", "tratadas", "todas"] = "novas",
                      u: Usuario = Depends(exige(*EQUIPE))):
    """As publicações do DJEN que a pessoa pode ver e a situação do acompanhamento da OAB dela. O cliente não vê."""
    return _servicos(request).intimacoes.painel(u, filtro)


@api.get("/intimacoes/novas")
def contar_intimacoes(request: Request, u: Usuario = Depends(exige(*EQUIPE))):
    return {"novas": _servicos(request).intimacoes.novas(u)}


@api.post("/intimacoes/acompanhar")
def acompanhar_oab(p: PedidoLigar, request: Request, u: Usuario = Depends(exige("advogado", "admin"))):
    """Só a OAB da própria conta: o corpo do pedido não aceita número."""
    return _servicos(request).intimacoes.acompanhar(u, p.ligar)


@api.post("/intimacoes/consultar")
def consultar_djen(request: Request, u: Usuario = Depends(exige("advogado", "admin"))):
    return _servicos(request).intimacoes.consultar_agora(u)


@api.get("/intimacoes/{iid}")
def ver_intimacao(request: Request, iid: str = Path(..., pattern=ID), u: Usuario = Depends(exige(*EQUIPE))):
    """O texto, os prazos que ele sugere e, se ainda não estiver ligada, os casos a escolher. A abertura fica registrada."""
    return _servicos(request).intimacoes.ver(u, iid)


@api.post("/intimacoes/{iid}/caso")
def ligar_intimacao(p: PedidoLigarCaso, request: Request, iid: str = Path(..., pattern=ID),
                    u: Usuario = Depends(exige(*EQUIPE))):
    return _servicos(request).intimacoes.ligar_caso(u, iid, p.caso_id)


@api.post("/intimacoes/{iid}/prazo", status_code=201)
def prazo_da_intimacao(p: PedidoPrazoIntimacao, request: Request, iid: str = Path(..., pattern=ID),
                       u: Usuario = Depends(exige(*EQUIPE))):
    """A mesma calculadora do caso, a partir do dia da disponibilização. Quem diz o rito e os dias é a pessoa."""
    return _servicos(request).intimacoes.virar_prazo(u, iid, **p.model_dump())


@api.post("/intimacoes/{iid}/sem-prazo")
def intimacao_sem_prazo(request: Request, iid: str = Path(..., pattern=ID), u: Usuario = Depends(exige("advogado", "admin"))):
    """Só advogado (ou o administrador) diz que uma publicação não tem prazo."""
    return _servicos(request).intimacoes.sem_prazo(u, iid)


@api.post("/intimacoes/{iid}/reabrir")
def reabrir_intimacao(request: Request, iid: str = Path(..., pattern=ID), u: Usuario = Depends(exige(*EQUIPE))):
    return _servicos(request).intimacoes.reabrir(u, iid)


@api.get("/agenda")
def ver_agenda(request: Request, u: Usuario = Depends(exige(*EQUIPE))):
    """Todos os prazos em aberto dos casos que a pessoa vê, e as certidões perto de vencer."""
    s = _servicos(request)
    return s.agenda.ver(u, {x["id"]: x["nome"] for x in s.certidoes.tipos()})


@api.get("/agenda.ics")
def agenda_ics(request: Request, u: Usuario = Depends(exige(*EQUIPE))):
    """O arquivo para o Google Agenda ou o Outlook: só o número interno do caso e a área."""
    s = _servicos(request)
    texto = s.agenda.arquivo(u, {a["codigo"]: a["nome"] for a in uc_areas.listar(s.banco)})
    return Response(texto, media_type="text/calendar; charset=utf-8",
                    headers={"Content-Disposition": 'attachment; filename="prazos.ics"'})


@api.post("/prazos/{pid}/cumprido")
def marcar_cumprido(p: PedidoCumprido, request: Request, pid: str = Path(..., pattern=ID),
                    u: Usuario = Depends(exige(*EQUIPE))):
    return _servicos(request).agenda.cumprir(u, pid, p.cumprido)


# sessão 29: quem responde por cada prazo, a data interna e o resumo da manhã
class PedidoResponsavel(BaseModel):
    responsavel_id: str | None = Field(None, pattern=ID)
    interno_em: date | None = None


@api.get("/prazos/{pid}/responsavel")
def ver_responsavel(request: Request, pid: str = Path(..., pattern=ID), u: Usuario = Depends(exige(*EQUIPE))):
    """Quem pode responder pelo prazo (a equipe que vê o caso) e o que está definido hoje."""
    return _servicos(request).agenda.equipe_do_prazo(u, pid)


@api.put("/prazos/{pid}/responsavel")
def definir_responsavel(p: PedidoResponsavel, request: Request, pid: str = Path(..., pattern=ID),
                        u: Usuario = Depends(exige(*EQUIPE))):
    return _servicos(request).agenda.definir(u, pid, p.responsavel_id, p.interno_em)


@api.get("/agenda/resumo")
def ver_resumo(request: Request, u: Usuario = Depends(exige(*EQUIPE))):
    return _servicos(request).resumo.situacao(u)


@api.post("/agenda/resumo")
def ligar_resumo(p: PedidoLigar, request: Request, u: Usuario = Depends(exige(*EQUIPE))):
    """O resumo da manhã é de quem liga: ninguém liga para outra pessoa."""
    return _servicos(request).resumo.ligar(u, p.ligar)


# ------------------------------------------------------------------ revisão do advogado (sessão 11, módulo 4)
CODIGO_AFIRMACAO = r"^[A-Za-z0-9_-]{1,40}$"


class PedidoConferenciaFonte(BaseModel):
    decisao: Literal["verificada", "divergente", "pendente"]
    url: str | None = Field(None, max_length=500)
    nota: str | None = Field(None, max_length=2000)


class PedidoAprovar(BaseModel):
    edicoes: dict[str, str] | None = None
    comentario: str | None = Field(None, max_length=8000)


class PedidoTexto(BaseModel):
    texto: str = Field(..., max_length=8000)


@api.post("/casos/{cid}/afirmacoes/{codigo}/conferencia")
def conferir_fonte(p: PedidoConferenciaFonte, request: Request, cid: str = Path(..., pattern=ID),
                   codigo: str = Path(..., pattern=CODIGO_AFIRMACAO), u: Usuario = Depends(exige("advogado"))):
    return _servicos(request).revisao.conferir_fonte(u, cid, codigo, p.decisao, p.url, p.nota)


@api.post("/casos/{cid}/revisao/aprovar")
def aprovar_analise(p: PedidoAprovar, request: Request, cid: str = Path(..., pattern=ID),
                    u: Usuario = Depends(exige("advogado"))):
    return _servicos(request).revisao.aprovar(u, cid, p.edicoes, p.comentario)


@api.post("/casos/{cid}/revisao/corrigir")
def pedir_correcao(p: PedidoTexto, request: Request, cid: str = Path(..., pattern=ID),
                   u: Usuario = Depends(exige("advogado"))):
    return _servicos(request).revisao.pedir_correcao(u, cid, p.texto)


@api.post("/casos/{cid}/revisao/recusar")
def recusar_caso(p: PedidoTexto, request: Request, cid: str = Path(..., pattern=ID),
                 u: Usuario = Depends(exige("advogado"))):
    return _servicos(request).revisao.recusar(u, cid, p.texto)


@api.get("/casos/{cid}/mensagem-rascunho")
def rascunho_mensagem(request: Request, cid: str = Path(..., pattern=ID), u: Usuario = Depends(exige("advogado"))):
    return _servicos(request).revisao.rascunho_mensagem(u, cid)


@api.post("/casos/{cid}/enviar")
def enviar_ao_cliente(p: PedidoTexto, request: Request, cid: str = Path(..., pattern=ID),
                      u: Usuario = Depends(exige("advogado"))):
    return _servicos(request).revisao.enviar(u, cid, p.texto)
