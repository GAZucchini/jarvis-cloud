from __future__ import annotations

from app import settings_store


def test_ui_secret_wins_over_env(isolated_db, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "env-openai-key-1111")
    settings_store.set_secret("openai", "ui-openai-key-2222")
    assert settings_store.get_secret("openai") == "ui-openai-key-2222"
    status = settings_store.secret_status("openai")
    assert status == {"configured": True, "hint": "2222", "source": "ui"}


def test_env_secret_used_when_ui_empty(isolated_db, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "env-gemini-key-3333")
    status = settings_store.secret_status("gemini")
    assert settings_store.get_secret("gemini") == "env-gemini-key-3333"
    assert status["source"] == "env"
    assert status["hint"] == "3333"


def test_placeholder_env_is_ignored(isolated_db, monkeypatch):
    monkeypatch.setenv("XAI_API_KEY", "changeme")
    assert settings_store.get_secret("xai") == ""
    assert settings_store.secret_status("xai")["configured"] is False


def test_secret_status_never_returns_full_key(isolated_db):
    settings_store.set_secret("anthropic", "sk-ant-secret-value")
    status = settings_store.secret_status("anthropic")
    dumped = str(status)
    assert "sk-ant-secret-value" not in dumped
    assert status["hint"] == "alue"


def test_selected_model_defaults_to_parser_and_persists(isolated_db):
    assert settings_store.selected_model() == "parser"
    settings_store.set_selected_model("ollama:qwen3.5:4b")
    assert settings_store.selected_model() == "ollama:qwen3.5:4b"


def test_migrate_selects_single_env_cloud_key(isolated_db, monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "mistral-key-4444")
    monkeypatch.setenv("MISTRAL_MODEL", "mistral-small-latest")
    settings_store.migrate_selected_model()
    assert settings_store.selected_model() == "mistral:mistral-small-latest"


def test_migrate_keeps_parser_when_multiple_keys(isolated_db, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key-aaaa")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key-bbbb")
    settings_store.migrate_selected_model()
    assert settings_store.selected_model() == "parser"