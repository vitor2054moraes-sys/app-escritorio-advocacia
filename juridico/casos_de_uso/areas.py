"""Áreas do direito: o catálogo `docs/areas.json` é a fonte; a tabela `areas` acompanha (o app sincroniza ao subir).

Área que saiu do catálogo fica INATIVA (não é apagada: casos antigos continuam apontando para ela).
"""
from __future__ import annotations

import json
from pathlib import Path

from sqlalchemy import insert, select, update

from ..config import RAIZ
from ..infra.banco import Banco

CATALOGO = RAIZ / "docs" / "areas.json"


def carregar_catalogo(caminho: Path = CATALOGO) -> dict:
    return json.loads(caminho.read_text(encoding="utf-8"))


def sincronizar(banco: Banco, caminho: Path = CATALOGO) -> dict:
    cat = carregar_catalogo(caminho)
    t = banco.t("areas")
    novas = {a["codigo"]: a["nome"] for a in cat["areas"]}
    with banco.transacao() as c:
        existentes = {r.codigo: r for r in c.execute(select(t))}
        for cod, nome in novas.items():
            if cod in existentes:
                c.execute(update(t).where(t.c.codigo == cod).values(nome=nome, ativa=1))
            else:
                c.execute(insert(t).values(codigo=cod, nome=nome, ativa=1))
        saiu = [cod for cod in existentes if cod not in novas]
        for cod in saiu:
            c.execute(update(t).where(t.c.codigo == cod).values(ativa=0))
    return {"versao": cat["versao"], "ativas": len(novas), "inativadas": saiu}


def listar(banco: Banco) -> list[dict]:
    t = banco.t("areas")
    with banco.leitura() as c:
        return [{"codigo": r.codigo, "nome": r.nome} for r in c.execute(select(t).where(t.c.ativa == 1).order_by(t.c.nome))]
