from __future__ import annotations

from fastapi.testclient import TestClient

from app import storage, tools
from app.main import app


def test_health_does_not_expose_db_path():
    with TestClient(app) as client:
        response = client.get("/api/health")
        assert response.status_code == 200
        payload = response.json()
        assert payload["ok"] is True
        assert "db" not in payload
        assert payload["google"] is False
        assert payload["selected"] == "local:parser"


def test_chat_rejects_empty_and_too_long_messages():
    with TestClient(app) as client:
        empty = client.post("/api/chat", json={"message": ""})
        assert empty.status_code == 422
        too_long = client.post("/api/chat", json={"message": "x" * 4001})
        assert too_long.status_code == 422


def test_chat_creates_pending_email_and_confirm_is_idempotent(monkeypatch):
    calls = {"count": 0}

    def fake_execute(name, payload):
        calls["count"] += 1
        return f"ok:{name}:{payload['to']}"

    monkeypatch.setattr(tools, "execute_confirmed_sensitive", fake_execute)
    with TestClient(app) as client:
        chat = client.post(
            "/api/chat",
            json={
                "message": "Invia una email a mario@example.com oggetto: Ciao corpo: Ci sentiamo domani"
            },
        )
        assert chat.status_code == 200
        action_id = chat.json()["pending_action"]["id"]

        first = client.post(f"/api/actions/{action_id}/confirm")
        second = client.post(f"/api/actions/{action_id}/confirm")
        assert first.status_code == 200
        assert first.json()["status"] == "executed"
        assert second.status_code == 409
        assert calls["count"] == 1


def test_confirm_failure_releases_action(monkeypatch):
    def boom(_name, _payload):
        raise RuntimeError("gmail down")

    monkeypatch.setattr(tools, "execute_confirmed_sensitive", boom)
    action = storage.create_pending_action(
        "send_email",
        "Inviare",
        {"to": "mario@example.com", "subject": "Ciao", "body": "Test"},
    )
    with TestClient(app) as client:
        response = client.post(f"/api/actions/{action['id']}/confirm")
        assert response.status_code == 502
        assert "gmail down" not in response.text
        restored = storage.get_action(action["id"])
        assert restored is not None
        assert restored["status"] == "pending"


def test_models_api_lists_and_selects_parser():
    with TestClient(app) as client:
        listed = client.get("/api/models")
        assert listed.status_code == 200
        payload = listed.json()
        assert payload["selected"] == "local:parser"
        assert any(item["id"] == "local:parser" for item in payload["models"])

        selected = client.put("/api/models/selected", json={"id": "local:parser"})
        assert selected.status_code == 200
        assert selected.json()["selected"] == "local:parser"

        rejected = client.put("/api/models/selected", json={"id": "cloud:openai:gpt-4o"})
        assert rejected.status_code == 400
        listed_cloud = [item for item in listed.json()["models"] if item["group"] == "cloud"]
        assert listed_cloud
        assert all(item["available"] is False for item in listed_cloud)


def test_cancel_pending_action():
    action = storage.create_pending_action(
        "delete_file",
        "Eliminare",
        {"filename": "report.pdf"},
    )
    with TestClient(app) as client:
        response = client.post(f"/api/actions/{action['id']}/cancel")
        assert response.status_code == 200
        assert response.json()["status"] == "cancelled"
        again = client.post(f"/api/actions/{action['id']}/cancel")
        assert again.status_code == 409
