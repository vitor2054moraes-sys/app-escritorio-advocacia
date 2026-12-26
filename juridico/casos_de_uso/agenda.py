"""A agenda do escritório (sessão 27): os prazos de todos os casos que a pessoa vê, numa lista só, do mais urgente ao menos.

Até aqui, o prazo ficava dentro do caso: quem tem 40 casos precisava abrir 40 telas para saber o que vence amanhã.

- Entram os prazos ainda não cumpridos dos casos em aberto, e as certidões que vencem nos próximos 30 dias.
- **O vencido não some:** fica no topo, em vermelho, até alguém marcar como cumprido. Marcar guarda quem e quando, e tem volta.
- A situação (urgente = menos de 5 dias úteis) usa o mesmo calendário e a mesma conta da calculadora do módulo 5.
- O arquivo para o Google Agenda ou o Outlook (`dominio/ics.py`) leva só o número interno do caso e a área.
"""
from __future__ import annotations

import json
import uuid
from datetime import date, timedelta

from sqlalchemy import and_, insert, or_, select, update

from ..dominio import ics
from ..infra import cofre, relogio
from ..infra.auditoria import Auditoria
from ..infra.banco import Banco
from .calculos import Calculos, hoje_brasilia
from .casos import Casos
from .contas import ErroConta, Usuario

CERTIDAO_DIAS = 30
LISTA_MAX = 1000


class PrazoNaoEncontrado(ErroConta):
    status_http = 404


class Agenda:
    def __init__(self, banco: Banco, auditoria: Auditoria, casos: Casos, calculos: Calculos):
        self.banco, self.auditoria, self.casos, self.calculos = banco, auditoria, casos, calculos

    def _casos(self, c, usuario: Usuario):
        """A condição (SQL) dos casos em aberto que a pessoa vê, igual à de `Casos.listar`."""
        t, s = self.banco.t("casos"), self.banco.t("status_caso")
        abertos = t.c.status.in_(select(s.c.codigo).where(s.c.terminal == 0))
        if usuario.papel == "admin":
            return abertos
        if usuario.papel not in ("advogado", "assistente"):
            return and_(abertos, t.c.id.is_(None))
        cond = [t.c.advogado_id == usuario.id]
        if usuario.areas:
            cond.append(t.c.area_codigo.in_(sorted(usuario.areas)))
        if usuario.papel == "advogado":
            cond.append(t.c.area_codigo.is_(None))
        return and_(abertos, or_(*cond))

    def _prazos(self, usuario: Usuario) -> tuple[list[dict], list[dict], bool]:
        p, x, t, u = (self.banco.t(n) for n in ("prazos", "certidoes", "casos", "usuarios"))
        hoje = hoje_brasilia()
        with self.banco.leitura() as c:
            meus = self._casos(c, usuario)
            prazos = c.execute(select(p.c.id, p.c.vencimento, p.c.rito, p.c.dias, p.c.resultado_cifrado, t.c.id.label("caso_id"),
                                      t.c.numero_interno, t.c.area_codigo, u.c.nome.label("advogado"))
                               .select_from(p.join(t, t.c.id == p.c.caso_id).outerjoin(u, u.c.id == t.c.advogado_id))
                               .where(and_(meus, p.c.cumprido_em.is_(None))).order_by(p.c.vencimento, p.c.id)
                               .limit(LISTA_MAX + 1)).all()
            certidoes = c.execute(select(x.c.id, x.c.valida_ate, x.c.fonte_id, t.c.id.label("caso_id"), t.c.numero_interno,
                                         t.c.area_codigo).select_from(x.join(t, t.c.id == x.c.caso_id))
                                  .where(and_(meus, x.c.ativa == 1,
                                              x.c.valida_ate <= (hoje + timedelta(days=CERTIDAO_DIAS)).isoformat()))
                                  .order_by(x.c.valida_ate, x.c.id).limit(LISTA_MAX)).all()
        itens = []
        for r in prazos[:LISTA_MAX]:
            itens.append(self.calculos._com_situacao({
                "id": r.id, "vencimento": r.vencimento, "caso": {"id": r.caso_id, "numero": r.numero_interno},
                "area": r.area_codigo, "advogado": r.advogado, "rito": r.rito, "dias": r.dias,
                "descricao": json.loads(cofre.abrir_texto(r.resultado_cifrado)).get("descricao")}))
        vencendo = [{"id": r.id, "tipo": r.fonte_id, "valida_ate": r.valida_ate,
                     "dias": (date.fromisoformat(r.valida_ate) - hoje).days,
                     "caso": {"id": r.caso_id, "numero": r.numero_interno}, "area": r.area_codigo} for r in certidoes]
        return itens, vencendo, len(prazos) > LISTA_MAX

    def ver(self, usuario: Usuario, nomes_certidao: dict[str, str] | None = None) -> dict:
        prazos, certidoes, ha_mais = self._prazos(usuario)
        for x in certidoes:
            x["nome"] = (nomes_certidao or {}).get(x["tipo"], x["tipo"])
        contagem = {k: sum(1 for x in prazos if x["situacao"] == k) for k in ("vencido", "urgente", "no_prazo")}
        return {"hoje": hoje_brasilia().isoformat(), "contagem": contagem, "prazos": prazos, "certidoes": certidoes,
                "ha_mais": ha_mais}

    def cumprir(self, usuario: Usuario, prazo_id: str, cumprido: bool) -> dict:
        p, t = self.banco.t("prazos"), self.banco.t("casos")
        with self.banco.transacao() as c:
            r = c.execute(select(p.c.id, p.c.caso_id).where(p.c.id == prazo_id)).first()
            caso = c.execute(select(t).where(t.c.id == r.caso_id)).first() if r else None
            if r is None or usuario.papel == "cliente" or not Casos._permitido(usuario, caso):
                raise PrazoNaoEncontrado("prazo não encontrado")
            # troca condicional: quem marcou primeiro fica registrado, um segundo clique não troca o nome nem a hora
            n = c.execute(update(p).where(and_(p.c.id == prazo_id, p.c.cumprido_em.is_(None) if cumprido
                                               else p.c.cumprido_em.is_not(None)))
                          .values(cumprido_em=relogio.iso(relogio.agora()) if cumprido else None,
                                  cumprido_por=usuario.id if cumprido else None)).rowcount
            if n:
                self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, caso_id=r.caso_id,
                                         acao="prazo.cumprido" if cumprido else "prazo.reaberto", detalhe={"prazo_id": prazo_id})
        return {"id": prazo_id, "cumprido": cumprido}

    def arquivo(self, usuario: Usuario, areas: dict[str, str]) -> str:
        prazos, _, _ = self._prazos(usuario)
        agora = relogio.agora()
        with self.banco.transacao() as c:             # os prazos saem do sistema: fica registrado
            c.execute(insert(self.banco.t("acessos")).values(
                id=str(uuid.uuid4()), usuario_tipo="usuario", usuario_id=usuario.id, caso_id=None, recurso="agenda",
                acao="exportar", em=relogio.iso(agora)))
        return ics.gerar([ics.Compromisso(
            x["id"], date.fromisoformat(x["vencimento"]), f"Prazo — caso {x['caso']['numero']}",
            f"Área: {areas.get(x['area'], x['area'] or 'sem área')}. Confira a memória de cálculo no sistema.")
            for x in prazos], agora)
