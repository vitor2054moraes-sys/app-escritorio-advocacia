"""Auditoria encadeada: toda ação da IA, das pessoas e do sistema, só acrescentando (nunca altera nem apaga).

Cada registro guarda o hash do anterior e o próprio hash = HMAC-SHA256(chave, campos + hash anterior). Alterar,
apagar ou inserir um registro no meio quebra a cadeia, e `verificar` mostra onde. A chave fica no cofre (DPAPI).

ÂNCORA (fora do banco): depois de cada commit, o (seq, hash) do último registro vai para `chaves/auditoria.ancora`,
selado com HMAC e protegido pelo DPAPI. Assim apagar o FIM da cadeia — ou a cadeia inteira — também aparece: o banco
termina antes da âncora. A âncora é um piso (se o app cair entre o commit e a gravação dela, o banco fica à frente, o
que é aceito). Limite honesto: o próprio usuário do Windows dono do DPAPI consegue refazer tudo; a proteção é contra
quem mexe no arquivo do banco sem ser ele (outra conta, um backup restaurado, um disco copiado).

Sem dado pessoal: o detalhe que tiver algo com cara de CPF, CNPJ ou e-mail é RECUSADO (defesa em profundidade).
No SQLite a numeração é segura porque toda transação de escrita é `BEGIN IMMEDIATE`. No PostgreSQL: trocar a leitura do
último registro por `SELECT ... FOR UPDATE` numa linha de controle.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
from pathlib import Path

from sqlalchemy import func, insert, select

from . import cofre, relogio
from .banco import Banco, Connection, apos_commit

ZERO = "0" * 64
ATORES = ("ia", "usuario", "cliente", "sistema")
_PESSOAL = [
    re.compile(r"\b\d{3}\.?\d{3}\.?\d{3}-?\d{2}\b"),                 # CPF
    re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}/?\d{4}-?\d{2}\b"),          # CNPJ
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),   # e-mail
]


class DadoPessoalNaAuditoria(ValueError):
    pass


def _canon(campos: list) -> bytes:
    return json.dumps(campos, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


class Auditoria:
    def __init__(self, banco: Banco, chave: bytes, ancora: Path | None = None):
        self.banco = banco
        self._chave = chave
        self.ancora = ancora

    def _hash(self, seq: int, em: str, ator_tipo: str, ator_id, acao: str, caso_id, detalhe_json: str,
              anterior: str) -> str:
        return hmac.new(self._chave, _canon([seq, em, ator_tipo, ator_id, acao, caso_id, detalhe_json, anterior]),
                        hashlib.sha256).hexdigest()

    # ---------------------------------------------------------------- âncora
    def _selo(self, seq: int, h: str) -> str:
        return hmac.new(self._chave, f"ancora|{seq}|{h}".encode(), hashlib.sha256).hexdigest()

    def _gravar_ancora(self, seq: int, h: str) -> None:
        if self.ancora is None:
            return
        atual = self._ler_ancora()
        if atual and atual[0] >= seq:          # outra transação já gravou uma mais nova
            return
        dados = json.dumps({"seq": seq, "hash": h, "selo": self._selo(seq, h)}).encode()
        self.ancora.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.ancora.with_suffix(".tmp")
        tmp.write_bytes(cofre.proteger(dados))
        tmp.replace(self.ancora)

    def _ler_ancora(self) -> tuple[int, str] | None:
        """(seq, hash) ou None se não há âncora. Âncora adulterada: ValueError."""
        if self.ancora is None or not self.ancora.exists():
            return None
        d = json.loads(cofre.abrir(self.ancora.read_bytes()))
        if not hmac.compare_digest(d["selo"], self._selo(d["seq"], d["hash"])):
            raise ValueError("âncora adulterada")
        return int(d["seq"]), d["hash"]

    # ---------------------------------------------------------------- gravar e conferir
    def registrar(self, conn: Connection, *, ator_tipo: str, ator_id: str | None, acao: str,
                  caso_id: str | None = None, detalhe: dict | None = None) -> int:
        """Grava na MESMA transação de quem chama (a ação e o registro dela vão juntos ou nenhum dos dois)."""
        if ator_tipo not in ATORES:
            raise ValueError(f"ator inválido: {ator_tipo}")
        detalhe_json = json.dumps(detalhe or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        if any(p.search(detalhe_json) for p in _PESSOAL):
            raise DadoPessoalNaAuditoria("o detalhe da auditoria não pode ter CPF, CNPJ ou e-mail")
        t = self.banco.t("auditoria")
        ultimo = conn.execute(select(t.c.seq, t.c.hash).order_by(t.c.seq.desc()).limit(1)).first()
        seq = ultimo.seq + 1 if ultimo else 1
        anterior = ultimo.hash if ultimo else ZERO
        em = relogio.iso(relogio.agora())
        h = self._hash(seq, em, ator_tipo, ator_id, acao, caso_id, detalhe_json, anterior)
        conn.execute(insert(t).values(seq=seq, em=em, ator_tipo=ator_tipo, ator_id=ator_id, acao=acao,
                                      caso_id=caso_id, detalhe_json=detalhe_json, hash_anterior=anterior, hash=h))
        apos_commit(conn, lambda: self._gravar_ancora(seq, h))
        return seq

    def tem_registros(self) -> bool:
        t = self.banco.t("auditoria")
        with self.banco.leitura() as conn:
            return bool(conn.execute(select(func.count()).select_from(t)).scalar())

    def verificar(self) -> dict:
        """{'ok', 'total', 'quebra_em' (seq do 1º registro que não confere), 'motivo'}."""
        t = self.banco.t("auditoria")
        anterior, esperado, total, hashes = ZERO, 1, 0, {}
        with self.banco.leitura() as conn:
            for r in conn.execute(select(t).order_by(t.c.seq)):
                total += 1
                if r.seq != esperado:
                    return {"ok": False, "total": total, "quebra_em": esperado, "motivo": "registro faltando"}
                if r.hash_anterior != anterior:
                    return {"ok": False, "total": total, "quebra_em": r.seq, "motivo": "elo com o anterior quebrado"}
                calculado = self._hash(r.seq, r.em, r.ator_tipo, r.ator_id, r.acao, r.caso_id, r.detalhe_json,
                                       r.hash_anterior)
                if not hmac.compare_digest(r.hash, calculado):
                    return {"ok": False, "total": total, "quebra_em": r.seq, "motivo": "registro alterado"}
                hashes[r.seq] = r.hash
                anterior, esperado = r.hash, esperado + 1
        try:
            ancora = self._ler_ancora()
        except (ValueError, OSError, KeyError):
            return {"ok": False, "total": total, "quebra_em": None, "motivo": "âncora da auditoria adulterada ou ilegível"}
        if ancora is None:
            if total and self.ancora is not None:
                return {"ok": False, "total": total, "quebra_em": None, "motivo": "âncora da auditoria ausente"}
        else:
            seq_a, hash_a = ancora
            if seq_a > total:
                return {"ok": False, "total": total, "quebra_em": total + 1,
                        "motivo": f"fim da cadeia faltando (a âncora diz {seq_a} registros)"}
            if not hmac.compare_digest(hashes.get(seq_a, ""), hash_a):
                return {"ok": False, "total": total, "quebra_em": seq_a, "motivo": "a cadeia não bate com a âncora"}
        return {"ok": True, "total": total, "quebra_em": None, "motivo": None}
