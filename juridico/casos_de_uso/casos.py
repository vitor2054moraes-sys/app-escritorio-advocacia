"""Casos: listar e ler (com sigilo por área e registro de acesso) e mudar o status (pelo fluxo, sem pular etapa).

A mudança de status é UMA transação: confere o fluxo e as condições da etapa, muda `casos.status`, grava o
`historico_status` (o banco recusa transição fora da tabela), o acesso ('editar') e a auditoria — tudo ou nada.
Tentativa de abrir caso sem acesso: a mesma resposta de "não existe", e o registro na auditoria.
A criação pelo cliente (relato e triagem) está em `triagem.py` (módulo 1), que usa `inserir_caso` e `transicionar`
DENTRO da transação dela — o caso, o relato, a triagem e as mudanças de status entram juntos ou nada entra.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import and_, case, false, func, insert, or_, select, update

from ..dominio import fluxo as fx
from ..dominio.papeis import pode_ver_caso
from ..infra import cofre, fila, relogio
from ..infra.auditoria import Auditoria
from ..infra.banco import Banco, serializar_escrita
from .contas import Usuario


def abrir_relato(guardado: str | None) -> str | None:
    """O relato pseudonimizado: cifrado (o normal) ou em claro (bancos de antes da revisão da sessão 05)."""
    from ..infra import cofre
    if guardado is None:
        return None
    return cofre.abrir_texto(guardado) if cofre.protegido(guardado) else guardado


class CasoNaoEncontrado(LookupError):
    status_http = 404


@dataclass(frozen=True)
class Ator:
    """Quem pede a mudança: 'usuario' (com papel), 'cliente', 'sistema' ou 'ia'."""
    tipo: str
    id: str | None
    papel: str

    @classmethod
    def de_usuario(cls, u: Usuario) -> "Ator":
        return cls("usuario", u.id, u.papel)

    @classmethod
    def sistema(cls) -> "Ator":
        return cls("sistema", None, "sistema")


# Sessão 11 (módulo 4): estes passos registram a revisão do advogado e só acontecem por `casos_de_uso/revisao.py`.
# A rota genérica de status recusa (senão o caso "aprovado" ficaria sem revisão e nunca poderia ser enviado).
PELA_REVISAO = frozenset({"aprovado", "correcao_solicitada", "recusado", "enviado_cliente"})


class Casos:
    def __init__(self, banco: Banco, auditoria: Auditoria):
        self.banco = banco
        self.auditoria = auditoria
        with banco.leitura() as c:
            self.fluxo = fx.Fluxo.de_linhas(c.execute(select(banco.t("transicoes_status"))))

    # ---------------------------------------------------------------- criação interna
    def criar(self, ator: Ator, cliente_id: str, area: str | None = None, urgencia: str = "nenhuma",
              motivos_urgencia: list[str] | None = None) -> str:
        with self.banco.transacao() as c:
            return self.inserir_caso(c, ator, cliente_id, area, urgencia, motivos_urgencia)[0]

    def inserir_caso(self, c, ator: Ator, cliente_id: str, area: str | None = None, urgencia: str = "nenhuma",
                     motivos_urgencia: list[str] | None = None, area_confianca: str | None = None) -> tuple[str, str]:
        """Dentro de uma transação aberta. Número interno 'AAAA-000123': ano de Brasília (UTC−3 fixo; sem horário de
        verão desde 2019) e o MAIOR número do ano + 1 (contar os casos repetiria número se algum dia um caso for
        removido). Devolve (id, número)."""
        t = self.banco.t("casos")
        cid = str(uuid.uuid4())
        agora = relogio.iso(relogio.agora())
        ano = str((relogio.agora() - timedelta(hours=3)).year)
        serializar_escrita(c, "casos")
        ultimo = c.execute(select(t.c.numero_interno).where(t.c.numero_interno.like(f"{ano}-%"))
                           .order_by(t.c.numero_interno.desc()).limit(1)).scalar()
        n = int(ultimo.split("-")[1]) if ultimo else 0
        numero = f"{ano}-{n + 1:06d}"
        c.execute(insert(t).values(id=cid, numero_interno=numero, cliente_id=cliente_id, area_codigo=area,
                                   area_confianca=area_confianca, urgencia=urgencia,
                                   motivos_urgencia=json.dumps(motivos_urgencia or []), criado_em=agora, atualizado_em=agora))
        self.auditoria.registrar(c, ator_tipo=ator.tipo, ator_id=ator.id, acao="caso.criado", caso_id=cid,
                                 detalhe={"area": area})
        return cid, numero

    # ---------------------------------------------------------------- acesso
    @staticmethod
    def _permitido(usuario: Usuario, caso) -> bool:
        return caso is not None and pode_ver_caso(usuario.papel, usuario.id, set(usuario.areas), caso.area_codigo,
                                                  caso.advogado_id)

    def _negar(self, usuario: Usuario, caso_id: str, existe: bool) -> CasoNaoEncontrado:
        """Registra a tentativa (numa transação própria, que não volta atrás com o erro) e devolve o erro — o mesmo de
        "não existe": quem não tem acesso não descobre que o caso existe."""
        with self.banco.transacao() as c:
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="caso.acesso_negado",
                                     caso_id=caso_id if existe else None, detalhe={"existe": existe})
        return CasoNaoEncontrado("caso não encontrado")

    def _registrar_acesso(self, c, usuario: Usuario, caso_id: str, acao: str) -> None:
        c.execute(insert(self.banco.t("acessos")).values(
            id=str(uuid.uuid4()), usuario_tipo="usuario", usuario_id=usuario.id, caso_id=caso_id, recurso="caso",
            acao=acao, em=relogio.iso(relogio.agora())))

    # ---------------------------------------------------------------- listar e ler
    def listar(self, usuario: Usuario) -> list[dict]:
        """Os casos que a pessoa pode ver (a lista não abre o conteúdo; abrir um caso é que fica em `acessos`)."""
        t = self.banco.t("casos")
        prioridade = case((t.c.urgencia == "urgente", 0), (t.c.urgencia == "atencao", 1), else_=2)   # texto não ordena
        q = select(t).order_by(prioridade, t.c.atualizado_em.desc())
        if usuario.papel != "admin":
            if usuario.papel not in ("advogado", "assistente"):
                return []
            areas = list(usuario.areas)
            cond = or_(t.c.advogado_id == usuario.id, t.c.area_codigo.in_(areas) if areas else false())
            if usuario.papel == "advogado":
                cond = or_(cond, t.c.area_codigo.is_(None))
            q = q.where(cond)
        with self.banco.leitura() as c:
            return [{"id": r.id, "numero": r.numero_interno, "area": r.area_codigo, "status": r.status,
                     "urgencia": r.urgencia, "atualizado_em": r.atualizado_em} for r in c.execute(q)]

    def ver(self, usuario: Usuario, caso_id: str) -> dict:
        t, h = self.banco.t("casos"), self.banco.t("historico_status")
        rel, an, af = self.banco.t("relatos"), self.banco.t("analises"), self.banco.t("afirmacoes")
        with self.banco.transacao() as c:
            caso = c.execute(select(t).where(t.c.id == caso_id)).first()
            permitido = self._permitido(usuario, caso)
            if permitido:
                self._registrar_acesso(c, usuario, caso_id, "ver")
                historico = [dict(r._mapping) for r in c.execute(
                    select(h.c.de, h.c.para, h.c.por_tipo, h.c.motivo, h.c.em).where(h.c.caso_id == caso_id).order_by(h.c.ordem))]
                relato = c.execute(select(rel.c.texto_pseudonimizado).where(rel.c.caso_id == caso_id)
                                   .order_by(rel.c.criado_em.desc()).limit(1)).scalar()
                ultima = c.execute(select(an).where(an.c.caso_id == caso_id).order_by(an.c.versao.desc()).limit(1)).first()
                afirmacoes = [dict(r._mapping) for r in c.execute(
                    select(af.c.codigo, af.c.texto, af.c.fonte_id, af.c.artigo, af.c.trecho_citado, af.c.verificacao,
                           af.c.verificada_por, af.c.url_oficial, af.c.motivo_pendencia).where(af.c.analise_id == ultima.id).order_by(af.c.codigo))] if ultima else []
                # sessão 11 (módulo 4): as decisões da revisão, a análise como vale e a mensagem enviada
                rv, ev = self.banco.t("revisoes"), self.banco.t("envios_cliente")
                revisoes = [{"decisao": r.decisao, "em": r.em, "editada": r.json_editado is not None}
                            for r in c.execute(select(rv.c.decisao, rv.c.em, rv.c.json_editado)
                                               .where(rv.c.caso_id == caso_id).order_by(rv.c.em))]
                editada = c.execute(select(rv.c.json_editado).where(and_(
                    rv.c.analise_id == ultima.id, rv.c.decisao == "aprovar", rv.c.json_editado.is_not(None)))
                    .order_by(rv.c.em.desc()).limit(1)).scalar() if ultima else None
                envio = c.execute(select(ev.c.enviado_em, ev.c.mensagem_cifrada).where(ev.c.caso_id == caso_id)
                                  .order_by(ev.c.enviado_em.desc()).limit(1)).first()
                # sessão 13: a chamada roda na fila em segundo plano — na fila, rodando, nova tentativa, falhou
                tarefa = fila.situacao(self.banco, c, caso_id, "analise") if ultima else None
        if not permitido:
            raise self._negar(usuario, caso_id, caso is not None)
        analise = None
        if ultima is not None:
            analise = {"versao": ultima.versao, "modelo": ultima.modelo, "schema_valido": bool(ultima.schema_valido),
                       "erro": ultima.erro, "tokens_entrada": ultima.tokens_entrada, "tokens_saida": ultima.tokens_saida,
                       "resposta": (json.loads(cofre.abrir_texto(editada)) if editada else
                                    json.loads(ultima.resposta_json) if ultima.resposta_json else None),
                       "editada": editada is not None, "afirmacoes": afirmacoes, "concluida_em": ultima.concluida_em, "fila": tarefa}
        proximas = [{"para": x.para, "exige_motivo": x.exige_motivo, "descricao": x.descricao}
                    for x in self.fluxo.permitidas(caso.status, usuario.papel) if x.para not in PELA_REVISAO]
        return {"id": caso.id, "numero": caso.numero_interno, "status": caso.status, "area": caso.area_codigo,
                "urgencia": caso.urgencia, "motivos_urgencia": json.loads(caso.motivos_urgencia or "[]"),
                "advogado_id": caso.advogado_id, "criado_em": caso.criado_em, "relato": abrir_relato(relato),
                "analise": analise, "historico": historico, "proximas": proximas, "revisoes": revisoes,
                "envio": ({"enviado_em": envio.enviado_em, "mensagem": cofre.abrir_texto(envio.mensagem_cifrada)}
                          if envio is not None and envio.mensagem_cifrada else None)}

    # ---------------------------------------------------------------- condições de etapa (fatos do banco)
    def _fatos(self, c, caso_id: str, condicao: str) -> list[str]:
        if condicao == "documentos":
            d = self.banco.t("documentos_exigidos")
            return fx.condicoes_documentos([(bool(r.obrigatorio), r.status) for r in
                                            c.execute(select(d.c.obrigatorio, d.c.status).where(d.c.caso_id == caso_id))])
        an, af = self.banco.t("analises"), self.banco.t("afirmacoes")
        ultima = c.execute(select(an).where(an.c.caso_id == caso_id).order_by(an.c.versao.desc()).limit(1)).first()
        nao = 0
        if ultima is not None:
            nao = c.execute(select(func.count()).select_from(af).where(
                and_(af.c.analise_id == ultima.id, af.c.verificacao != "verificada"))).scalar()
        if condicao == "conclusao":
            if ultima is None:
                return fx.condicoes_conclusao(None)
            try:
                recusa = bool(json.loads(ultima.resposta_json or "{}").get("recusa"))
            except ValueError:
                recusa = False
            return fx.condicoes_conclusao({"schema_valido": bool(ultima.schema_valido), "afirmacoes_nao_verificadas": nao,
                                           "recusa": recusa})
        if condicao == "aprovacao":
            if ultima is None:
                return fx.condicoes_aprovacao(None)
            return fx.condicoes_aprovacao({"schema_valido": bool(ultima.schema_valido), "afirmacoes_nao_verificadas": nao})
        if condicao == "envio":
            rv = self.banco.t("revisoes")
            aprovada = ultima is not None and c.execute(select(rv.c.id).where(and_(
                rv.c.analise_id == ultima.id, rv.c.decisao == "aprovar"))).first() is not None
            return fx.condicoes_envio(aprovada)
        raise ValueError(f"condição desconhecida: {condicao}")

    # ---------------------------------------------------------------- mudança de status
    def mudar_status(self, ator: Ator, caso_id: str, para: str, motivo: str | None = None,
                     usuario: Usuario | None = None) -> dict:
        if para in PELA_REVISAO:
            raise fx.TransicaoProibida("este passo é da revisão do caso: conferir as fontes, aprovar, pedir correção, "
                                       "recusar ou enviar ao cliente")
        t = self.banco.t("casos")
        if usuario is not None:
            with self.banco.leitura() as c:
                previo = c.execute(select(t).where(t.c.id == caso_id)).first()
            if not self._permitido(usuario, previo):
                raise self._negar(usuario, caso_id, previo is not None)
        with self.banco.transacao() as c:
            caso = c.execute(select(t).where(t.c.id == caso_id)).first()
            if caso is None:
                raise CasoNaoEncontrado("caso não encontrado")
            if usuario is not None:
                if not self._permitido(usuario, caso):        # mudou de área entre a leitura e a transação
                    raise CasoNaoEncontrado("caso não encontrado")
                self._registrar_acesso(c, usuario, caso_id, "editar")
            return self.transicionar(c, ator, caso, para, motivo)

    def transicionar(self, c, ator: Ator, caso, para: str, motivo: str | None = None) -> dict:
        """Dentro de uma transação aberta: confere o fluxo e a condição da etapa, muda o status (só se ninguém mudou no
        meio), grava o histórico e a auditoria. `caso` = a linha lida NESTA transação."""
        t, h = self.banco.t("casos"), self.banco.t("historico_status")
        caso_id = caso.id
        agora = relogio.iso(relogio.agora())
        self.fluxo.validar(caso.status, para, ator.papel, motivo)
        condicao = fx.CONDICAO_DE.get(para)
        if condicao:
            problemas = self._fatos(c, caso_id, condicao)
            if problemas:
                raise fx.CondicaoNaoAtendida(problemas)
        feito = c.execute(update(t).where(and_(t.c.id == caso_id, t.c.status == caso.status))
                          .values(status=para, atualizado_em=agora)).rowcount
        if feito != 1:   # outro pedido mudou o status no meio do caminho
            raise fx.TransicaoProibida("o caso mudou de status enquanto o pedido era feito; tente de novo")
        ordem = (c.execute(select(func.max(h.c.ordem)).where(h.c.caso_id == caso_id)).scalar() or 0) + 1
        c.execute(insert(h).values(id=str(uuid.uuid4()), caso_id=caso_id, ordem=ordem, de=caso.status, para=para,
                                   por_tipo=ator.tipo, por_usuario_id=ator.id if ator.tipo == "usuario" else None,
                                   motivo=(motivo or "").strip() or None, em=agora))
        self.auditoria.registrar(c, ator_tipo=ator.tipo, ator_id=ator.id, acao="caso.status", caso_id=caso_id,
                                 detalhe={"de": caso.status, "para": para, "com_motivo": bool((motivo or "").strip())})
        return {"id": caso_id, "de": caso.status, "status": para}
