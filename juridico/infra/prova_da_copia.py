r"""A cópia de segurança que se prova (sessão 30): uma cópia que nunca foi aberta não é garantia de nada.

Uma vez por mês, e quando o administrador pede, a cópia mais nova é restaurada numa pasta à parte (`<pasta local>\prova`), aberta
com o programa de hoje e conferida:
1. o banco está íntegro e passa para a versão de hoje;
2. as chaves abrem;
3. todo dado cifrado do banco abre, e cada documento guardado abre e é o mesmo que o cliente mandou (sha256);
4. a auditoria confere com a âncora da própria cópia.
A pasta à parte é apagada no fim, dê certo ou não. Nem o banco em uso nem a cópia são alterados.

**O que ela não prova:** que a cópia abre em OUTRO computador. No Windows, as chaves são desta conta (DPAPI).
O motivo de uma falha diz a tabela e a coluna, nunca o conteúdo.
"""
from __future__ import annotations

import hashlib
import json
import logging
import shutil
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import String, and_, or_, select

from .. import locais
from . import chaves, cofre, copia_seguranca as cs
from .auditoria import Auditoria
from .banco import Banco, versoes_do_programa

A_CADA_DIAS = 30
DEPOIS_DE_FALHAR = timedelta(hours=24)
log = logging.getLogger("juridico")
_uma_por_vez = threading.Lock()


class SemCopia(RuntimeError):
    """Ainda não há cópia para provar."""


class _Falhou(Exception):
    """A mensagem vai para a tela: sem conteúdo de cliente."""


def _arquivo(local: locais.Local) -> Path:
    return cs.pasta(local) / "ultima-prova.json"


def ultima(local: locais.Local) -> dict | None:
    try:
        return json.loads(_arquivo(local).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def precisa(local: locais.Local, agora: datetime | None = None) -> bool:
    if not cs.listar(local):
        return False
    u = ultima(local)
    if u is None:
        return True
    passou = (agora or datetime.now(timezone.utc)) - datetime.fromisoformat(u["em"])
    return passou >= (timedelta(days=A_CADA_DIAS) if u["ok"] else DEPOIS_DE_FALHAR)


def provar(local: locais.Local, agora: datetime | None = None) -> dict:
    if not cs.aplica():
        raise cs.CopiaNaoSeAplica("com PostgreSQL o backup é o do servidor, e a prova também")
    with _uma_por_vez:
        copias = cs.listar(local)
        if not copias:
            raise SemCopia("ainda não há cópia de segurança para provar")
        copia, parte = copias[0], local.raiz / "prova"
        r = {"em": (agora or datetime.now(timezone.utc)).isoformat(timespec="seconds"), "copia": copia.name, "ok": False, "motivo": None}
        shutil.rmtree(parte, ignore_errors=True)
        try:
            r |= {**_restaurar_e_conferir(copia, parte), "ok": True}
        except _Falhou as e:
            r["motivo"] = str(e)
        except Exception as e:  # noqa: BLE001 — qualquer tropeço na restauração é uma cópia que não serve
            log.exception("a prova da cópia %s parou", copia.name)
            r["motivo"] = f"a restauração parou ({type(e).__name__}); o detalhe está no registro do programa"
        finally:
            shutil.rmtree(parte, ignore_errors=True)
        tmp = _arquivo(local).with_suffix(".tmp")
        tmp.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
        tmp.replace(_arquivo(local))
        log.info("prova da cópia %s: %s", copia.name, "abriu e conferiu" if r["ok"] else r["motivo"])
        return r


def _restaurar_e_conferir(copia: Path, parte: Path) -> dict:
    novo = locais.Local(parte).criar()
    shutil.copy2(copia / "juridico.db", novo.banco)
    for a in (copia / "chaves").iterdir():
        shutil.copy2(a, novo.chaves / a.name)
    con = sqlite3.connect(novo.banco)
    try:
        if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise _Falhou("o banco da cópia está corrompido")
        versao = con.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    finally:
        con.close()
    if versao not in versoes_do_programa():
        raise _Falhou(f"a cópia é da versão {versao} do banco, que este programa não conhece")
    try:
        chave = chaves.carregar(novo.chaves, "auditoria", criar=False)
        chaves.carregar(novo.chaves, "dados", criar=False)
    except (chaves.ChaveAusente, ValueError, OSError) as e:
        raise _Falhou("as chaves da cópia não abrem: sem elas, os dados cifrados e a auditoria não servem") from e
    banco = Banco.em_arquivo(novo.banco)
    try:
        banco.migrar()
        with banco.leitura() as c:
            if c.exec_driver_sql("PRAGMA foreign_key_check").first() is not None:
                raise _Falhou("há registro apontando para outro que não existe")
            dados = _abrir_dados(banco, c)
            documentos = _abrir_documentos(banco, c, copia / "arquivos")
        a = Auditoria(banco, chave, novo.ancora_auditoria).verificar()
        if not a["ok"]:
            raise _Falhou(f"a auditoria da cópia não confere: {a['motivo']}")
        return {"versao": versao, "dados_cifrados": dados, "documentos": documentos, "auditoria": a["total"]}
    finally:
        banco.fechar()


def _abrir_dados(banco: Banco, c) -> int:
    """Todo valor do cofre no banco: as colunas `*_cifrad*` e qualquer outra que guarde um valor com a marca do cofre."""
    n = 0
    for t in banco.meta.sorted_tables:
        for col in t.columns:
            if not isinstance(col.type, String):
                continue
            q = select(col).where(col.is_not(None))
            if "_cifrad" not in col.name:
                q = q.where(or_(*(col.like(f"{x}:%") for x in ("dpapi", "aesgcm"))))
            for (valor,) in c.execute(q):
                try:
                    cofre.abrir_texto(valor)
                except (ValueError, OSError, cofre.CofreIndisponivel) as e:
                    raise _Falhou(f"um dado cifrado não abre (tabela {t.name}, coluna {col.name})") from e
                n += 1
    return n


def _abrir_documentos(banco: Banco, c, pasta: Path) -> int:
    d, n = banco.t("documentos"), 0
    for r in c.execute(select(d.c.chave_armazenamento, d.c.sha256).where(and_(d.c.apagado_em.is_(None)))):
        arq = next((x for x in (pasta / f"{r.chave_armazenamento}.dpapi", pasta / f"{r.chave_armazenamento}.cofre") if x.exists()), None)
        if arq is None:
            raise _Falhou("falta na cópia um documento que o banco diz ter")
        try:
            dados = cofre.abrir(arq.read_bytes())
        except (ValueError, OSError, cofre.CofreIndisponivel) as e:
            raise _Falhou("um documento da cópia não abre") from e
        if hashlib.sha256(dados).hexdigest() != r.sha256:
            raise _Falhou("um documento da cópia abre, mas não é igual ao que foi enviado")
        n += 1
    return n
