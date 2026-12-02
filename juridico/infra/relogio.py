"""Hora do sistema em UTC, num ponto só (os testes trocam `agora`)."""
from __future__ import annotations

from datetime import datetime, timezone


def agora() -> datetime:
    return datetime.now(timezone.utc)


def iso(d: datetime) -> str:
    """'2026-11-27T21:00:00Z' — o formato de data de todo o banco (texto, ordenável, portável)."""
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def de_iso(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
