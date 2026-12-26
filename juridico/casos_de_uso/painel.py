"""O painel do escritório (sessão 30, só o administrador): o que atrasou, o que parou e quem está com o quê.

Tudo sai do que o banco já grava; nada novo é registrado para medir. Os casos de exemplo ficam de fora. Cada número diz o que conta:
- **prazo em dia** = marcado como cumprido até o dia do vencimento. Quem cumpre e só marca depois aparece como atrasado: o sistema só sabe
  o que foi marcado;
- **caso parado** = em aberto, sem mudança de etapa, documento, prazo, publicação tratada ou mensagem há mais de `PARADO_DIAS` dias. Abrir
  o caso não conta como movimento;
- **primeira resposta** = da criação do caso até a primeira mensagem do advogado ao cliente pelo sistema. Conversa por fora não aparece.
"""
from __future__ import annotations

from datetime import date, timedelta
from statistics import median

from sqlalchemy import and_, func, select

from ..infra import relogio
from ..infra.banco import Banco
from .agenda import Agenda
from .calculos import FUSO_BRASILIA, hoje_brasilia
from .contas import ErroConta, Usuario

PERIODO_DIAS = 90
PARADO_DIAS = 15
PARADOS_NA_TELA = 20


class SoAdministrador(ErroConta):
    status_http = 403


def _dia(iso: str) -> date:
    return (relogio.de_iso(iso) + FUSO_BRASILIA).date()


class Painel:
    def __init__(self, banco: Banco, agenda: Agenda):
        self.banco, self.agenda = banco, agenda

    def ver(self, usuario: Usuario) -> dict:
        if usuario.papel != "admin":
            raise SoAdministrador("só o administrador vê o painel")
        b = self.banco
        t, st, h, d, p, e, i, x = (b.t(n) for n in ("casos", "status_caso", "historico_status", "documentos", "prazos", "envios_cliente",
                                                    "intimacoes", "dados_exemplo"))
        hoje = hoje_brasilia()
        desde = hoje - timedelta(days=PERIODO_DIAS)
        with b.leitura() as c:
            fora = {r.id for r in c.execute(select(x.c.id).where(x.c.tabela == "casos"))}
            fechados = {r.codigo for r in c.execute(select(st.c.codigo).where(st.c.terminal == 1))}
            casos = {r.id: r for r in c.execute(select(t.c.id, t.c.numero_interno, t.c.area_codigo, t.c.status, t.c.criado_em, t.c.atualizado_em))
                     if r.id not in fora}
            ultimo = {k: r.atualizado_em for k, r in casos.items()}
            for coluna, caso in ((h.c.em, h.c.caso_id), (d.c.enviado_em, d.c.caso_id), (p.c.calculado_em, p.c.caso_id),
                                 (p.c.cumprido_em, p.c.caso_id), (e.c.enviado_em, e.c.caso_id), (i.c.tratada_em, i.c.caso_id)):
                for r in c.execute(select(caso.label("caso"), func.max(coluna).label("em")).where(and_(coluna.is_not(None), caso.is_not(None)))
                                   .group_by(caso)):
                    if r.caso in ultimo:                          # as datas do banco são ISO em UTC: comparam como texto
                        ultimo[r.caso] = max(ultimo[r.caso], r.em)
            cumpridos = [r for r in c.execute(select(p.c.caso_id, p.c.vencimento, p.c.cumprido_em).where(p.c.cumprido_em.is_not(None)))
                         if r.caso_id in casos and _dia(r.cumprido_em) >= desde]
            respostas = {r.caso_id: r.em for r in c.execute(select(e.c.caso_id, func.min(e.c.enviado_em).label("em")).group_by(e.c.caso_id))
                         if r.caso_id in casos}
        abertos = [r for r in casos.values() if r.status not in fechados]
        agenda = self.agenda.ver(usuario)
        prazos = [q for q in agenda["prazos"] if q["caso"]["id"] in casos]
        parados = [(dias, r) for r in abertos if (dias := (hoje - _dia(ultimo[r.id])).days) > PARADO_DIAS]
        parados.sort(key=lambda par: (-par[0], par[1].numero_interno))
        tempos = [(relogio.de_iso(em) - relogio.de_iso(casos[k].criado_em)).total_seconds() / 86400
                  for k, em in respostas.items() if _dia(em) >= desde]
        em_dia = sum(1 for r in cumpridos if _dia(r.cumprido_em).isoformat() <= r.vencimento)
        return {
            "hoje": hoje.isoformat(), "periodo_dias": PERIODO_DIAS, "parado_dias": PARADO_DIAS, "exemplos_fora": len(fora),
            "prazos": {"em_dia": em_dia, "depois": len(cumpridos) - em_dia, "vencidos": sum(1 for q in prazos if q["situacao"] == "vencido"),
                       "abertos": len(prazos), "sem_responsavel": sum(1 for q in prazos if q["responsavel"] is None),
                       "ha_mais": agenda["ha_mais"]},
            "pessoas": self._pessoas(prazos, hoje),
            "casos": {"abertos": len(abertos), "novos": sum(1 for r in casos.values() if _dia(r.criado_em) >= desde),
                      "sem_resposta": sum(1 for r in abertos if r.id not in respostas)},
            "areas": self._areas(abertos),
            "parados": {"total": len(parados), "lista": [{"id": r.id, "numero": r.numero_interno, "area": r.area_codigo, "status": r.status, "dias": dias}
                                                          for dias, r in parados[:PARADOS_NA_TELA]]},
            "resposta": {"casos": len(tempos), "mediana_dias": round(median(tempos), 1) if tempos else None}}

    @staticmethod
    def _areas(abertos) -> list[dict]:
        n: dict[str | None, int] = {}
        for r in abertos:
            n[r.area_codigo] = n.get(r.area_codigo, 0) + 1
        return [{"area": k, "casos": v} for k, v in sorted(n.items(), key=lambda kv: (-kv[1], kv[0] or ""))]

    @staticmethod
    def _pessoas(prazos: list[dict], hoje: date) -> list[dict]:
        ate = (hoje + timedelta(days=7)).isoformat()
        por: dict[str | None, dict] = {}
        for q in prazos:
            dono = q["responsavel"] or {"id": None, "nome": None}
            x = por.setdefault(dono["id"], {"nome": dono["nome"], "abertos": 0, "vencidos": 0, "em_7_dias": 0})
            x["abertos"] += 1
            if q["situacao"] == "vencido":
                x["vencidos"] += 1
            elif q["vencimento"] <= ate:
                x["em_7_dias"] += 1
        return sorted(por.values(), key=lambda x: (x["nome"] is not None, -x["vencidos"], -x["abertos"], x["nome"] or ""))
