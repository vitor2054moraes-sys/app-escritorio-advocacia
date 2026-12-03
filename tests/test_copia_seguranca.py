"""Sessão 08: cópia de segurança local do site real (achado da revisão: não havia nenhuma)."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from conftest import APP, SO_SQLITE, criar_admin
from juridico.infra import copia_seguranca as cs

pytestmark = SO_SQLITE      # a cópia local é do SQLite; no PostgreSQL o backup é o do servidor


def test_copia_tem_banco_conferido_arquivos_e_chaves(servicos):
    servicos.local.arquivos.mkdir(parents=True, exist_ok=True)
    (servicos.local.arquivos / "abc123.dpapi").write_bytes(b"cifrado")
    feita = cs.fazer(servicos.local)
    meta = json.loads((feita / "copia.json").read_text(encoding="utf-8"))
    assert meta["integridade"] == "ok" and meta["arquivos"] == 1 and meta["versao_banco"] == "0009"
    copia = sqlite3.connect(feita / "juridico.db")
    tabelas = {r[0] for r in copia.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    copia.close()
    assert {"casos", "auditoria", "documentos", "dados_exemplo"} <= tabelas
    assert (feita / "arquivos" / "abc123.dpapi").read_bytes() == b"cifrado"
    assert {"auditoria.chave", "dados.chave"} <= {x.name for x in (feita / "chaves").iterdir()}
    assert not any(x.name.endswith(".parcial") for x in cs.pasta(servicos.local).iterdir())


def test_guarda_as_mais_novas_e_sabe_quando_fazer(servicos):
    base = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
    for h in range(cs.COPIAS_MAX + 3):
        cs.fazer(servicos.local, agora=base + timedelta(hours=h))
    assert len(cs.listar(servicos.local)) == cs.COPIAS_MAX
    assert cs.ultima(servicos.local)["criada_em"].startswith((base + timedelta(hours=cs.COPIAS_MAX + 2)).isoformat()[:13])
    fim = base + timedelta(hours=cs.COPIAS_MAX + 2)
    assert not cs.precisa(servicos.local, fim + timedelta(hours=1))
    assert cs.precisa(servicos.local, fim + timedelta(hours=cs.INTERVALO_H))


def test_administrador_ve_e_faz_a_copia(app, cliente, servicos):
    criar_admin(cliente, servicos)
    assert cliente.get("/api/admin/copias").json()["ultima"] is None
    r = cliente.post("/api/admin/copias")
    assert r.status_code == 201 and r.json()["ultima"]["integridade"] == "ok" and r.json()["quantas"] == 1
    assert TestClient(app, headers=APP).get("/api/admin/copias").status_code == 401
