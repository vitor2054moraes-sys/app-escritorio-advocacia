"""O fluxo do caso — puro. As transições vêm da tabela `transicoes_status` (db/schema.sql), a única fonte.

`Fluxo.validar` diz se uma mudança pode acontecer: a transição existe, o ator pode fazê-la e o motivo foi dado quando
exigido. As CONDIÇÕES de etapa ficam nas funções `condicoes_*` (recebem os fatos, devolvem os problemas): documentos
obrigatórios para entrar em análise, nenhuma afirmação pendente para aprovar, revisão aprovada para enviar ao cliente.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from .papeis import CASA_COM


class ErroFluxo(ValueError):
    status_http = 409


class TransicaoProibida(ErroFluxo):
    pass


class SemPermissao(ErroFluxo):
    status_http = 403


class MotivoObrigatorio(ErroFluxo):
    status_http = 422


class CondicaoNaoAtendida(ErroFluxo):
    def __init__(self, problemas: list[str]):
        super().__init__("; ".join(problemas))
        self.problemas = problemas


@dataclass(frozen=True)
class Transicao:
    de: str
    para: str
    quem: frozenset
    exige_motivo: bool
    descricao: str


class Fluxo:
    def __init__(self, transicoes: Iterable[Transicao]):
        self._t = {(t.de, t.para): t for t in transicoes}

    @classmethod
    def de_linhas(cls, linhas) -> "Fluxo":
        return cls(Transicao(r.de, r.para, frozenset(x.strip() for x in r.quem.split(",") if x.strip()),
                             bool(r.exige_motivo), r.descricao) for r in linhas)

    def todas(self) -> list[Transicao]:
        return [t for _, t in sorted(self._t.items())]

    def permitidas(self, de: str, ator: str | None = None) -> list[Transicao]:
        return [t for t in self.todas() if t.de == de and (ator is None or self._pode(t, ator))]

    @staticmethod
    def _pode(t: Transicao, ator: str) -> bool:
        return bool(t.quem & CASA_COM.get(ator, frozenset()))

    def validar(self, de: str, para: str, ator: str, motivo: str | None) -> Transicao:
        t = self._t.get((de, para))
        if t is None:
            raise TransicaoProibida(f"de '{de}' não se vai para '{para}' (o fluxo não pula etapas)")
        if not self._pode(t, ator):
            raise SemPermissao(f"'{ator}' não pode levar o caso de '{de}' para '{para}'")
        if t.exige_motivo and not (motivo or "").strip():
            raise MotivoObrigatorio("esta mudança exige o motivo")
        return t


# ------------------------------------------------------------------ condições de etapa (fatos → problemas)
def condicoes_documentos(exigidos: list[tuple[bool, str]]) -> list[str]:
    """(obrigatorio, status) de cada documento exigido: todos os obrigatórios validados ou dispensados."""
    obrig = [s for o, s in exigidos if o]
    if not obrig:
        return ["o caso ainda não tem o checklist de documentos"]
    faltam = sum(1 for s in obrig if s not in ("validado", "dispensado"))
    return [f"{faltam} documento(s) obrigatório(s) ainda não validado(s)"] if faltam else []


def condicoes_aprovacao(ultima_analise: dict | None) -> list[str]:
    """A análise mais recente: formato válido e nenhuma afirmação pendente ou divergente."""
    if ultima_analise is None:
        return ["não há análise para aprovar"]
    p = []
    if not ultima_analise.get("schema_valido"):
        p.append("a resposta da análise não está no formato do modelo")
    if ultima_analise.get("afirmacoes_nao_verificadas", 0):
        p.append(f"{ultima_analise['afirmacoes_nao_verificadas']} afirmação(ões) sem fonte verificada")
    return p


def condicoes_conclusao(ultima_analise: dict | None) -> list[str]:
    """'Análise concluída' só com toda afirmação verificada — ou com o pedido recusado pela IA (regras 3 e 15).
    Senão o caso vai para 'pendente'."""
    if ultima_analise is None:
        return ["não há análise"]
    p = []
    if not ultima_analise.get("schema_valido"):
        p.append("a resposta da análise não está no formato do modelo")
    if not ultima_analise.get("recusa") and ultima_analise.get("afirmacoes_nao_verificadas", 0):
        p.append(f"{ultima_analise['afirmacoes_nao_verificadas']} afirmação(ões) sem fonte verificada: o caso vai para 'pendente'")
    return p


def condicoes_envio(revisao_aprovada: bool) -> list[str]:
    return [] if revisao_aprovada else ["sem revisão aprovada pelo advogado, nada vai ao cliente"]


# para qual status cada condição vale
CONDICAO_DE = {"documentos_completos": "documentos", "em_analise": "documentos", "analise_concluida": "conclusao",
               "aprovado": "aprovacao", "enviado_cliente": "envio"}
