"""Sessioni chat additive: la cronologia resta isolata per thread."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app import storage
from app.main import app


def test_new_session_isolates_history(isolated_db, monkeypatch):
    from app import agent

    monkeypatch.setattr(
        agent,
        "llm_status",
        lambda: {"mode": "local", "provider": None, "model": None, "selected": "parser", "available": True, "supports_tools": False},
    )
    client = TestClient(app)

    first = client.post("/api/chat", json={"message": "Mostra le note"})
    assert first.status_code == 200
    history = client.get("/api/chat/history").json()
    assert history["messages"]
    first_session = history["session_id"]

    created = client.post("/api/chat/sessions")
    assert created.status_code == 200
    new_id = created.json()["active_id"]
    assert new_id != first_session

    empty = client.get("/api/chat/history").json()
    assert empty["messages"] == []
    assert empty["session_id"] == new_id

    client.post("/api/chat", json={"message": "ciao"})
    second_history = client.get("/api/chat/history").json()["messages"]
    assert [item["content"] for item in second_history if item["role"] == "user"] == ["ciao"]

    restored = client.put(f"/api/chat/sessions/{first_session}/activate")
    assert restored.status_code == 200
    restored_users = [item["content"] for item in restored.json()["messages"] if item["role"] == "user"]
    assert restored_users == ["Mostra le note"]


def test_session_search_and_missing_activate(isolated_db, monkeypatch):
    from app import agent

    monkeypatch.setattr(
        agent,
        "llm_status",
        lambda: {"mode": "local", "provider": None, "model": None, "selected": "parser", "available": True, "supports_tools": False},
    )
    client = TestClient(app)
    client.post("/api/chat", json={"message": "Mostra i promemoria"})
    found = client.get("/api/chat/sessions", params={"q": "promemoria"})
    assert found.status_code == 200
    assert found.json()["sessions"]
    missing = client.put("/api/chat/sessions/9999/activate")
    assert missing.status_code == 404


def test_legacy_messages_migrate_into_session(isolated_db):
    with storage.connect() as conn:
        conn.execute("DELETE FROM chat_messages")
        conn.execute("DELETE FROM chat_sessions")
        conn.execute("DELETE FROM app_settings WHERE key = ?", (storage.ACTIVE_SESSION_KEY,))
        conn.execute(
            "INSERT INTO chat_messages (role, content, created_at) VALUES (?, ?, ?)",
            ("user", "Ciao storico", "2026-01-01T00:00:00"),
        )
    storage.init_db()
    messages = storage.list_chat_messages()
    assert messages[0]["content"] == "Ciao storico"
    assert messages[0]["session_id"] == storage.active_chat_session_id()


def test_stream_emits_tool_event_for_parser_notes(isolated_db):
    client = TestClient(app)
    response = client.post("/api/chat/stream", json={"message": "Mostra le note"})
    assert response.status_code == 200
    assert "event: tool" in response.text
    assert "list_notes" in response.text


def test_notes_and_reminders_endpoints(isolated_db):
    storage.save_note("Spesa", "Latte")
    storage.add_reminder("Chiamare Marco", "2026-12-28")
    client = TestClient(app)
    notes = client.get("/api/notes")
    reminders = client.get("/api/reminders")
    assert notes.status_code == 200
    assert reminders.status_code == 200
    assert notes.json()["notes"][0]["title"] == "Spesa"
    assert reminders.json()["reminders"][0]["text"] == "Chiamare Marco"
