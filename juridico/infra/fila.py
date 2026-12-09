"""Fila de tarefas em segundo plano no PRÓPRIO banco (tabela `fila` do `db/schema.sql`; sem servidor de fila).

Sessão 13 (pendência das sessões 10–12: "a fila em segundo plano para a IA"). Antes, o pedido de análise esperava a
resposta do Claude (minutos) dentro do pedido HTTP. Agora:

- `por(c, tipo, caso_id, carga)` grava a tarefa NA MESMA transação de quem pede (a análise registrada e a tarefa vão
  juntas ou nenhuma das duas) e acorda o trabalhador depois do commit;
- o trabalhador (uma thread, `iniciar()`) pega uma tarefa vencida de cada vez, marca "rodando" com uma troca
  CONDICIONAL (`WHERE status = 'pendente'`: duas threads nunca pegam a mesma) e chama quem a registrou;
- falha TRANSITÓRIA (`TentarDeNovo`: rede, tempo esgotado, API sobrecarregada) volta para a fila com espera crescente,
  até `TENTATIVAS_MAX`; qualquer outra falha é definitiva e chama `desistir` — repetir uma recusa ou um JSON quebrado só
  gastaria créditos;
- reinício do servidor: o que estava "rodando" volta para "pendente" ao iniciar (a tarefa não se perde);
- a carga é JSON SEM dado pessoal (ids e números); o texto do caso é lido do banco na hora de rodar;
- sessão 15: `agenda(funcao)` registra o que o trabalhador chama a cada volta ANTES de rodar a fila (a consulta diária
  do DataJud põe na fila os processos com a consulta vencida). Erro numa função da agenda vai para o log e não para
  o trabalhador.

Os testes não ligam a thread: chamam `rodar_pendentes()` e veem o resultado na hora.
"""
from __future__ import annotations

import json
import logging
import threading
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Callable

from sqlalchemy import and_, insert, select, update

from . import relogio
from .banco import Banco

log = logging.getLogger(__name__)

TENTATIVAS_MAX = 3
ESPERAS = (timedelta(minutes=2), timedelta(minutes=10))   # antes da 2ª e da 3ª tentativa
INTERVALO_S = 30.0                                         # o trabalhador olha a fila nesse intervalo, ou quando acordado


def situacao(banco: Banco, c, caso_id: str, tipo: str) -> dict | None:
    """A tarefa mais recente do caso (para a tela: na fila, rodando, nova tentativa às…, falhou)."""
    f = banco.t("fila")
    r = c.execute(select(f).where(and_(f.c.caso_id == caso_id, f.c.tipo == tipo))
                  .order_by(f.c.criado_em.desc(), f.c.id).limit(1)).first()
    if r is None:
        return None
    return {"status": r.status, "tentativas": r.tentativas, "tentativas_max": TENTATIVAS_MAX, "erro": r.erro,
            "rodar_depois_de": r.rodar_depois_de, "criado_em": r.criado_em}


class TentarDeNovo(RuntimeError):
    """Falha que pode passar sozinha (rede, tempo esgotado, API sobrecarregada): a tarefa volta para a fila."""


@dataclass(frozen=True)
class Tarefa:
    id: str
    tipo: str
    caso_id: str | None
    carga: dict
    tentativa: int          # 1 na primeira vez


@dataclass(frozen=True)
class _Tratador:
    executar: Callable[[Tarefa], None]
    desistir: Callable[[Tarefa, str], None]


class Fila:
    def __init__(self, banco: Banco):
        self.banco = banco
        self._tratadores: dict[str, _Tratador] = {}
        self._agenda: list[Callable[[], int]] = []
        self._acordar = threading.Event()
        self._parar = threading.Event()
        self._thread: threading.Thread | None = None
        self._uma_de_cada_vez = threading.Lock()

    def registrar(self, tipo: str, executar: Callable[[Tarefa], None], desistir: Callable[[Tarefa, str], None]) -> None:
        self._tratadores[tipo] = _Tratador(executar, desistir)

    def agenda(self, funcao: Callable[[], int]) -> None:
        """`funcao()` roda a cada volta do trabalhador e devolve quantas tarefas pôs na fila."""
        self._agenda.append(funcao)

    def rodar_agenda(self) -> int:
        postas = 0
        for funcao in self._agenda:
            try:
                postas += funcao() or 0
            except Exception:  # noqa: BLE001 — uma agenda com erro não para as outras nem o trabalhador
                log.exception("fila: erro na agenda %s", getattr(funcao, "__qualname__", funcao))
        return postas

    # ---------------------------------------------------------------- pôr na fila (na transação de quem pede)
    def por(self, c, tipo: str, caso_id: str | None, carga: dict) -> str:
        f = self.banco.t("fila")
        tid, agora = str(uuid.uuid4()), relogio.iso(relogio.agora())
        c.execute(insert(f).values(id=tid, tipo=tipo, caso_id=caso_id, carga_json=json.dumps(carga, sort_keys=True),
                                   status="pendente", tentativas=0, rodar_depois_de=agora, criado_em=agora))
        c.info.setdefault("apos_commit", []).append(self._acordar.set)
        return tid

    # ---------------------------------------------------------------- rodar
    def _pegar(self) -> Tarefa | None:
        f = self.banco.t("fila")
        agora = relogio.iso(relogio.agora())
        with self.banco.transacao() as c:
            r = c.execute(select(f).where(and_(f.c.status == "pendente", f.c.rodar_depois_de <= agora,
                                               f.c.tipo.in_(list(self._tratadores))))
                          .order_by(f.c.rodar_depois_de, f.c.criado_em).limit(1)).first()
            if r is None:
                return None
            pegou = c.execute(update(f).where(and_(f.c.id == r.id, f.c.status == "pendente"))
                              .values(status="rodando", tentativas=r.tentativas + 1)).rowcount
            if pegou != 1:
                return None
        return Tarefa(r.id, r.tipo, r.caso_id, json.loads(r.carga_json), r.tentativas + 1)

    def _fechar(self, t: Tarefa, status: str, erro: str | None = None, depois=None) -> None:
        f = self.banco.t("fila")
        valores = {"status": status, "erro": (erro or None) and erro[:300]}
        if depois is not None:
            valores["rodar_depois_de"] = relogio.iso(depois)
        with self.banco.transacao() as c:
            c.execute(update(f).where(f.c.id == t.id).values(**valores))

    def rodar_uma(self) -> bool:
        """Roda UMA tarefa vencida. Devolve False se não havia nenhuma."""
        with self._uma_de_cada_vez:            # o trabalhador e uma chamada direta (testes, demonstração) não se cruzam
            t = self._pegar()
            if t is None:
                return False
            trat = self._tratadores[t.tipo]
            try:
                trat.executar(t)
            except TentarDeNovo as e:
                if t.tentativa < TENTATIVAS_MAX:
                    espera = ESPERAS[min(t.tentativa, len(ESPERAS)) - 1]
                    self._fechar(t, "pendente", str(e), depois=relogio.agora() + espera)
                    log.warning("tarefa %s (%s): tentativa %d falhou, nova em %s", t.id, t.tipo, t.tentativa, espera)
                else:
                    self._desistir(t, trat, str(e))
            except Exception as e:  # noqa: BLE001 — falha definitiva: registra e segue com a fila
                self._desistir(t, trat, str(e) or type(e).__name__)
            else:
                self._fechar(t, "feita")
            return True

    def _desistir(self, t: Tarefa, trat: _Tratador, erro: str) -> None:
        self._fechar(t, "falhou", erro)
        try:
            trat.desistir(t, erro)
        except Exception:  # noqa: BLE001 — a tarefa já está marcada como falha; o detalhe vai para o log
            log.exception("registrar a desistência da tarefa %s falhou", t.id)

    def rodar_pendentes(self, limite: int = 100) -> int:
        """Roda as tarefas vencidas (no máximo `limite`). Usado pelo trabalhador, pelos testes e pela demonstração."""
        feitas = 0
        while feitas < limite and self.rodar_uma():
            feitas += 1
        return feitas

    # ---------------------------------------------------------------- o trabalhador (só o servidor de verdade liga)
    def recuperar(self) -> int:
        """O que ficou "rodando" quando o servidor caiu volta para a fila (a tentativa já contou)."""
        f = self.banco.t("fila")
        with self.banco.transacao() as c:
            return c.execute(update(f).where(f.c.status == "rodando")
                             .values(status="pendente", rodar_depois_de=relogio.iso(relogio.agora()))).rowcount

    def iniciar(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        voltaram = self.recuperar()
        if voltaram:
            log.warning("%d tarefa(s) interrompida(s) voltaram para a fila", voltaram)
        self._parar.clear()
        self._thread = threading.Thread(target=self._laco, daemon=True, name="fila")
        self._thread.start()

    def parar(self, espera_s: float = 5.0) -> None:
        self._parar.set()
        self._acordar.set()
        if self._thread is not None:
            self._thread.join(espera_s)

    def _laco(self) -> None:
        while not self._parar.is_set():
            self.rodar_agenda()
            try:
                self.rodar_pendentes()
            except Exception:  # noqa: BLE001 — um erro do banco não mata o trabalhador
                log.exception("fila: erro ao rodar as tarefas")
            self._acordar.wait(INTERVALO_S)
            self._acordar.clear()
