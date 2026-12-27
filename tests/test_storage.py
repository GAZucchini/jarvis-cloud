from __future__ import annotations

import sqlite3

from app import storage


def test_connect_closes_connection():
    with storage.connect() as conn:
        conn.execute("SELECT 1")
        opened = conn
    try:
        opened.execute("SELECT 1")
        raise AssertionError("la connessione SQLite doveva essere chiusa")
    except sqlite3.ProgrammingError:
        pass


def test_claim_action_is_exclusive():
    action = storage.create_pending_action("send_email", "Inviare", {"to": "a@example.com"})
    first = storage.claim_action(action["id"])
    second = storage.claim_action(action["id"])
    assert first is not None
    assert first["status"] == "executing"
    assert second is None


def test_release_action_restores_pending():
    action = storage.create_pending_action("delete_file", "Eliminare", {"filename": "a.txt"})
    assert storage.claim_action(action["id"]) is not None
    restored = storage.release_action(action["id"])
    assert restored is not None
    assert restored["status"] == "pending"
    assert storage.claim_action(action["id"]) is not None


def test_init_db_cancels_interrupted_executing_actions():
    action = storage.create_pending_action("send_email", "Inviare", {"to": "a@example.com"})
    storage.claim_action(action["id"])
    storage.init_db()
    recovered = storage.get_action(action["id"])
    assert recovered is not None
    assert recovered["status"] == "cancelled"
    assert "interrotta" in recovered["summary"]


def test_list_notes_respects_limit(monkeypatch):
    monkeypatch.setattr(storage, "LIST_LIMIT", 2)
    storage.save_note("Uno", "a")
    storage.save_note("Due", "b")
    storage.save_note("Tre", "c")
    notes = storage.list_notes()
    assert len(notes) == 2
    assert notes[0]["title"] == "Tre"
