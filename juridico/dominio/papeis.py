"""Papéis e o que cada um pode — puro.

- admin: o dono do sistema. ACESSO TOTAL DE LEITURA a todos os casos (decisão do usuário em 27/11/2026: "acesso
  também a casos, e posso ler para conferir, tenho acesso total") — e cada abertura fica em `acessos`. Faz as mudanças
  operacionais de status ('usuario'); os ATOS DE ADVOGADO (aprovar, pedir correção, recusar) continuam só com quem tem
  o papel de advogado (OAB): sem aprovação do advogado, nada vai ao cliente.
- advogado: lê e conduz os casos das áreas dele (ou atribuídos a ele); revisa e aprova.
- assistente: lê e prepara os casos das áreas dele; não aprova.
- contador, cartório: só as tarefas atribuídas (módulo 6).
- cliente: o próprio caso, pelo portal (módulo 1).
"""
from __future__ import annotations

PAPEIS_USUARIO = ("admin", "advogado", "assistente", "contador", "cartorio")
# como cada ator aparece na coluna `quem` das transições de status (db/schema.sql)
CASA_COM = {
    "advogado": frozenset({"advogado", "usuario"}),
    "assistente": frozenset({"usuario"}),
    "admin": frozenset({"usuario"}),
    "cliente": frozenset({"cliente"}),
    "sistema": frozenset({"sistema"}),
    "ia": frozenset({"sistema"}),
    "contador": frozenset(),
    "cartorio": frozenset(),
}
LEEM_CASOS = frozenset({"admin", "advogado", "assistente"})


def pode_ver_caso(papel: str, usuario_id: str, areas_do_usuario: set[str], area_do_caso: str | None,
                  advogado_do_caso: str | None) -> bool:
    """Negado por padrão. Admin vê tudo. Caso ainda sem área (na triagem) só advogado vê — é quem classifica."""
    if papel == "admin":
        return True
    if papel not in LEEM_CASOS:
        return False
    if advogado_do_caso == usuario_id:
        return True
    if area_do_caso is None:
        return papel == "advogado"
    return area_do_caso in areas_do_usuario
