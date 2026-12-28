from __future__ import annotations

from fastapi.testclient import TestClient

from app import storage, tools
from app.main import SESSION_TOKEN, app

TOKEN_HEADERS = {"X-Jarvis-Token": SESSION_TOKEN}


def test_health_does_not_expose_secrets():
    with TestClient(app) as client:
        response = client.get("/api/health")
        assert response.status_code == 200
        payload = response.json()
        assert payload["ok"] is True
        assert "api_key" not in payload
        assert "secret" not in payload


def test_chat_rejects_empty_and_too_long_messages():
    with TestClient(app) as client:
        empty = client.post("/api/chat", json={"message": ""})
        assert empty.status_code == 422
        blank = client.post("/api/chat", json={"message": "   "})
        assert blank.status_code == 422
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

        first = client.post(f"/api/actions/{action_id}/confirm", headers=TOKEN_HEADERS)
        second = client.post(f"/api/actions/{action_id}/confirm", headers=TOKEN_HEADERS)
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
        response = client.post(f"/api/actions/{action['id']}/confirm", headers=TOKEN_HEADERS)
        assert response.status_code == 502
        assert "gmail down" not in response.text
        restored = storage.get_action(action["id"])
        assert restored is not None
        assert restored["status"] == "pending"


def test_cancel_pending_action():
    action = storage.create_pending_action(
        "delete_file",
        "Eliminare",
        {"filename": "report.pdf"},
    )
    with TestClient(app) as client:
        response = client.post(f"/api/actions/{action['id']}/cancel", headers=TOKEN_HEADERS)
        assert response.status_code == 200
        assert response.json()["status"] == "cancelled"
        again = client.post(f"/api/actions/{action['id']}/cancel", headers=TOKEN_HEADERS)
        assert again.status_code == 409
