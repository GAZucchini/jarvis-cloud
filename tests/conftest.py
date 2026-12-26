from __future__ import annotations

import pytest

from app import agent, storage, tools


@pytest.fixture(autouse=True)
def isolate_runtime(tmp_path, monkeypatch):
    db_path = tmp_path / "jarvis.db"
    monkeypatch.setattr(storage, "DB_PATH", db_path)
    monkeypatch.setattr(tools, "CREDENTIALS_PATH", tmp_path / "missing-credentials.json")
    monkeypatch.setattr(tools, "TOKEN_PATH", tmp_path / "token.json")
    monkeypatch.setattr(tools, "_cached_creds", None)
    monkeypatch.setattr(tools, "_cached_services", {})
    monkeypatch.setattr(agent, "_gemini_client_cache", None)
    monkeypatch.setattr(agent, "_model_catalog_cache", None)
    monkeypatch.setattr(agent, "_probe_ollama_models", lambda: [])
    monkeypatch.setattr(agent, "_probe_compat_models", lambda: [])
    monkeypatch.setattr(
        agent,
        "_list_cloud_models",
        lambda provider, _key: list(agent.CLOUD_FALLBACK_MODELS.get(provider, [])),
    )
    for key in (
        "LLM_PROVIDER",
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GEMINI_MODEL",
        "OPENAI_MODEL",
        "ANTHROPIC_MODEL",
        "OPENAI_BASE_URL",
        "OLLAMA_HOST",
        "LOCAL_LLM_BASE_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    storage.init_db()
    yield
