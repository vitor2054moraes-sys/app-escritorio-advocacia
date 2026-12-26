"""O resumo da manhã por e-mail (sessão 29): o que vence, o que está sem dono e o que chegou do Diário, para quem ligar.

- **Só sai com o e-mail do escritório configurado** (SMTP com TLS, `infra/mensagens.py`). Sem ele, a tela explica e não deixa ligar:
  um arquivo por dia na caixa de saída local não avisa ninguém.
- **O texto não leva nome de cliente, número de processo nem a descrição do prazo:** a caixa de e-mail fica fora do sistema. Vai o número
  interno do caso, a área e a data; o resto está na Agenda, atrás do login.
- De segunda a sexta, a partir das 7h de Brasília. Se o computador ligar às 9h, sai às 9h; depois das 20h, só no dia seguinte.
- Dia sem nada para avisar não manda e-mail.
- Cada um recebe os prazos por que responde e os que estão sem responsável; o administrador recebe todos.
- Um por dia: a marca é gravada antes do envio, com troca condicional, e desfeita se o envio falhar.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

from sqlalchemy import and_, delete, insert, or_, select, update

from ..infra import relogio
from ..infra.auditoria import Auditoria
from ..infra.banco import Banco
from ..infra.mensagens import Mensagem, Smtp
from .agenda import Agenda
from .calculos import FUSO_BRASILIA
from .contas import Contas, ErroConta, Usuario
from .intimacoes import Intimacoes

log = logging.getLogger("juridico")
DAS, ATE = 7, 20                                   # horas de Brasília
ESPERA_APOS_ERRO = timedelta(minutes=30)
LINHAS_MAX = 15
EQUIPE = ("admin", "advogado", "assistente")


def _br(iso: str) -> str:
    return date.fromisoformat(iso).strftime("%d/%m/%Y")


def montar(prazos: list[dict], novas: int, hoje: date) -> Mensagem | None:
    """O texto (sem destinatário). None = nada para avisar."""
    em_breve = (hoje + timedelta(days=7)).isoformat()

    def linha(p: dict) -> str:
        quem = p["responsavel"]["nome"] if p["responsavel"] else "SEM RESPONSÁVEL"
        interna = f"; data interna {_br(p['interno_em'])}" if p["interno_em"] else ""
        return f"- {_br(p['vencimento'])}: caso {p['caso']['numero']}, {p['area'] or 'sem área'} ({quem}{interna})"

    vistos: set[str] = set()
    blocos = []
    for titulo, serve in (
            ("Vencidos, ainda sem marcar como cumpridos", lambda p: p["situacao"] == "vencido"),
            ("Vencem hoje", lambda p: p["vencimento"] == hoje.isoformat()),
            ("Data interna hoje ou já passada", lambda p: p["interno_em"] is not None and p["interno_em"] <= hoje.isoformat()),
            ("Vencem nos próximos 7 dias", lambda p: p["vencimento"] <= em_breve),
            ("Sem responsável", lambda p: p["responsavel"] is None)):
        itens = [p for p in prazos if p["id"] not in vistos and serve(p)]
        if not itens:
            continue
        vistos |= {p["id"] for p in itens}
        resto = [f"- e mais {len(itens) - LINHAS_MAX}, na Agenda"] if len(itens) > LINHAS_MAX else []
        blocos.append("\n".join([f"{titulo} ({len(itens)}):", *[linha(p) for p in itens[:LINHAS_MAX]], *resto]))
    if novas:
        blocos.append(f"Publicações do Diário esperando leitura: {novas}.")
    if not blocos:
        return None
    n = len(vistos)
    partes = [f"{n} prazo{'s' if n != 1 else ''}"] if n else []
    if novas:
        partes.append(f"{novas} publicaç{'ões' if novas != 1 else 'ão'}")
    fim = ("Os detalhes estão na Agenda, dentro do sistema. Este e-mail não leva nome de cliente nem número de processo. Para parar de "
           "receber, desligue o resumo na Agenda.")
    return Mensagem("", f"Hoje: {' e '.join(partes)}", "\n\n".join([*blocos, fim]))


class Resumo:
    def __init__(self, banco: Banco, auditoria: Auditoria, contas: Contas, agenda: Agenda, intimacoes: Intimacoes, entregador, fila=None):
        self.banco, self.auditoria, self.contas = banco, auditoria, contas
        self.agenda, self.intimacoes, self.entregador = agenda, intimacoes, entregador
        self._nao_antes = {}                       # usuario_id → quando tentar de novo (só na memória: reiniciar tenta já)
        if fila is not None:
            fila.agenda(self.rodar)

    @property
    def tem_email(self) -> bool:
        return isinstance(self.entregador, Smtp)

    def situacao(self, usuario: Usuario) -> dict:
        r = self.banco.t("resumos_diarios")
        with self.banco.leitura() as c:
            ativo = c.execute(select(r.c.ativo).where(r.c.usuario_id == usuario.id)).scalar()
        return {"ligado": bool(ativo), "tem_email": self.tem_email}

    def ligar(self, usuario: Usuario, ligar: bool) -> dict:
        if usuario.papel not in EQUIPE:
            raise ErroConta("o resumo é só para a equipe do escritório")
        if ligar and not self.tem_email:
            raise ErroConta("o e-mail do escritório ainda não está configurado: sem ele, o resumo não tem como sair")
        r = self.banco.t("resumos_diarios")
        with self.banco.transacao() as c:
            c.execute(delete(r).where(r.c.usuario_id == usuario.id))
            if ligar:
                c.execute(insert(r).values(usuario_id=usuario.id, ativo=1, ultimo_dia=None))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="resumo.ligado" if ligar else "resumo.desligado")
        return self.situacao(usuario)

    def rodar(self) -> int:
        """Chamado a cada volta da fila (30 s). Devolve 0: não põe tarefa na fila."""
        agora = relogio.agora()
        em_brasilia = agora + FUSO_BRASILIA
        if not self.tem_email or em_brasilia.weekday() >= 5 or not DAS <= em_brasilia.hour < ATE:
            return 0
        hoje, r = em_brasilia.date(), self.banco.t("resumos_diarios")
        with self.banco.leitura() as c:
            quem = c.execute(select(r.c.usuario_id, r.c.ultimo_dia).where(
                and_(r.c.ativo == 1, or_(r.c.ultimo_dia.is_(None), r.c.ultimo_dia < hoje.isoformat())))).all()
        for x in quem:
            if self._nao_antes.get(x.usuario_id, agora) <= agora:
                self._um(x.usuario_id, x.ultimo_dia, hoje, agora)
        return 0

    def _um(self, usuario_id: str, antes: str | None, hoje: date, agora) -> None:
        r = self.banco.t("resumos_diarios")
        pessoa = self.contas.para_resumo(usuario_id)
        with self.banco.transacao() as c:          # quem marcar primeiro manda: dois processos nunca mandam o mesmo dia
            if c.execute(update(r).where(and_(r.c.usuario_id == usuario_id, r.c.ultimo_dia.is_(None) if antes is None else r.c.ultimo_dia == antes))
                         .values(ultimo_dia=hoje.isoformat())).rowcount != 1:
                return
        if pessoa is None:                         # conta desativada ou que virou cliente
            return
        usuario, email = pessoa
        try:
            prazos = [p for p in self.agenda.ver(usuario)["prazos"]
                      if usuario.papel == "admin" or p["responsavel"] is None or p["responsavel"]["id"] == usuario.id]
            m = montar(prazos, self.intimacoes.novas(usuario), hoje)
            if m is not None:
                self.entregador.enviar(Mensagem(email, m.assunto, m.corpo))
        except Exception:  # noqa: BLE001 — o motivo vai para o registro, sem o endereço nem o conteúdo
            log.exception("o resumo da manhã não saiu; nova tentativa em %s", ESPERA_APOS_ERRO)
            self._nao_antes[usuario_id] = agora + ESPERA_APOS_ERRO
            with self.banco.transacao() as c:
                c.execute(update(r).where(r.c.usuario_id == usuario_id).values(ultimo_dia=antes))
            return
        self._nao_antes.pop(usuario_id, None)
        if m is not None:
            with self.banco.transacao() as c:
                self.auditoria.registrar(c, ator_tipo="sistema", ator_id=None, acao="resumo.enviado", detalhe={"usuario_id": usuario_id})
