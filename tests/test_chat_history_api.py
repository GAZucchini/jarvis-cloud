"""La chat persiste i turni e li restituisce all'interfaccia."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app


def test_chat_history_roundtrip(isolated_db, monkeypatch):
    from app import agent

    monkeypatch.setattr(
        agent,
        "llm_status",
        lambda: {"mode": "local", "provider": None, "model": None},
    )
    client = TestClient(app)

    empty = client.get("/api/chat/history")
    assert empty.status_code == 200
    assert empty.json()["messages"] == []

    chat = client.post("/api/chat", json={"message": "Mostra le note"})
    assert chat.status_code == 200

    history = client.get("/api/chat/history")
    assert history.status_code == 200
    messages = history.json()["messages"]
    assert [item["role"] for item in messages] == ["user", "assistant"]
    assert messages[0]["content"] == "Mostra le note"
    assert "note" in messages[1]["content"].lower()
