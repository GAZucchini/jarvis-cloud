"""Database temporaneo e Google disattivato per i test."""

from __future__ import annotations

import pytest

from app import storage, tools


@pytest.fixture
def isolated_db(tmp_path, monkeypatch):
    db_path = tmp_path / "jarvis.db"
    monkeypatch.setattr(storage, "DB_PATH", db_path)
    monkeypatch.setattr(tools, "CREDENTIALS_PATH", tmp_path / "missing-credentials.json")
    monkeypatch.setattr(tools, "TOKEN_PATH", tmp_path / "missing-token.json")
    storage.init_db()
    return db_path
