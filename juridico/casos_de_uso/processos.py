"""Módulo 7 (sessão 15): os processos do caso no DataJud, com consulta diária e alerta de andamento novo.

Decisões do usuário (09/12/2026, respostas às 5 perguntas do bilhete da sessão 14):
1. quem consulta: a equipe que vê o caso (administrador, advogado da área, assistente);
2. o advogado digita o número, conferido AQUI pelos dígitos do CNJ (`dominio/processos.py`) antes de qualquer consulta;
3. só a equipe vê os andamentos (o cliente não tem rota nem tela disto);
4. automático: uma consulta ao cadastrar e depois uma por dia, pela fila em segundo plano;
5. guardar: o número e o resultado ficam no caso CIFRADOS; em claro só o tribunal, a situação e as datas.

Andamento novo depois da primeira consulta vira um ALERTA no app (sem o número nem o texto do andamento). A auditoria
registra cadastrar, consultar, parar, remover e ver, sem o número do processo.
"""
from __future__ import annotations

import json
import uuid
from datetime import timedelta

from sqlalchemy import and_, delete, func, insert, or_, select, update

from ..dominio import processos as dp
from ..infra import cofre, datajud as dj, relogio
from ..infra.auditoria import Auditoria
from ..infra.banco import Banco
from ..infra.fila import Fila, Tarefa, TentarDeNovo
from .casos import Casos
from .contas import ErroConta, Usuario

TIPO_FILA = "monitoramento"           # o tipo da tabela `fila` (o CHECK do schema já o tinha)
A_CADA_DIAS = 1
INTERVALO_MANUAL = timedelta(minutes=10)   # protege a API do CNJ (que limita pedidos)
INTERVALO_GRAVADO = timedelta(seconds=10)  # demonstração: nada sai do computador
PEDIDO_ESQUECIDO = timedelta(hours=24)  # consulta na fila há mais que isso (tarefa perdida): pode pedir de novo
MAX_POR_CASO = 30
LOTE_AGENDA = 200

SITUACOES = {
    "aguardando": "aguardando a primeira consulta",
    "encontrado": "encontrado no DataJud",
    "nao_encontrado": "o DataJud não tem este número (processo novo pode levar alguns dias para aparecer)",
    "sigiloso": "sigiloso: consulte no sistema do tribunal (nada do conteúdo foi guardado)",
    "falhou": "a última consulta falhou",
}


def _duracao(d: timedelta) -> str:
    s = int(d.total_seconds())
    return f"{s // 60} minutos" if s >= 120 else f"{s} segundos"


class ProcessoNaoEncontrado(ErroConta):
    status_http = 404


class ConsultaRecente(ErroConta):
    status_http = 429


class Processos:
    def __init__(self, banco: Banco, auditoria: Auditoria, casos: Casos, fila: Fila, datajud=None):
        self.banco = banco
        self.auditoria = auditoria
        self.casos = casos
        self.fila = fila
        self.datajud = datajud
        fila.registrar(TIPO_FILA, self._executar, self._desistir)
        fila.agenda(self.agendar_vencidos)

    # ------------------------------------------------------------------ quem pode
    def _caso(self, usuario: Usuario, caso_id: str):
        t = self.banco.t("casos")
        with self.banco.leitura() as c:
            caso = c.execute(select(t).where(t.c.id == caso_id)).first()
        if usuario.papel == "cliente" or not Casos._permitido(usuario, caso):
            raise self.casos._negar(usuario, caso_id, caso is not None)
        return caso

    def _monitoramento(self, c, caso_id: str, mid: str):
        m = self.banco.t("monitoramentos")
        r = c.execute(select(m).where(and_(m.c.id == mid, m.c.caso_id == caso_id, m.c.tipo == "processo"))).first()
        if r is None:
            raise ProcessoNaoEncontrado("processo não encontrado neste caso")
        return r

    def _terminal(self, c, caso) -> bool:
        s = self.banco.t("status_caso")
        return bool(c.execute(select(s.c.terminal).where(s.c.codigo == caso.status)).scalar())

    # ------------------------------------------------------------------ ver
    def listar(self, usuario: Usuario, caso_id: str) -> dict:
        self._caso(usuario, caso_id)
        m, a, u = self.banco.t("monitoramentos"), self.banco.t("alertas"), self.banco.t("usuarios")
        with self.banco.transacao() as c:
            c.execute(insert(self.banco.t("acessos")).values(      # ver os processos é ver o caso: fica registrado
                id=str(uuid.uuid4()), usuario_tipo="usuario", usuario_id=usuario.id, caso_id=caso_id,
                recurso="processos", acao="ver", em=relogio.iso(relogio.agora())))
            linhas = c.execute(select(m, u.c.nome.label("por")).join(u, u.c.id == m.c.criado_por)
                               .where(and_(m.c.caso_id == caso_id, m.c.tipo == "processo"))
                               .order_by(m.c.criado_em)).all()
            # sessão 19: só os de andamento (os de certidão e de lei têm a seção deles na página do caso)
            alertas = c.execute(select(a).where(and_(a.c.caso_id == caso_id, a.c.visto_em.is_(None),
                                                     a.c.tipo == "processo_andamento"))
                                .order_by(a.c.criado_em.desc())).all()
        por_origem: dict[str, int] = {}
        for x in alertas:
            por_origem[x.origem_id] = por_origem.get(x.origem_id, 0) + 1
        return {"datajud": dj.situacao(self.datajud),
                "processos": [self._para_tela(r, por_origem.get(r.id, 0), r.por) for r in linhas],
                "alertas": [{"id": x.id, "processo_id": x.origem_id, "mensagem": x.mensagem, "gravidade": x.gravidade,
                             "criado_em": x.criado_em} for x in alertas]}

    def _para_tela(self, r, alertas: int = 0, por: str | None = None) -> dict:
        numero = cofre.abrir_texto(r.alvo_cifrado)
        trib = dp.tribunal(numero)
        resumo = json.loads(cofre.abrir_texto(r.resultado_cifrado)) if r.resultado_cifrado else None
        return {"id": r.id, "numero": dp.formatar(numero), "tribunal": trib.sigla, "segmento": trib.segmento,
                "ativo": bool(r.ativo), "situacao": r.situacao, "situacao_texto": SITUACOES[r.situacao],
                "erro": r.erro if r.situacao == "falhou" else None, "na_fila": r.consulta_pedida_em is not None,
                "ultima_em": r.ultima_em, "proxima_em": r.proxima_em if r.ativo else None,
                "resultado_em": r.resultado_em, "resumo": resumo, "alertas_nao_vistos": alertas,
                "criado_em": r.criado_em, "por": por}

    def nao_vistos_por_caso(self, caso_ids: list[str]) -> dict[str, int]:
        """Para o selo da lista de casos (só a equipe chega aqui: a lista do cliente é outra)."""
        if not caso_ids:
            return {}
        a = self.banco.t("alertas")
        visiveis = set(caso_ids)       # sem IN com milhares de ids: os não vistos são poucos, o filtro fica aqui
        with self.banco.leitura() as c:
            return {r.caso_id: r.n for r in c.execute(
                select(a.c.caso_id, func.count().label("n")).where(a.c.visto_em.is_(None)).group_by(a.c.caso_id))
                if r.caso_id in visiveis}

    # ------------------------------------------------------------------ cadastrar e mexer
    def cadastrar(self, usuario: Usuario, caso_id: str, numero: str) -> dict:
        self._caso(usuario, caso_id)
        try:
            d = dp.normalizar(numero)
            trib = dp.tribunal(d)
        except dp.NumeroInvalido as e:
            raise ErroConta(str(e)) from e
        m, t = self.banco.t("monitoramentos"), self.banco.t("casos")
        agora_dt = relogio.agora()
        agora = relogio.iso(agora_dt)
        mid = str(uuid.uuid4())
        with self.banco.transacao() as c:
            caso = c.execute(select(t).where(t.c.id == caso_id)).first()
            if caso is None or not Casos._permitido(usuario, caso):     # mudou de área entre a leitura e a transação
                raise ProcessoNaoEncontrado("caso não encontrado")
            if self._terminal(c, caso):
                raise ErroConta("caso encerrado: não recebe processo novo")
            ja = c.execute(select(m.c.alvo_cifrado).where(and_(m.c.caso_id == caso_id, m.c.tipo == "processo"))).all()
            if any(cofre.abrir_texto(x.alvo_cifrado) == d for x in ja):
                raise ErroConta("este processo já está cadastrado no caso")
            if len(ja) >= MAX_POR_CASO:
                raise ErroConta(f"o caso já tem {MAX_POR_CASO} processos cadastrados")
            ligado = self.datajud is not None
            c.execute(insert(m).values(
                id=mid, caso_id=caso_id, tipo="processo", alvo_cifrado=cofre.proteger_texto(d), tribunal=trib.alias,
                a_cada_dias=A_CADA_DIAS, proxima_em=relogio.iso(agora_dt + timedelta(days=A_CADA_DIAS)) if ligado
                else agora, consulta_pedida_em=agora if ligado else None, situacao="aguardando", ativo=1,
                criado_por=usuario.id, criado_em=agora))
            if ligado:                          # a primeira consulta já vai para a fila (sem a chave: fica para depois)
                self.fila.por(c, TIPO_FILA, caso_id, {"monitoramento_id": mid})
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="processo.cadastrado",
                                     caso_id=caso_id, detalhe={"monitoramento_id": mid, "tribunal": trib.alias})
            r = self._monitoramento(c, caso_id, mid)
        return self._para_tela(r, por=usuario.nome)

    def consultar_agora(self, usuario: Usuario, caso_id: str, mid: str) -> dict:
        self._caso(usuario, caso_id)
        if self.datajud is None:
            raise ErroConta("a consulta ao DataJud está desligada neste computador (falta a chave no .env)")
        m = self.banco.t("monitoramentos")
        agora_dt = relogio.agora()
        agora = relogio.iso(agora_dt)
        with self.banco.transacao() as c:
            r = self._monitoramento(c, caso_id, mid)
            if r.consulta_pedida_em and relogio.de_iso(r.consulta_pedida_em) > agora_dt - PEDIDO_ESQUECIDO:
                raise ConsultaRecente("a consulta deste processo já está na fila")
            intervalo = INTERVALO_GRAVADO if getattr(self.datajud, "modo", "") == "gravado" else INTERVALO_MANUAL
            if r.ultima_em and relogio.de_iso(r.ultima_em) > agora_dt - intervalo:
                raise ConsultaRecente(f"consultado há menos de {_duracao(intervalo)}: o DataJud limita os pedidos, "
                                      "tente daqui a pouco")
            c.execute(update(m).where(m.c.id == mid).values(consulta_pedida_em=agora))
            self.fila.por(c, TIPO_FILA, caso_id, {"monitoramento_id": mid})
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="processo.consulta_pedida",
                                     caso_id=caso_id, detalhe={"monitoramento_id": mid})
            r = self._monitoramento(c, caso_id, mid)
        return self._para_tela(r)

    def acompanhar(self, usuario: Usuario, caso_id: str, mid: str, ativo: bool) -> dict:
        """Parar ou voltar a acompanhar. Parar mantém o número e o resultado guardados."""
        self._caso(usuario, caso_id)
        m = self.banco.t("monitoramentos")
        agora = relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            r = self._monitoramento(c, caso_id, mid)
            valores = {"ativo": int(ativo)}
            if ativo and not r.ativo:
                valores["proxima_em"] = agora          # voltou: a próxima volta do trabalhador já consulta
            c.execute(update(m).where(m.c.id == mid).values(**valores))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="processo.monitoramento",
                                     caso_id=caso_id, detalhe={"monitoramento_id": mid, "ativo": bool(ativo)})
            r = self._monitoramento(c, caso_id, mid)
        return self._para_tela(r)

    def remover(self, usuario: Usuario, caso_id: str, mid: str) -> dict:
        """Apaga o número, o resultado e os alertas (processo cadastrado por engano: nada de terceiro fica guardado)."""
        self._caso(usuario, caso_id)
        m, a = self.banco.t("monitoramentos"), self.banco.t("alertas")
        with self.banco.transacao() as c:
            r = self._monitoramento(c, caso_id, mid)
            c.execute(delete(a).where(a.c.origem_id == r.id))
            c.execute(delete(m).where(m.c.id == r.id))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="processo.removido",
                                     caso_id=caso_id, detalhe={"monitoramento_id": mid, "tribunal": r.tribunal})
        return {"removido": True}

    def marcar_visto(self, usuario: Usuario, caso_id: str, mid: str) -> dict:
        """Os alertas do processo saem da lista de não vistos; fica quem viu e quando."""
        self._caso(usuario, caso_id)
        a = self.banco.t("alertas")
        agora = relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            self._monitoramento(c, caso_id, mid)
            n = c.execute(update(a).where(and_(a.c.caso_id == caso_id, a.c.origem_id == mid, a.c.visto_em.is_(None)))
                          .values(visto_em=agora, visto_por=usuario.id)).rowcount
            if n:
                self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="processo.alerta_visto",
                                         caso_id=caso_id, detalhe={"monitoramento_id": mid, "alertas": n})
        return {"vistos": n}

    # ------------------------------------------------------------------ a consulta diária (o trabalhador da fila)
    def agendar_vencidos(self) -> int:
        """Põe na fila os processos com a consulta vencida (ativos, de caso não encerrado, sem consulta pendente)."""
        if self.datajud is None:
            return 0
        m, t, s = self.banco.t("monitoramentos"), self.banco.t("casos"), self.banco.t("status_caso")
        agora_dt = relogio.agora()
        agora, esquecido = relogio.iso(agora_dt), relogio.iso(agora_dt - PEDIDO_ESQUECIDO)
        livre = or_(m.c.consulta_pedida_em.is_(None), m.c.consulta_pedida_em < esquecido)
        vencido = and_(m.c.tipo == "processo", m.c.ativo == 1, m.c.proxima_em <= agora, livre)
        with self.banco.leitura() as c:
            ids = c.execute(select(m.c.id, m.c.caso_id, m.c.a_cada_dias).join(t, t.c.id == m.c.caso_id)
                            .join(s, s.c.codigo == t.c.status).where(and_(vencido, s.c.terminal == 0))
                            .order_by(m.c.proxima_em).limit(LOTE_AGENDA)).all()
        postas = 0
        for r in ids:
            with self.banco.transacao() as c:
                # troca CONDICIONAL: duas voltas (ou dois processos do servidor) nunca põem a mesma consulta duas vezes
                pegou = c.execute(update(m).where(and_(m.c.id == r.id, vencido)).values(
                    consulta_pedida_em=agora,
                    proxima_em=relogio.iso(agora_dt + timedelta(days=r.a_cada_dias)))).rowcount
                if pegou == 1:
                    self.fila.por(c, TIPO_FILA, r.caso_id, {"monitoramento_id": r.id})
                    postas += 1
        return postas

    def _executar(self, tarefa: Tarefa) -> None:
        mid = tarefa.carga.get("monitoramento_id")
        m, a = self.banco.t("monitoramentos"), self.banco.t("alertas")
        with self.banco.leitura() as c:
            r = c.execute(select(m).where(m.c.id == mid)).first()
        if r is None:
            return                                      # removido enquanto esperava na fila
        if self.datajud is None:
            raise RuntimeError("a consulta ao DataJud está desligada neste computador")
        numero = cofre.abrir_texto(r.alvo_cifrado)
        try:
            fontes = self.datajud.buscar(r.tribunal, numero)
        except dj.DataJudIndisponivel as e:
            raise TentarDeNovo(str(e)) from None
        situacao, resumo = dp.consolidar(fontes, numero)
        agora = relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            atual = c.execute(select(m).where(m.c.id == mid)).first()
            if atual is None:
                return
            anterior = json.loads(cofre.abrir_texto(atual.resultado_cifrado)) if atual.resultado_cifrado else None
            novos = dp.novos(anterior, resumo) if resumo is not None else []
            valores = {"situacao": situacao, "ultima_em": agora, "erro": None, "consulta_pedida_em": None}
            if situacao == "encontrado":
                valores.update(resultado_cifrado=cofre.proteger_texto(json.dumps(resumo, ensure_ascii=False)),
                               resultado_em=agora)
            elif situacao == "sigiloso":                 # sigilo: nem o que estava guardado fica
                valores.update(resultado_cifrado=None, resultado_em=None)
            c.execute(update(m).where(m.c.id == mid).values(**valores))
            if novos:
                c.execute(insert(a).values(
                    id=str(uuid.uuid4()), caso_id=atual.caso_id, origem_id=mid, tipo="processo_andamento",
                    mensagem=f"{len(novos)} andamento(s) novo(s) num processo do {atual.tribunal.upper()}",
                    gravidade="media", criado_em=agora))
            self.auditoria.registrar(c, ator_tipo="sistema", ator_id=None, acao="processo.consultado",
                                     caso_id=atual.caso_id, detalhe={"monitoramento_id": mid, "situacao": situacao,
                                                                     "andamentos_novos": len(novos),
                                                                     "tentativa": tarefa.tentativa})

    def _desistir(self, tarefa: Tarefa, erro: str) -> None:
        mid = tarefa.carga.get("monitoramento_id")
        m = self.banco.t("monitoramentos")
        with self.banco.transacao() as c:
            r = c.execute(select(m).where(m.c.id == mid)).first()
            if r is None:
                return
            c.execute(update(m).where(m.c.id == mid).values(situacao="falhou", erro=erro[:300],
                                                            consulta_pedida_em=None,
                                                            ultima_em=relogio.iso(relogio.agora())))
            self.auditoria.registrar(c, ator_tipo="sistema", ator_id=None, acao="processo.consulta_falhou",
                                     caso_id=r.caso_id, detalhe={"monitoramento_id": mid,
                                                                 "tentativas": tarefa.tentativa})
