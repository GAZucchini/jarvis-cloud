from fastapi.testclient import TestClient

from app import settings_store
from app.main import app


def test_models_and_settings_hide_secrets(isolated_db, monkeypatch):
    from app import model_catalog

    monkeypatch.setattr(model_catalog, "_probe_ollama_models", lambda: ["qwen3.5:4b"])
    monkeypatch.setattr(model_catalog, "_probe_compat_models", lambda: [])
    monkeypatch.setattr(model_catalog, "_list_cloud_models", lambda provider, key: ["gpt-4o-mini"])
    settings_store.set_secret("openai", "sk-live-secret-9999")
    client = TestClient(app)

    models = client.get("/api/models")
    assert models.status_code == 200
    ids = [item["id"] for item in models.json()["models"]]
    assert "parser" in ids
    assert "ollama:qwen3.5:4b" in ids

    settings = client.get("/api/settings")
    assert settings.status_code == 200
    body = settings.json()
    dumped = str(body)
    assert "sk-live-secret-9999" not in dumped
    openai = next(item for item in body["providers"] if item["id"] == "openai")
    assert openai["configured"] is True
    assert openai["hint"] == "9999"

    saved = client.put("/api/settings/providers/xai", json={"api_key": "xai-key-abcd"})
    assert saved.status_code == 200
    assert "xai-key-abcd" not in str(saved.json())

    selected = client.put("/api/models/selected", json={"id": "parser"})
    assert selected.status_code == 200
    assert selected.json()["selected"] == "parser"

    health = client.get("/api/health")
    assert health.json()["model"] == "parser"
    assert "available" in health.json()
    assert "supports_tools" in health.json()


def test_put_ollama_rejects_non_local_url(isolated_db):
    client = TestClient(app)
    response = client.put("/api/settings/providers/ollama", json={"host": "https://example.com:11434"})
    assert response.status_code == 400
    assert "locale" in response.json()["detail"].lower()


def test_invalid_stored_ollama_host_does_not_break_catalog(isolated_db):
    settings_store.set_setting("ollama_host", "https://example.com:11434")
    client = TestClient(app)
    models = client.get("/api/models")
    assert models.status_code == 200
    settings = client.get("/api/settings")
    assert settings.status_code == 200
    assert settings.json()["ollama_reachable"] is False


def test_settings_reports_local_reachability(isolated_db, monkeypatch):
    from app import model_catalog

    monkeypatch.setattr(model_catalog, "probe_ollama_reachable", lambda: True)
    monkeypatch.setattr(model_catalog, "probe_compat_reachable", lambda: False)
    client = TestClient(app)
    body = client.get("/api/settings").json()
    assert body["ollama_reachable"] is True
    assert body["compat_reachable"] is False
    ollama = next(item for item in body["providers"] if item["id"] == "ollama")
    assert ollama["reachable"] is True