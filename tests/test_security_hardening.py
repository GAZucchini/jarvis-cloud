from __future__ import annotations

import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from app import http_client, model_catalog, storage, tools
from app.main import app

LOCAL_BASE = "http://127.0.0.1"


def _client() -> TestClient:
    return TestClient(app, base_url=LOCAL_BASE)


def _token_headers(client: TestClient) -> dict[str, str]:
    html = client.get("/").text
    marker = 'name="jarvis-token" content="'
    start = html.find(marker)
    assert start != -1
    start += len(marker)
    end = html.find('"', start)
    token = html[start:end]
    assert token
    return {"X-Jarvis-Token": token}


def test_confirm_and_cancel_require_valid_token(isolated_db):
    action = storage.create_pending_action(
        "delete_file",
        "Eliminare",
        {"filename": "report.pdf"},
    )
    with _client() as client:
        missing = client.post(f"/api/actions/{action['id']}/confirm")
        assert missing.status_code == 403
        bad = client.post(
            f"/api/actions/{action['id']}/cancel",
            headers={"X-Jarvis-Token": "token-sbagliato"},
        )
        assert bad.status_code == 403
        still = storage.get_action(action["id"])
        assert still is not None
        assert still["status"] == "pending"


def test_confirm_rejects_foreign_origin_even_with_token(isolated_db, monkeypatch):
    monkeypatch.setattr(tools, "execute_confirmed_sensitive", lambda name, payload: "ok")
    action = storage.create_pending_action(
        "send_email",
        "Inviare",
        {"to": "mario@example.com", "subject": "Ciao", "body": "Test"},
    )
    with _client() as client:
        headers = _token_headers(client)
        headers["Origin"] = "https://evil.example"
        response = client.post(f"/api/actions/{action['id']}/confirm", headers=headers)
        assert response.status_code == 403
        still = storage.get_action(action["id"])
        assert still is not None
        assert still["status"] == "pending"


def test_untrusted_host_is_rejected(isolated_db):
    with _client() as client:
        response = client.get("/api/health", headers={"Host": "evil.example"})
        assert response.status_code == 400


def test_health_hides_db_path_and_docs_are_disabled(isolated_db, monkeypatch):
    monkeypatch.delenv("JARVIS_DEBUG", raising=False)
    with _client() as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert "db" not in health.json()
        assert client.get("/docs").status_code == 404
        assert client.get("/redoc").status_code == 404
        assert client.get("/openapi.json").status_code == 404


def test_pending_email_reports_simulated_without_gmail(isolated_db):
    action = storage.create_pending_action(
        "send_email",
        "Inviare un'email a mario@example.com — Ciao",
        {"to": "mario@example.com", "subject": "Ciao", "body": "Test"},
    )
    with _client() as client:
        listed = client.get("/api/actions?status=pending")
        assert listed.status_code == 200
        item = next(row for row in listed.json()["actions"] if row["id"] == action["id"])
        assert item["is_simulated"] is True
        assert item["mode"] == "simulated"


def test_pending_email_reports_real_when_gmail_configured(isolated_db, monkeypatch):
    monkeypatch.setattr(tools, "google_configured", lambda: True)
    action = storage.create_pending_action(
        "send_email",
        "Inviare un'email a mario@example.com — Ciao",
        {"to": "mario@example.com", "subject": "Ciao", "body": "Test"},
    )
    with _client() as client:
        listed = client.get("/api/actions?status=pending")
        item = next(row for row in listed.json()["actions"] if row["id"] == action["id"])
        assert item["is_simulated"] is False
        assert item["mode"] == "real"


def test_pending_delete_file_is_always_simulated(isolated_db, monkeypatch):
    monkeypatch.setattr(tools, "google_configured", lambda: True)
    action = storage.create_pending_action(
        "delete_file",
        "Eliminare",
        {"filename": "report.pdf"},
    )
    with _client() as client:
        listed = client.get("/api/actions?status=pending")
        item = next(row for row in listed.json()["actions"] if row["id"] == action["id"])
        assert item["is_simulated"] is True
        assert item["mode"] == "simulated"


class _RedirectHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(302)
        self.send_header("Location", "http://evil.example/steal")
        self.end_headers()

    def log_message(self, format, *args):
        return


def test_local_http_client_blocks_redirect_to_non_local_host():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _RedirectHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_address[1]
        with pytest.raises(RuntimeError, match="redirect"):
            http_client.get_json(f"http://127.0.0.1:{port}/tags", {}, 2.0)
    finally:
        server.shutdown()
        server.server_close()


def test_openai_base_url_allows_openai_https_or_local(isolated_db, monkeypatch):
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    assert model_catalog.openai_base_url() == "https://api.openai.com/v1"

    monkeypatch.setenv("OPENAI_BASE_URL", "https://api.openai.com/v1")
    assert model_catalog.openai_base_url() == "https://api.openai.com/v1"

    monkeypatch.setenv("OPENAI_BASE_URL", "http://127.0.0.1:1234/v1")
    assert model_catalog.openai_base_url() == "http://127.0.0.1:1234/v1"


def test_openai_base_url_rejects_foreign_host(isolated_db, monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://evil.example/v1")
    with pytest.raises(ValueError, match="OpenAI"):
        model_catalog.openai_base_url()
