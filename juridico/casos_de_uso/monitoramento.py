"""Módulo 7, parte 2 (sessão 19): as certidões do caso e a mudança das leis citadas.

Respostas do usuário (18/12/2026):
1. leis vigiadas: "só as citadas nos casos" — os artigos citados na análise mais recente de cada caso aberto;
2. quem fica sabendo: "a equipe, no app e por e-mail" — o alerta aparece no caso e na lista de casos, e vai um e-mail
   para a equipe do caso. O cliente não vê nada desta parte (nem rota, nem tela);
3. validade da certidão: "a equipe digita a validade" — a que vem impressa na certidão. O alerta sai 15 dias antes.

O que eu escolhi (sem pergunta jurídica; dá para mudar):
- a leitura das leis é semanal (o leis-mcp guarda a vigência online por 7 dias; ler mais vezes devolveria o mesmo);
- uma vez por dia, antes de ler, o índice do leis-mcp é atualizado (`leis-mcp update`): é por ele que uma redação nova
  chega. Sem isto, só a vigência online mudaria;
- a primeira leitura de um artigo é a referência e não gera alerta (a análise já conferiu o artigo naquele dia);
- vira alerta: o artigo que conferia passou a ter problema (revogado, vetado, não existe) — gravidade alta; ou a
  redação mudou — gravidade média. "Sem revogação registrada" não quer dizer "vigente" (regra 6), e o alerta diz isso;
- o e-mail vai para quem da equipe vê o caso (advogado do caso, advogados e assistentes da área). O administrador, que
  vê todos, só recebe se ninguém mais vir o caso. O e-mail leva o número interno do caso e o texto do alerta, nunca o
  nome do cliente nem "de quem é" a certidão;
- a certidão trocada por uma nova (renovação) sai da vigilância e fica no histórico; "Remover" apaga, para o caso de
  cadastro por engano;
- caso encerrado não gera alerta novo.
"""
from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import and_, delete, func, insert, or_, select, update

from ..dominio.papeis import pode_ver_caso
from ..infra import cofre, leis as leis_infra, relogio
from ..infra.auditoria import Auditoria
from ..infra.banco import Banco
from ..infra.fila import Fila, Tarefa, TentarDeNovo
from .casos import Casos
from .contas import Contas, ErroConta, Usuario

ALERTA_DIAS = 15                       # resposta 3: o alerta da certidão sai 15 dias antes da validade
LEI_A_CADA_DIAS = 7
ATUALIZAR_INDICE = timedelta(hours=24)
PEDIDO_ESQUECIDO = timedelta(hours=24)
TIPO_FILA = "verificar_fontes"         # o CHECK da tabela `fila` já tinha este tipo (0001)
LOTE_AGENDA = 200
MAX_CERTIDOES_POR_CASO = 50
SOBRE_MAX = 120

RESULTADOS = {"negativa": "negativa", "positiva": "positiva",
              "positiva_com_efeito_de_negativa": "positiva com efeito de negativa"}

SITUACOES_LEI = {
    "aguardando": "aguardando a primeira leitura",
    "confere": "o artigo existe e a fonte não o dá como revogado (não quer dizer vigente: regra 6)",
    "problema": "a última leitura achou um problema",
    "nao_conferivel": "a conferência automática não lê este artigo: conferir no site oficial",
    "falhou": "a última leitura falhou",
}


class CertidaoNaoEncontrada(ErroConta):
    status_http = 404


class AlertaNaoEncontrado(ErroConta):
    status_http = 404


def hoje() -> date:
    """O dia em Brasília (sem horário de verão): a validade da certidão é um dia, não um instante."""
    return (relogio.agora() - timedelta(hours=3)).date()


def _data(texto: str | None, campo: str) -> date:
    try:
        return date.fromisoformat((texto or "").strip())
    except ValueError:
        raise ErroConta(f"{campo}: use uma data válida (AAAA-MM-DD)") from None


def _br(d: str) -> str:
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}"


# ------------------------------------------------------------------ o que as duas partes usam
class _Equipe:
    """Quem pode mexer (a equipe que vê o caso), o alerta no app e o e-mail para a equipe."""

    def __init__(self, banco: Banco, auditoria: Auditoria, casos: Casos, contas: Contas):
        self.banco, self.auditoria, self.casos, self.contas = banco, auditoria, casos, contas

    def caso(self, usuario: Usuario, caso_id: str):
        t = self.banco.t("casos")
        with self.banco.leitura() as c:
            caso = c.execute(select(t).where(t.c.id == caso_id)).first()
        if usuario.papel == "cliente" or not Casos._permitido(usuario, caso):
            raise self.casos._negar(usuario, caso_id, caso is not None)
        return caso

    def registrar_acesso(self, c, usuario: Usuario, caso_id: str, recurso: str) -> None:
        c.execute(insert(self.banco.t("acessos")).values(
            id=str(uuid.uuid4()), usuario_tipo="usuario", usuario_id=usuario.id, caso_id=caso_id, recurso=recurso,
            acao="ver", em=relogio.iso(relogio.agora())))

    def terminal(self, c, status: str) -> bool:
        s = self.banco.t("status_caso")
        return bool(c.execute(select(s.c.terminal).where(s.c.codigo == status)).scalar())

    def emails(self, c, caso) -> list[str]:
        """Resposta 2: a equipe que vê o caso, fora o administrador (que vê todos); ele só se ninguém mais vir."""
        u, ua = self.banco.t("usuarios"), self.banco.t("advogado_areas")
        ativos = c.execute(select(u.c.id, u.c.email, u.c.papel).where(u.c.ativo == 1)).all()
        areas: dict[str, set[str]] = defaultdict(set)
        for r in c.execute(select(ua.c.usuario_id, ua.c.area_codigo)):
            areas[r.usuario_id].add(r.area_codigo)
        equipe = sorted(r.email for r in ativos if r.papel in ("advogado", "assistente")
                        and pode_ver_caso(r.papel, r.id, areas[r.id], caso.area_codigo, caso.advogado_id))
        return equipe or sorted(r.email for r in ativos if r.papel == "admin")

    def alertar(self, c, caso, tipo: str, mensagem: str, gravidade: str, **origem) -> tuple[list[str], str]:
        """Grava o alerta na transação de quem chama e devolve (e-mails, texto): o e-mail sai DEPOIS do commit."""
        agora = relogio.iso(relogio.agora())
        c.execute(insert(self.banco.t("alertas")).values(
            id=str(uuid.uuid4()), caso_id=caso.id, tipo=tipo, mensagem=mensagem, gravidade=gravidade, criado_em=agora,
            **origem))
        return self.emails(c, caso), f"Caso {caso.numero_interno}: {mensagem}"

    def enviar(self, avisos: list[tuple[list[str], str]]) -> None:
        for emails, texto in avisos:
            for e in emails:
                self.contas.enviar(e, "Alerta num caso — App de Advocacia",
                                   f"{texto}\n\nAbra o App de Advocacia para ver e marcar como visto. Só a equipe do "
                                   "caso recebe este aviso.")

    def nao_vistos(self, c, caso_id: str, tipo: str) -> list[dict]:
        a = self.banco.t("alertas")
        return [{"id": x.id, "mensagem": x.mensagem, "gravidade": x.gravidade, "criado_em": x.criado_em,
                 "certidao_id": x.certidao_id, "lei_id": x.lei_id}
                for x in c.execute(select(a).where(and_(a.c.caso_id == caso_id, a.c.tipo == tipo,
                                                         a.c.visto_em.is_(None))).order_by(a.c.criado_em.desc()))]

    def marcar_visto(self, usuario: Usuario, caso_id: str, alerta_id: str) -> dict:
        """Qualquer alerta do caso (certidão ou lei) sai dos não vistos; fica quem viu e quando."""
        self.caso(usuario, caso_id)
        a = self.banco.t("alertas")
        agora = relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            x = c.execute(select(a).where(and_(a.c.id == alerta_id, a.c.caso_id == caso_id))).first()
            if x is None:
                raise AlertaNaoEncontrado("alerta não encontrado neste caso")
            n = c.execute(update(a).where(and_(a.c.id == alerta_id, a.c.visto_em.is_(None)))
                          .values(visto_em=agora, visto_por=usuario.id)).rowcount
            if n:
                self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="alerta.visto",
                                         caso_id=caso_id, detalhe={"alerta_id": alerta_id, "tipo": x.tipo})
        return {"vistos": n}


# ------------------------------------------------------------------ certidões
class Certidoes:
    def __init__(self, banco: Banco, auditoria: Auditoria, casos: Casos, contas: Contas, fila: Fila, fontes: dict):
        self.banco, self.auditoria = banco, auditoria
        self.equipe = _Equipe(banco, auditoria, casos, contas)
        self.catalogo = {k: f for k, f in fontes.items() if f.get("tipo") == "certidao"}
        fila.agenda(self.alertar_vencendo)

    def tipos(self) -> list[dict]:
        return [{"id": k, "nome": f["nome"]} for k, f in sorted(self.catalogo.items(), key=lambda x: x[1]["nome"])]

    def _linha(self, c, caso_id: str, xid: str):
        x = self.banco.t("certidoes")
        r = c.execute(select(x).where(and_(x.c.id == xid, x.c.caso_id == caso_id))).first()
        if r is None:
            raise CertidaoNaoEncontrada("certidão não encontrada neste caso")
        return r

    def _para_tela(self, r, por: str | None = None) -> dict:
        dia = hoje()
        valida = date.fromisoformat(r.valida_ate)
        if not r.ativa:
            estado = "trocada"
        elif valida < dia:
            estado = "vencida"
        elif valida <= dia + timedelta(days=ALERTA_DIAS):
            estado = "vence_em_breve"
        else:
            estado = "valida"
        return {"id": r.id, "tipo": r.fonte_id, "nome": (self.catalogo.get(r.fonte_id) or {}).get("nome", r.fonte_id),
                "resultado": r.resultado, "resultado_texto": RESULTADOS[r.resultado], "emitida_em": r.emitida_em,
                "valida_ate": r.valida_ate, "dias_para_vencer": (valida - dia).days, "estado": estado,
                "sobre": cofre.abrir_texto(r.sobre_cifrado) if r.sobre_cifrado else None, "ativa": bool(r.ativa),
                "alertada_em": r.alertada_em, "criado_em": r.criado_em, "por": por}

    def listar(self, usuario: Usuario, caso_id: str) -> dict:
        self.equipe.caso(usuario, caso_id)
        x, u = self.banco.t("certidoes"), self.banco.t("usuarios")
        with self.banco.transacao() as c:
            self.equipe.registrar_acesso(c, usuario, caso_id, "certidoes")
            linhas = c.execute(select(x, u.c.nome.label("por")).join(u, u.c.id == x.c.criado_por)
                               .where(x.c.caso_id == caso_id).order_by(x.c.ativa.desc(), x.c.valida_ate)).all()
            alertas = self.equipe.nao_vistos(c, caso_id, "certidao")
        return {"tipos": self.tipos(), "alerta_dias": ALERTA_DIAS,
                "certidoes": [self._para_tela(r, r.por) for r in linhas], "alertas": alertas}

    def registrar(self, usuario: Usuario, caso_id: str, fonte_id: str, resultado: str, emitida_em: str,
                  valida_ate: str, sobre: str | None = None, substitui: str | None = None) -> dict:
        self.equipe.caso(usuario, caso_id)
        if fonte_id not in self.catalogo:
            raise ErroConta("tipo de certidão fora do catálogo")
        if resultado not in RESULTADOS:
            raise ErroConta("resultado inválido")
        emitida, valida = _data(emitida_em, "emitida em"), _data(valida_ate, "válida até")
        if emitida > hoje():
            raise ErroConta("emitida em: a data não pode ser depois de hoje")
        if valida < emitida:
            raise ErroConta("válida até: a data não pode ser antes da emissão")
        sobre = " ".join((sobre or "").split()) or None
        if sobre and len(sobre) > SOBRE_MAX:
            raise ErroConta(f"de quem é: no máximo {SOBRE_MAX} caracteres")
        x, t = self.banco.t("certidoes"), self.banco.t("casos")
        xid, agora = str(uuid.uuid4()), relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            caso = c.execute(select(t).where(t.c.id == caso_id)).first()
            if caso is None or not Casos._permitido(usuario, caso):       # mudou de área entre a leitura e a transação
                raise CertidaoNaoEncontrada("caso não encontrado")
            if self.equipe.terminal(c, caso.status):
                raise ErroConta("caso encerrado: não recebe certidão nova")
            if substitui:
                velha = self._linha(c, caso_id, substitui)
                if not velha.ativa:
                    raise ErroConta("a certidão substituída já tinha sido trocada")
                c.execute(update(x).where(x.c.id == velha.id).values(ativa=0))
            ativas = c.execute(select(func.count()).select_from(x).where(and_(x.c.caso_id == caso_id, x.c.ativa == 1))).scalar()
            if ativas >= MAX_CERTIDOES_POR_CASO:
                raise ErroConta(f"o caso já tem {MAX_CERTIDOES_POR_CASO} certidões acompanhadas")
            c.execute(insert(x).values(id=xid, caso_id=caso_id, fonte_id=fonte_id, resultado=resultado,
                                       emitida_em=emitida.isoformat(), valida_ate=valida.isoformat(),
                                       sobre_cifrado=cofre.proteger_texto(sobre) if sobre else None, ativa=1,
                                       criado_por=usuario.id, criado_em=agora))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="certidao.registrada",
                                     caso_id=caso_id, detalhe={"certidao_id": xid, "fonte_id": fonte_id,
                                                               "valida_ate": valida.isoformat(),
                                                               "substitui": substitui})
            r = self._linha(c, caso_id, xid)
        return self._para_tela(r, usuario.nome)

    def desativar(self, usuario: Usuario, caso_id: str, xid: str) -> dict:
        """Não acompanhar mais (a certidão não serve mais ao caso): fica no histórico, sem alerta."""
        self.equipe.caso(usuario, caso_id)
        x = self.banco.t("certidoes")
        with self.banco.transacao() as c:
            self._linha(c, caso_id, xid)
            c.execute(update(x).where(x.c.id == xid).values(ativa=0))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="certidao.desativada",
                                     caso_id=caso_id, detalhe={"certidao_id": xid})
            r = self._linha(c, caso_id, xid)
        return self._para_tela(r)

    def remover(self, usuario: Usuario, caso_id: str, xid: str) -> dict:
        """Cadastro por engano: apaga a certidão e os alertas dela."""
        self.equipe.caso(usuario, caso_id)
        x, a = self.banco.t("certidoes"), self.banco.t("alertas")
        with self.banco.transacao() as c:
            r = self._linha(c, caso_id, xid)
            c.execute(delete(a).where(a.c.certidao_id == r.id))
            c.execute(delete(x).where(x.c.id == r.id))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="certidao.removida",
                                     caso_id=caso_id, detalhe={"certidao_id": xid, "fonte_id": r.fonte_id})
        return {"removida": True}

    def alertar_vencendo(self) -> int:
        """Agenda (a cada volta do trabalhador): a certidão ativa que vence em até 15 dias, de caso aberto, ganha UM
        alerta no caso e um e-mail para a equipe. Devolve quantos alertas saíram."""
        x, t, s = self.banco.t("certidoes"), self.banco.t("casos"), self.banco.t("status_caso")
        limite = (hoje() + timedelta(days=ALERTA_DIAS)).isoformat()
        pendente = and_(x.c.ativa == 1, x.c.alertada_em.is_(None), x.c.valida_ate <= limite)
        with self.banco.leitura() as c:
            ids = [r.id for r in c.execute(select(x.c.id).join(t, t.c.id == x.c.caso_id)
                                           .join(s, s.c.codigo == t.c.status)
                                           .where(and_(pendente, s.c.terminal == 0))
                                           .order_by(x.c.valida_ate).limit(LOTE_AGENDA))]
        avisos, agora = [], relogio.iso(relogio.agora())
        for xid in ids:
            with self.banco.transacao() as c:
                # troca CONDICIONAL: duas voltas do trabalhador nunca alertam a mesma certidão duas vezes
                if c.execute(update(x).where(and_(x.c.id == xid, pendente)).values(alertada_em=agora)).rowcount != 1:
                    continue
                r = c.execute(select(x).where(x.c.id == xid)).first()
                caso = c.execute(select(t).where(t.c.id == r.caso_id)).first()
                nome = (self.catalogo.get(r.fonte_id) or {}).get("nome", r.fonte_id)
                vencida = r.valida_ate < hoje().isoformat()
                texto = (f"a certidão \"{nome}\" {'venceu' if vencida else 'vence'} em {_br(r.valida_ate)}. "
                         "Peça uma nova e registre-a como substituta desta.")
                avisos.append(self.equipe.alertar(c, caso, "certidao", texto, "alta" if vencida else "media",
                                                  certidao_id=xid))
                self.auditoria.registrar(c, ator_tipo="sistema", ator_id=None, acao="certidao.alerta",
                                         caso_id=r.caso_id, detalhe={"certidao_id": xid, "valida_ate": r.valida_ate})
        self.equipe.enviar(avisos)
        return len(avisos)


# ------------------------------------------------------------------ leis citadas
class LeisVigiadas:
    def __init__(self, banco: Banco, auditoria: Auditoria, casos: Casos, contas: Contas, fila: Fila, fontes: dict,
                 leis: leis_infra.Leis | None):
        self.banco, self.auditoria, self.fila, self.fontes, self.leis = banco, auditoria, fila, fontes, leis
        self.equipe = _Equipe(banco, auditoria, casos, contas)
        self._indice_em = None             # quando o índice do leis-mcp foi atualizado (uma vez por dia)
        fila.registrar(TIPO_FILA, self._executar, self._desistir)
        fila.agenda(self.agendar_vencidos)

    def situacao(self) -> dict:
        if self.leis is None:
            return {"ligado": False, "explicacao": "A vigilância das leis está desligada neste computador (sem o uvx, "
                                                   "ou JURIDICO_LEIS=desligado)."}
        return {"ligado": True, "explicacao": "Toda semana, cada artigo de lei citado na análise de um caso aberto é "
                                              "lido de novo no MCP \"leis\". Só a URN da norma sai do computador."}

    # ------------------------------------------------------------------ o que está citado
    def _citadas(self, c, caso_id: str | None = None) -> dict[tuple[str, str], dict[str, list[str]]]:
        """(fonte, artigo) -> {caso_id: [códigos das afirmações]}: da análise MAIS RECENTE de cada caso aberto, só a
        afirmação com artigo e fonte de lei conferível no MCP "leis" (resposta 1: só as citadas nos casos)."""
        an, af = self.banco.t("analises"), self.banco.t("afirmacoes")
        t, s = self.banco.t("casos"), self.banco.t("status_caso")
        filtro = [s.c.terminal == 0, an.c.concluida_em.is_not(None), an.c.erro.is_(None)]
        if caso_id:
            filtro.append(t.c.id == caso_id)
        ultimas = (select(an.c.caso_id, func.max(an.c.versao).label("versao")).join(t, t.c.id == an.c.caso_id)
                   .join(s, s.c.codigo == t.c.status).where(and_(*filtro)).group_by(an.c.caso_id).subquery())
        linhas = c.execute(select(an.c.caso_id, af.c.codigo, af.c.fonte_id, af.c.artigo)
                           .join(ultimas, and_(ultimas.c.caso_id == an.c.caso_id, ultimas.c.versao == an.c.versao))
                           .join(af, af.c.analise_id == an.c.id).where(af.c.artigo.is_not(None))).all()
        saida: dict[tuple[str, str], dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
        for r in linhas:
            artigo = (r.artigo or "").strip()
            if artigo and leis_infra.conferivel(self.fontes.get(r.fonte_id or "")):
                saida[(r.fonte_id, artigo)][r.caso_id].append(r.codigo)
        return saida

    def listar(self, usuario: Usuario, caso_id: str) -> dict:
        self.equipe.caso(usuario, caso_id)
        lv = self.banco.t("leis_vigiadas")
        with self.banco.transacao() as c:
            self.equipe.registrar_acesso(c, usuario, caso_id, "leis")
            citadas = self._citadas(c, caso_id)
            linhas = {(r.fonte_id, r.artigo): r for r in c.execute(select(lv))} if citadas else {}
            alertas = self.equipe.nao_vistos(c, caso_id, "lei")
        saida = []
        for (fonte_id, artigo), casos in sorted(citadas.items()):
            r = linhas.get((fonte_id, artigo))
            situacao = r.situacao if r else "aguardando"
            saida.append({"fonte_id": fonte_id, "nome": self.fontes[fonte_id]["nome"], "artigo": artigo,
                          "afirmacoes": sorted(casos[caso_id]), "situacao": situacao,
                          "situacao_texto": SITUACOES_LEI[situacao], "motivo": r.motivo if r else None,
                          "erro": r.erro if r and situacao == "falhou" else None,
                          "ultima_em": r.ultima_em if r else None, "proxima_em": r.proxima_em if r else None})
        return {**self.situacao(), "leis": saida, "alertas": alertas}

    # ------------------------------------------------------------------ a leitura semanal (o trabalhador da fila)
    def agendar_vencidos(self) -> int:
        """Cadastra os artigos citados que ainda não têm linha e põe na fila os que venceram (sem leitura pendente)."""
        if self.leis is None:
            return 0
        lv = self.banco.t("leis_vigiadas")
        agora_dt = relogio.agora()
        agora, esquecido = relogio.iso(agora_dt), relogio.iso(agora_dt - PEDIDO_ESQUECIDO)
        with self.banco.leitura() as c:
            citadas = set(self._citadas(c))
            existentes = {(r.fonte_id, r.artigo) for r in c.execute(select(lv.c.fonte_id, lv.c.artigo))}
        for fonte_id, artigo in sorted(citadas - existentes):
            with self.banco.transacao() as c:
                if c.execute(select(lv.c.id).where(and_(lv.c.fonte_id == fonte_id, lv.c.artigo == artigo))).first():
                    continue                    # outra volta cadastrou no meio do caminho
                c.execute(insert(lv).values(id=str(uuid.uuid4()), fonte_id=fonte_id, artigo=artigo,
                                            situacao="aguardando", proxima_em=agora, criado_em=agora))
        livre = or_(lv.c.consulta_pedida_em.is_(None), lv.c.consulta_pedida_em < esquecido)
        vencido = and_(lv.c.proxima_em <= agora, livre)
        with self.banco.leitura() as c:
            linhas = [r for r in c.execute(select(lv.c.id, lv.c.fonte_id, lv.c.artigo).where(vencido)
                                           .order_by(lv.c.proxima_em)) if (r.fonte_id, r.artigo) in citadas]
        postas = 0
        for r in linhas[:LOTE_AGENDA]:
            with self.banco.transacao() as c:
                pegou = c.execute(update(lv).where(and_(lv.c.id == r.id, vencido)).values(
                    consulta_pedida_em=agora,
                    proxima_em=relogio.iso(agora_dt + timedelta(days=LEI_A_CADA_DIAS)))).rowcount
                if pegou == 1:
                    self.fila.por(c, TIPO_FILA, None, {"lei_id": r.id})
                    postas += 1
        return postas

    def _atualizar_indice(self) -> None:
        agora = relogio.agora()
        if self._indice_em is None or agora - self._indice_em >= ATUALIZAR_INDICE:
            self._indice_em = agora
            self.leis.atualizar_indice()

    def _executar(self, tarefa: Tarefa) -> None:
        lid = tarefa.carga.get("lei_id")
        lv = self.banco.t("leis_vigiadas")
        with self.banco.leitura() as c:
            r = c.execute(select(lv).where(lv.c.id == lid)).first()
        if r is None:
            return
        if self.leis is None:
            raise RuntimeError("a vigilância das leis está desligada neste computador")
        fonte = self.fontes.get(r.fonte_id)
        valores: dict = {"ultima_em": relogio.iso(relogio.agora()), "erro": None, "consulta_pedida_em": None}
        evento = None
        if not leis_infra.conferivel(fonte):
            valores.update(situacao="nao_conferivel", motivo="a fonte saiu do catálogo ou não é lei conferível")
        else:
            self._atualizar_indice()
            try:
                leituras = self.leis.conferir(fonte, r.artigo, flexivel=True)
            except leis_infra.LeisIndisponivel as e:
                raise TentarDeNovo(str(e)) from None
            except leis_infra.ArtigoInvalido as e:
                leituras = None
                valores.update(situacao="nao_conferivel", motivo=str(e)[:300])
            if leituras is not None:
                ruins = [x for x in leituras if not x.ok]
                impressao = leis_infra.impressao("\n\n".join(x.texto for x in leituras))
                motivo = ruins[0].motivo if ruins else None
                valores.update(situacao="problema" if ruins else "confere", motivo=motivo, impressao=impressao,
                               acervo=leituras[0].acervo if leituras else None,
                               capturada_em=leituras[0].capturada_em if leituras else None)
                nome = fonte["nome"]
                # conferia na última leitura que deu certo (uma falha de rede no meio não apaga essa memória)
                conferia = r.situacao == "confere" or (r.situacao == "falhou" and r.impressao and not r.motivo)
                if conferia and ruins:
                    evento = ("alta", f"{r.artigo} da {nome}, citado na análise deste caso, agora aparece com problema: "
                                      f"{motivo}. Confira antes de usar a análise.")
                elif conferia and r.impressao and impressao != r.impressao:
                    evento = ("media", f"a redação do {r.artigo} da {nome}, citado na análise deste caso, mudou na "
                                       "fonte. Confira se a análise ainda vale (sem revogação registrada não quer "
                                       "dizer vigente).")
        avisos = []
        with self.banco.transacao() as c:
            if c.execute(select(lv.c.id).where(lv.c.id == lid)).first() is None:
                return
            c.execute(update(lv).where(lv.c.id == lid).values(**valores))
            casos_afetados = 0
            if evento:
                t = self.banco.t("casos")
                for caso_id, codigos in sorted(self._citadas(c).get((r.fonte_id, r.artigo), {}).items()):
                    caso = c.execute(select(t).where(t.c.id == caso_id)).first()
                    texto = f"{evento[1]} (afirmação {', '.join(sorted(codigos))})"
                    avisos.append(self.equipe.alertar(c, caso, "lei", texto[0].upper() + texto[1:], evento[0],
                                                      lei_id=lid))
                    casos_afetados += 1
            self.auditoria.registrar(c, ator_tipo="sistema", ator_id=None, acao="lei.conferida", caso_id=None,
                                     detalhe={"lei_id": lid, "fonte_id": r.fonte_id, "artigo": r.artigo,
                                              "situacao": valores["situacao"], "mudou": bool(evento),
                                              "casos_alertados": casos_afetados, "tentativa": tarefa.tentativa})
        self.equipe.enviar(avisos)

    def _desistir(self, tarefa: Tarefa, erro: str) -> None:
        lid = tarefa.carga.get("lei_id")
        lv = self.banco.t("leis_vigiadas")
        with self.banco.transacao() as c:
            if c.execute(select(lv.c.id).where(lv.c.id == lid)).first() is None:
                return
            c.execute(update(lv).where(lv.c.id == lid).values(situacao="falhou", erro=erro[:300],
                                                              consulta_pedida_em=None,
                                                              ultima_em=relogio.iso(relogio.agora())))
            self.auditoria.registrar(c, ator_tipo="sistema", ator_id=None, acao="lei.conferencia_falhou",
                                     detalhe={"lei_id": lid, "tentativas": tarefa.tentativa})
