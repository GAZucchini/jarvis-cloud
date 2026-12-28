"""Database temporaneo e Google disattivato per i test."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app import storage, tools

_original_testclient_init = TestClient.__init__


def _localhost_testclient_init(self, app, *args, **kwargs):
    kwargs.setdefault("base_url", "http://127.0.0.1")
    return _original_testclient_init(self, app, *args, **kwargs)


TestClient.__init__ = _localhost_testclient_init


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, monkeypatch):
    db_path = tmp_path / "jarvis.db"
    monkeypatch.setattr(storage, "DB_PATH", db_path)
    monkeypatch.setattr(tools, "CREDENTIALS_PATH", tmp_path / "missing-credentials.json")
    monkeypatch.setattr(tools, "TOKEN_PATH", tmp_path / "missing-token.json")
    for env_name in (
        "GEMINI_API_KEY",
        "GEMINI_MODEL",
        "OPENAI_API_KEY",
        "OPENAI_MODEL",
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_MODEL",
        "XAI_API_KEY",
        "XAI_MODEL",
        "MISTRAL_API_KEY",
        "MISTRAL_MODEL",
        "DEEPSEEK_API_KEY",
        "DEEPSEEK_MODEL",
        "OPENROUTER_API_KEY",
        "OPENROUTER_MODEL",
        "LOCAL_LLM_API_KEY",
        "LOCAL_LLM_BASE_URL",
        "OLLAMA_HOST",
        "OPENAI_BASE_URL",
        "LLM_PROVIDER",
    ):
        monkeypatch.delenv(env_name, raising=False)
    storage.init_db()
    from app import settings_store
    settings_store.ensure_ready()
    return db_path
