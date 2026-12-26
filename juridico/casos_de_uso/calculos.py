"""Módulo 5 (sessão 13): prazos e cálculos guardados no caso.

- Quem calcula: a equipe que vê o caso (administrador, advogado da área, assistente). O cliente não usa a calculadora:
  o que chega a ele é a mensagem do advogado (módulo 4).
- Cada cálculo fica no caso, CIFRADO (entrada, memória e alertas); em claro só o rito, os dias e o vencimento do prazo
  (a lista dos vencimentos e a urgência não precisam abrir o cofre).
- Auditoria: quem calculou e o quê (rito, dias, regime), nunca valores.
- A conta é do domínio (`dominio/prazos.py`, `dominio/correcao.py`); aqui só entram as fontes guardadas (feriados e
  séries) e as permissões.
"""
from __future__ import annotations

import json
import uuid
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import insert, select

from ..dominio import correcao, prazos
from ..infra import cofre, relogio
from ..infra.auditoria import Auditoria
from ..infra.banco import Banco
from ..infra.fontes_publicas import FonteIndisponivel, FontesPublicas
from .casos import Casos
from .contas import ErroConta, Usuario

FUSO_BRASILIA = timedelta(hours=-3)


class FonteForaDoAr(ErroConta):
    status_http = 503


def hoje_brasilia() -> date:
    return (relogio.agora() + FUSO_BRASILIA).date()


class Calculos:
    def __init__(self, banco: Banco, auditoria: Auditoria, casos: Casos, fontes: FontesPublicas):
        self.banco = banco
        self.auditoria = auditoria
        self.casos = casos
        self.fontes = fontes

    # ------------------------------------------------------------------ quem pode
    def _caso(self, usuario: Usuario, caso_id: str):
        t = self.banco.t("casos")
        with self.banco.leitura() as c:
            caso = c.execute(select(t).where(t.c.id == caso_id)).first()
        if usuario.papel == "cliente" or not Casos._permitido(usuario, caso):
            raise self.casos._negar(usuario, caso_id, caso is not None)
        return caso

    def opcoes(self, usuario: Usuario, caso_id: str) -> dict:
        caso = self._caso(usuario, caso_id)
        return {
            "ritos": [{"codigo": r.codigo, "nome": r.nome, "base": r.base} for r in prazos.RITOS.values()],
            "eventos": [{"codigo": k, "nome": v} for k, v in prazos.EVENTOS.items()],
            "excecoes_cpp": [{"codigo": k, "nome": v} for k, v in prazos.EXCECOES_CPP.items()],
            "regimes": [{"codigo": k, "nome": v} for k, v in correcao.REGIMES.items()],
            "regime_padrao": correcao.regime_da_area(caso.area_codigo),
            "rito_padrao": "clt" if caso.area_codigo == "trabalhista" else "cpp" if caso.area_codigo == "penal" else "cpc",
            "evento_padrao": "diario",
        }

    # ------------------------------------------------------------------ prazo
    def prazo(self, usuario: Usuario, caso_id: str, *, rito: str, evento: str, data_evento: date, dias: int,
              data_ciencia: date | None = None, em_dobro: bool = False, excecao_cpp: str | None = None,
              descricao: str | None = None) -> dict:
        self._caso(usuario, caso_id)
        # os anos que a conta pode atravessar: o do evento, o seguinte e mais um a cada ~250 dias de prazo
        anos = list(range(data_evento.year, data_evento.year + 2 + (dias * (2 if em_dobro else 1)) // 250))
        try:
            feriados = self.fontes.feriados(anos)
        except FonteIndisponivel as e:
            raise FonteForaDoAr(f"a BrasilAPI (feriados) não respondeu ({e}): tente de novo em instantes") from e
        cal = prazos.Calendario(feriados.get)
        try:
            r = prazos.calcular(rito, evento, data_evento, dias, cal, data_ciencia=data_ciencia, em_dobro=em_dobro,
                                excecao_cpp=excecao_cpp)
        except prazos.ErroPrazo as e:
            raise ErroConta(str(e)) from e
        resultado = r.para_dict()
        resultado["descricao"] = (descricao or "").strip()[:200] or None
        resultado["entrada"] = {"data_evento": data_evento.isoformat(),
                                "data_ciencia": data_ciencia.isoformat() if data_ciencia else None,
                                "em_dobro": em_dobro, "excecao_cpp": excecao_cpp}
        resultado["feriados_considerados"] = sorted(
            {x["data"] for x in resultado["memoria"] if "feriado nacional" in x["texto"]})
        pid, agora = str(uuid.uuid4()), relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            c.execute(insert(self.banco.t("prazos")).values(
                id=pid, caso_id=caso_id, rito=rito, evento=evento, dias=dias, vencimento=r.vencimento.isoformat(),
                resultado_cifrado=cofre.proteger_texto(json.dumps(resultado, ensure_ascii=False)),
                calculado_por=usuario.id, calculado_em=agora))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="prazo.calculado",
                                     caso_id=caso_id, detalhe={"rito": rito, "evento": evento, "dias": dias,
                                                               "em_dobro": em_dobro, "excecao_cpp": excecao_cpp})
        return self._com_situacao({"id": pid, "tipo": "prazo", "calculado_em": agora, **resultado})

    def _com_situacao(self, p: dict) -> dict:
        venc = date.fromisoformat(p["vencimento"])
        hoje = hoje_brasilia()
        try:
            feriados = self.fontes.feriados(list(range(hoje.year, venc.year + 1))) if venc >= hoje else {}
        except FonteIndisponivel:
            feriados = {}       # a situação é um aviso a mais; sem calendário, conta só os fins de semana
        cal = prazos.Calendario(feriados.get)
        if venc < hoje:
            p.update({"situacao": "vencido", "dias_uteis_restantes": 0})
        else:
            restantes = cal.uteis_entre(hoje, venc)
            p.update({"situacao": "urgente" if restantes < prazos.DIAS_URGENTE else "no_prazo",
                      "dias_uteis_restantes": restantes})
        return p

    # ------------------------------------------------------------------ correção e juros
    def correcao(self, usuario: Usuario, caso_id: str, *, valor: Decimal, data_inicial: date, data_final: date,
                 regime: str | None = None, data_juros: date | None = None, data_ajuizamento: date | None = None,
                 descricao: str | None = None) -> dict:
        caso = self._caso(usuario, caso_id)
        regime = regime or correcao.regime_da_area(caso.area_codigo)
        try:
            precisa = correcao.series_necessarias(regime, data_inicial, data_final, data_ajuizamento)
            lista = correcao.meses(data_inicial, data_final)
        except correcao.ErroCorrecao as e:
            raise ErroConta(str(e)) from e
        series = {}
        for chave in sorted(precisa):
            try:
                series[chave] = self.fontes.serie_mensal(correcao.SERIES[chave], lista)
            except FonteIndisponivel as e:
                raise FonteForaDoAr(f"o Banco Central ({correcao.NOMES_SERIE[chave]}) não respondeu ({e}): tente "
                                    "de novo em instantes") from e
        try:
            resultado = correcao.calcular(valor, data_inicial, data_final, regime, series, data_juros=data_juros,
                                          data_ajuizamento=data_ajuizamento)
        except correcao.ErroCorrecao as e:
            raise ErroConta(str(e)) from e
        resultado["descricao"] = (descricao or "").strip()[:200] or None
        cid, agora = str(uuid.uuid4()), relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            c.execute(insert(self.banco.t("calculos")).values(
                id=cid, caso_id=caso_id, regime=regime,
                resultado_cifrado=cofre.proteger_texto(json.dumps(resultado, ensure_ascii=False)),
                calculado_por=usuario.id, calculado_em=agora))
            self.auditoria.registrar(c, ator_tipo="usuario", ator_id=usuario.id, acao="correcao.calculada",
                                     caso_id=caso_id, detalhe={"regime": regime, "meses": resultado["meses"]})
        return {"id": cid, "tipo": "correcao", "calculado_em": agora, **resultado}

    # ------------------------------------------------------------------ lista do caso
    def listar(self, usuario: Usuario, caso_id: str) -> dict:
        self._caso(usuario, caso_id)
        p, k, u = self.banco.t("prazos"), self.banco.t("calculos"), self.banco.t("usuarios")
        with self.banco.transacao() as c:
            c.execute(insert(self.banco.t("acessos")).values(      # ver os cálculos é ver o caso: fica registrado
                id=str(uuid.uuid4()), usuario_tipo="usuario", usuario_id=usuario.id, caso_id=caso_id,
                recurso="calculos", acao="ver", em=relogio.iso(relogio.agora())))
            ps = c.execute(select(p.c.id, p.c.resultado_cifrado, p.c.calculado_em, p.c.cumprido_em, u.c.nome)
                           .join(u, u.c.id == p.c.calculado_por).where(p.c.caso_id == caso_id)
                           .order_by(p.c.calculado_em.desc())).all()
            ks = c.execute(select(k.c.id, k.c.resultado_cifrado, k.c.calculado_em, u.c.nome)
                           .join(u, u.c.id == k.c.calculado_por).where(k.c.caso_id == caso_id)
                           .order_by(k.c.calculado_em.desc())).all()
        prazos_ = [self._com_situacao({"id": r.id, "tipo": "prazo", "calculado_em": r.calculado_em, "por": r.nome,
                                       "cumprido_em": r.cumprido_em, **json.loads(cofre.abrir_texto(r.resultado_cifrado))}) for r in ps]
        calculos_ = [{"id": r.id, "tipo": "correcao", "calculado_em": r.calculado_em, "por": r.nome,
                      **json.loads(cofre.abrir_texto(r.resultado_cifrado))} for r in ks]
        return {"prazos": prazos_, "correcoes": calculos_}
