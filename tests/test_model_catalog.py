import pytest

from app import model_catalog, settings_store


def test_parser_always_listed(isolated_db, monkeypatch):
    monkeypatch.setattr(model_catalog, "_probe_ollama_models", lambda: [])
    monkeypatch.setattr(model_catalog, "_probe_compat_models", lambda: [])
    payload = model_catalog.list_models()
    ids = [item["id"] for item in payload["models"]]
    assert payload["selected"] == "parser"
    assert ids[0] == "parser"
    assert payload["models"][0]["supports_tools"] is True


def test_ollama_models_appear_only_when_probe_succeeds(isolated_db, monkeypatch):
    monkeypatch.setattr(model_catalog, "_probe_ollama_models", lambda: ["qwen3.5:4b"])
    monkeypatch.setattr(model_catalog, "_probe_compat_models", lambda: [])
    ids = [item["id"] for item in model_catalog.list_models()["models"]]
    assert "ollama:qwen3.5:4b" in ids


def test_cloud_models_require_key(isolated_db, monkeypatch):
    monkeypatch.setattr(model_catalog, "_probe_ollama_models", lambda: [])
    monkeypatch.setattr(model_catalog, "_probe_compat_models", lambda: [])
    monkeypatch.setattr(model_catalog, "_list_cloud_models", lambda provider, key: ["gpt-4o-mini"])
    ids = [item["id"] for item in model_catalog.list_models()["models"]]
    assert "openai:gpt-4o-mini" not in ids
    settings_store.set_secret("openai", "openai-key-zzzz")
    ids = [item["id"] for item in model_catalog.list_models()["models"]]
    assert "openai:gpt-4o-mini" in ids


def test_selected_unavailable_model_stays_listed(isolated_db, monkeypatch):
    settings_store.set_selected_model("ollama:qwen3.5:4b")
    monkeypatch.setattr(model_catalog, "_probe_ollama_models", lambda: [])
    monkeypatch.setattr(model_catalog, "_probe_compat_models", lambda: [])
    payload = model_catalog.list_models()
    selected = next(item for item in payload["models"] if item["id"] == "ollama:qwen3.5:4b")
    assert payload["selected"] == "ollama:qwen3.5:4b"
    assert selected["available"] is False


def test_select_unknown_model_rejected(isolated_db, monkeypatch):
    monkeypatch.setattr(model_catalog, "_probe_ollama_models", lambda: [])
    monkeypatch.setattr(model_catalog, "_probe_compat_models", lambda: [])
    try:
        model_catalog.select_model("openai:does-not-exist")
    except ValueError:
        return
    raise AssertionError("modello sconosciuto accettato")


def test_local_url_must_be_loopback():
    assert model_catalog.is_allowed_local_url("http://127.0.0.1:11434") is True
    assert model_catalog.is_allowed_local_url("http://localhost:1234/v1") is True
    assert model_catalog.is_allowed_local_url("https://example.com/v1") is False
    assert model_catalog.is_allowed_local_url("file:///tmp") is False


def test_validate_local_provider_url_rejects_remote(isolated_db):
    with pytest.raises(ValueError, match="locale"):
        model_catalog.validate_local_provider_url("https://example.com/v1")


def test_list_models_survives_invalid_ollama_host(isolated_db):
    settings_store.set_setting("ollama_host", "https://evil.example.com:11434")
    payload = model_catalog.list_models()
    ids = [item["id"] for item in payload["models"]]
    assert "parser" in ids
    assert not any(item.startswith("ollama:") for item in ids)