"""A agenda do escritório (sessão 27): os prazos de todos os casos que a pessoa vê, numa lista só, do mais urgente ao menos.

Até aqui, o prazo ficava dentro do caso: quem tem 40 casos precisava abrir 40 telas para saber o que vence amanhã.

- Entram os prazos ainda não cumpridos dos casos em aberto, e as certidões que vencem nos próximos 30 dias.
- **O vencido não some:** fica no topo, em vermelho, até alguém marcar como cumprido. Marcar guarda quem e quando, e tem volta.
- **Todo prazo tem um responsável** (sessão 29): quem a equipe escolheu ou, sem escolha, o advogado do caso. Conta desativada ou que deixou de
  ver o caso não responde por ele: o prazo aparece como "sem responsável", que é o que precisa ser visto.
- **A data interna** é a que o escritório se impõe, antes da fatal. Ela não muda o vencimento nem a situação: vira um aviso a mais.
- A situação (urgente = menos de 5 dias úteis) usa o mesmo calendário e a mesma conta da calculadora do módulo 5.
- O arquivo para o Google Agenda ou o Outlook (`dominio/ics.py`) leva só o número interno do caso e a área.
"""
from __future__ import annotations

import json
import uuid
from datetime import date, timedelta

from sqlalchemy import and_, insert, or_, select, update

from ..dominio import ics
from ..dominio.papeis import pode_ver_caso
from ..infra import cofre, relogio
from ..infra.auditoria import Auditoria
from ..infra.banco import Banco
from .calculos import Calculos, hoje_brasilia
from .casos import Casos
from .contas import ErroConta, Usuario

CERTIDAO_DIAS = 30
LISTA_MAX = 1000
EQUIPE = ("admin", "advogado", "assistente")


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

    def _pessoas(self, c) -> dict[str, dict]:
        """A equipe com conta ativa: {id: nome, papel, áreas}."""
        u, a = self.banco.t("usuarios"), self.banco.t("advogado_areas")
        areas: dict[str, set] = {}
        for r in c.execute(select(a.c.usuario_id, a.c.area_codigo)):
            areas.setdefault(r.usuario_id, set()).add(r.area_codigo)
        return {r.id: {"id": r.id, "nome": r.nome, "papel": r.papel, "areas": areas.get(r.id, set())}
                for r in c.execute(select(u.c.id, u.c.nome, u.c.papel).where(and_(u.c.ativo == 1, u.c.papel.in_(EQUIPE))))}

    @staticmethod
    def _responde(pessoas: dict[str, dict], uid: str | None, area: str | None, advogado_id: str | None) -> dict | None:
        x = pessoas.get(uid)
        return x if x is not None and pode_ver_caso(x["papel"], x["id"], x["areas"], area, advogado_id) else None

    def _prazos(self, usuario: Usuario) -> tuple[list[dict], list[dict], bool]:
        p, x, t = (self.banco.t(n) for n in ("prazos", "certidoes", "casos"))
        hoje = hoje_brasilia()
        with self.banco.leitura() as c:
            meus = self._casos(c, usuario)
            pessoas = self._pessoas(c)
            prazos = c.execute(select(p.c.id, p.c.vencimento, p.c.rito, p.c.dias, p.c.resultado_cifrado, p.c.responsavel_id, p.c.interno_em,
                                      t.c.id.label("caso_id"), t.c.numero_interno, t.c.area_codigo, t.c.advogado_id)
                               .select_from(p.join(t, t.c.id == p.c.caso_id))
                               .where(and_(meus, p.c.cumprido_em.is_(None))).order_by(p.c.vencimento, p.c.id)
                               .limit(LISTA_MAX + 1)).all()
            certidoes = c.execute(select(x.c.id, x.c.valida_ate, x.c.fonte_id, t.c.id.label("caso_id"), t.c.numero_interno,
                                         t.c.area_codigo).select_from(x.join(t, t.c.id == x.c.caso_id))
                                  .where(and_(meus, x.c.ativa == 1,
                                              x.c.valida_ate <= (hoje + timedelta(days=CERTIDAO_DIAS)).isoformat()))
                                  .order_by(x.c.valida_ate, x.c.id).limit(LISTA_MAX)).all()
        itens = []
        for r in prazos[:LISTA_MAX]:
            escolhido = self._responde(pessoas, r.responsavel_id, r.area_codigo, r.advogado_id)
            dono = escolhido or self._responde(pessoas, r.advogado_id, r.area_codigo, r.advogado_id)
            itens.append(self.calculos._com_situacao({
                "id": r.id, "vencimento": r.vencimento, "caso": {"id": r.caso_id, "numero": r.numero_interno},
                "area": r.area_codigo, "rito": r.rito, "dias": r.dias,
                "responsavel": {"id": dono["id"], "nome": dono["nome"], "escolhido": escolhido is not None} if dono else None,
                "interno_em": r.interno_em, "interno_atrasado": r.interno_em is not None and r.interno_em < hoje.isoformat(),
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
                "sem_responsavel": sum(1 for x in prazos if x["responsavel"] is None), "ha_mais": ha_mais}

    # ------------------------------------------------------------------ responsável e data interna (sessão 29)
    def _um(self, c, usuario: Usuario, prazo_id: str):
        """(prazo, caso) que a pessoa pode ver; senão, o mesmo erro de "não existe"."""
        p, t = self.banco.t("prazos"), self.banco.t("casos")
        r = c.execute(select(p.c.id, p.c.caso_id, p.c.vencimento, p.c.cumprido_em, p.c.responsavel_id, p.c.interno_em)
                      .where(p.c.id == prazo_id)).first()
        caso = c.execute(select(t).where(t.c.id == r.caso_id)).first() if r else None
        if r is None or usuario.papel == "cliente" or not Casos._permitido(usuario, caso):
            raise PrazoNaoEncontrado("prazo não encontrado")
        return r, caso

    def _podem_responder(self, c, caso) -> dict[str, dict]:
        """Quem vê o caso. Conta de exemplo só responde por caso de exemplo: apagar os exemplos não pode mexer em prazo real."""
        x = self.banco.t("dados_exemplo")
        de_exemplo = {(r.tabela, r.id) for r in c.execute(select(x.c.tabela, x.c.id).where(x.c.tabela.in_(("casos", "usuarios"))))}
        pessoas = self._pessoas(c)
        return {k: v for k, v in pessoas.items() if self._responde(pessoas, k, caso.area_codigo, caso.advogado_id)
                and (("casos", caso.id) in de_exemplo or ("usuarios", k) not in de_exemplo)}

    def equipe_do_prazo(self, usuario: Usuario, prazo_id: str) -> dict:
        with self.banco.leitura() as c:
            r, caso = self._um(c, usuario, prazo_id)
            podem = self._podem_responder(c, caso)
        return {"pessoas": [{"id": x["id"], "nome": x["nome"], "papel": x["papel"]} for x in sorted(podem.values(), key=lambda x: x["nome"].casefold())],
                "advogado_do_caso": podem[caso.advogado_id]["nome"] if caso.advogado_id in podem else None,
                "responsavel_id": r.responsavel_id if r.responsavel_id in podem else None,
                "interno_em": r.interno_em, "vencimento": r.vencimento}

    def definir(self, usuario: Usuario, prazo_id: str, responsavel_id: str | None, interno_em: date | None) -> dict:
        """Quem responde pelo prazo (None = o advogado do caso) e a data interna (None = sem)."""
        p = self.banco.t("prazos")
        interno = interno_em.isoformat() if interno_em else None
        with self.banco.transacao() as c:
            r, caso = self._um(c, usuario, prazo_id)
            if r.cumprido_em is not None:
                raise ErroConta("este prazo já foi marcado como cumprido")
            if responsavel_id is not None and responsavel_id not in self._podem_responder(c, caso):
                raise ErroConta("essa pessoa não pode responder por este prazo: ela não vê o caso ou a conta está desativada")
            if interno is not None and interno != r.interno_em:      # a que já estava gravada pode ter passado
                if interno > r.vencimento:
                    raise ErroConta("a data interna precisa ser até o dia do vencimento")
                if interno_em < hoje_brasilia():
                    raise ErroConta("a data interna não pode estar no passado")
            if (responsavel_id, interno) != (r.responsavel_id, r.interno_em):
                c.execute(update(p).where(p.c.id == prazo_id).values(responsavel_id=responsavel_id, interno_em=interno))
                self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, caso_id=r.caso_id, acao="prazo.responsavel",
                                         detalhe={"prazo_id": prazo_id, "responsavel_id": responsavel_id, "interno_em": interno})
        return {"id": prazo_id, "responsavel_id": responsavel_id, "interno_em": interno}

    def cumprir(self, usuario: Usuario, prazo_id: str, cumprido: bool) -> dict:
        p = self.banco.t("prazos")
        with self.banco.transacao() as c:
            r, _ = self._um(c, usuario, prazo_id)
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
        compromissos = []
        for x in prazos:
            area = f"Área: {areas.get(x['area'], x['area'] or 'sem área')}."
            vence = date.fromisoformat(x["vencimento"])
            compromissos.append(ics.Compromisso(x["id"], vence, f"Prazo — caso {x['caso']['numero']}",
                                                f"{area} Confira a memória de cálculo no sistema."))
            if x["interno_em"] and x["interno_em"] != x["vencimento"]:
                compromissos.append(ics.Compromisso(f"{x['id']}-interna", date.fromisoformat(x["interno_em"]),
                                                    f"Data interna — caso {x['caso']['numero']}", f"{area} O prazo vence em {vence:%d/%m/%Y}.", (1,)))
        return ics.gerar(compromissos, agora)
