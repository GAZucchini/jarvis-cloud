from fastapi.testclient import TestClient

from app.main import app


def test_chat_stream_concatenates_deltas(isolated_db, monkeypatch):
    from app import agent

    def fake_stream(message):
        yield {"event": "status", "data": {"phase": "streaming", "tool": None}}
        yield {"event": "delta", "data": {"text": "Ciao"}}
        yield {"event": "delta", "data": {"text": " Jarvis"}}
        yield {"event": "done", "data": {"mode": "llm", "model": "parser", "tool": None, "supports_tools": True}}

    monkeypatch.setattr(agent, "handle_stream", fake_stream)
    client = TestClient(app)
    response = client.post("/api/chat/stream", json={"message": "Ciao"})
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    body = response.text
    assert "event: delta" in body
    assert "Ciao" in body
    assert " Jarvis" in body
    assert "event: done" in body


def test_chat_stream_parser_email_emits_pending_action(isolated_db):
    client = TestClient(app)
    msg = "Invia una email a mario@example.com oggetto: Ciao corpo: Ci sentiamo domani"
    response = client.post("/api/chat/stream", json={"message": msg})
    assert response.status_code == 200
    body = response.text
    assert "event: pending_action" in body
    assert '"status": "pending"' in body


def test_chat_and_stream_reject_blank_after_strip(isolated_db):
    client = TestClient(app)
    for path in ("/api/chat", "/api/chat/stream"):
        blank = client.post(path, json={"message": "   "})
        assert blank.status_code == 422
        empty = client.post(path, json={"message": ""})
        assert empty.status_code == 422
        too_long = client.post(path, json={"message": "x" * 4001})
        assert too_long.status_code == 422
