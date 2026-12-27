"""Persistenza SQLite: note, promemoria, bozze e azioni in attesa."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

from .paths import BASE_DIR

ROOT = BASE_DIR
DB_PATH = BASE_DIR / "data" / "jarvis.db"

ALLOWED_STATUS = {"pending", "executing", "executed", "cancelled"}
LIST_LIMIT = 200


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    """Apre una connessione, fa commit/rollback e la chiude sempre."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS reminders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                due_date TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS email_drafts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                to_addr TEXT NOT NULL,
                subject TEXT NOT NULL,
                body TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS pending_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                action_type TEXT NOT NULL,
                summary TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                created_at TEXT NOT NULL,
                resolved_at TEXT
            );

            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS provider_secrets (
                provider TEXT PRIMARY KEY,
                api_key TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        # Un crash a metà conferma non deve lasciare l'azione bloccata né
        # rieseguibile in automatico: l'utente deve verificare Gmail e, se serve, ricrearla.
        conn.execute(
            """
            UPDATE pending_actions
            SET status = 'cancelled',
                resolved_at = ?,
                summary = summary || ' [interrotta: verifica se è già stata eseguita]'
            WHERE status = 'executing'
            """,
            (_now(),),
        )


def _rows(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]


def append_chat_message(role: str, content: str) -> dict[str, Any]:
    if role not in {"user", "assistant"}:
        raise ValueError("Ruolo chat non valido")
    created_at = _now()
    text = content.strip()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO chat_messages (role, content, created_at) VALUES (?, ?, ?)",
            (role, text, created_at),
        )
        message_id = int(cur.lastrowid)
    return {"id": message_id, "role": role, "content": text, "created_at": created_at}


def list_chat_messages(limit: int = 24) -> list[dict[str, Any]]:
    capped = max(1, min(int(limit), 100))
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id, role, content, created_at
            FROM chat_messages
            ORDER BY id DESC
            LIMIT ?
            """,
            (capped,),
        ).fetchall()
    return list(reversed(_rows(rows)))


def save_note(title: str, content: str) -> dict[str, Any]:
    created_at = _now()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO notes (title, content, created_at) VALUES (?, ?, ?)",
            (title.strip(), content.strip(), created_at),
        )
        note_id = int(cur.lastrowid)
    return {"id": note_id, "title": title.strip(), "content": content.strip(), "created_at": created_at}


def list_notes() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id, title, content, created_at FROM notes
            ORDER BY id DESC LIMIT ?
            """,
            (LIST_LIMIT,),
        ).fetchall()
    return _rows(rows)


def add_reminder(text: str, due_date: str) -> dict[str, Any]:
    created_at = _now()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO reminders (text, due_date, created_at) VALUES (?, ?, ?)",
            (text.strip(), due_date.strip(), created_at),
        )
        reminder_id = int(cur.lastrowid)
    return {
        "id": reminder_id,
        "text": text.strip(),
        "due_date": due_date.strip(),
        "created_at": created_at,
    }


def list_reminders() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id, text, due_date, created_at FROM reminders
            ORDER BY due_date ASC, id ASC LIMIT ?
            """,
            (LIST_LIMIT,),
        ).fetchall()
    return _rows(rows)


def create_email_draft(to_addr: str, subject: str, body: str) -> dict[str, Any]:
    created_at = _now()
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO email_drafts (to_addr, subject, body, created_at) VALUES (?, ?, ?, ?)",
            (to_addr.strip(), subject.strip(), body.strip(), created_at),
        )
        draft_id = int(cur.lastrowid)
    return {
        "id": draft_id,
        "to": to_addr.strip(),
        "subject": subject.strip(),
        "body": body.strip(),
        "created_at": created_at,
    }


def create_pending_action(action_type: str, summary: str, payload: dict[str, Any]) -> dict[str, Any]:
    created_at = _now()
    payload_json = json.dumps(payload, ensure_ascii=False)
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO pending_actions
                (action_type, summary, payload_json, status, created_at)
            VALUES (?, ?, ?, 'pending', ?)
            """,
            (action_type, summary, payload_json, created_at),
        )
        action_id = int(cur.lastrowid)
    return {
        "id": action_id,
        "action_type": action_type,
        "summary": summary,
        "payload": payload,
        "status": "pending",
        "created_at": created_at,
        "resolved_at": None,
    }


def get_action(action_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            """
            SELECT id, action_type, summary, payload_json, status, created_at, resolved_at
            FROM pending_actions WHERE id = ?
            """,
            (action_id,),
        ).fetchone()
    if row is None:
        return None
    return _public_action(row)


def list_actions(status: str = "pending") -> list[dict[str, Any]]:
    with connect() as conn:
        if status == "all":
            rows = conn.execute(
                """
                SELECT id, action_type, summary, payload_json, status, created_at, resolved_at
                FROM pending_actions ORDER BY id DESC LIMIT ?
                """,
                (LIST_LIMIT,),
            ).fetchall()
        else:
            if status not in ALLOWED_STATUS:
                raise ValueError("Stato non valido")
            rows = conn.execute(
                """
                SELECT id, action_type, summary, payload_json, status, created_at, resolved_at
                FROM pending_actions WHERE status = ? ORDER BY id DESC LIMIT ?
                """,
                (status, LIST_LIMIT),
            ).fetchall()
    return [_public_action(row) for row in rows]


def claim_action(action_id: int) -> dict[str, Any] | None:
    """Passa un'azione da pending a executing in modo atomico. None se non era pending."""
    with connect() as conn:
        cur = conn.execute(
            """
            UPDATE pending_actions
            SET status = 'executing'
            WHERE id = ? AND status = 'pending'
            """,
            (action_id,),
        )
        if cur.rowcount != 1:
            return None
        row = conn.execute(
            """
            SELECT id, action_type, summary, payload_json, status, created_at, resolved_at
            FROM pending_actions WHERE id = ?
            """,
            (action_id,),
        ).fetchone()
    if row is None:
        return None
    return _public_action(row)


def release_action(action_id: int) -> dict[str, Any] | None:
    """Riporta un'azione executing a pending dopo un errore di esecuzione."""
    with connect() as conn:
        cur = conn.execute(
            """
            UPDATE pending_actions
            SET status = 'pending', resolved_at = NULL
            WHERE id = ? AND status = 'executing'
            """,
            (action_id,),
        )
        if cur.rowcount != 1:
            return None
        row = conn.execute(
            """
            SELECT id, action_type, summary, payload_json, status, created_at, resolved_at
            FROM pending_actions WHERE id = ?
            """,
            (action_id,),
        ).fetchone()
    if row is None:
        return None
    return _public_action(row)


def resolve_action(action_id: int, status: str, *, from_status: str = "pending") -> dict[str, Any] | None:
    """Marca un'azione come executed o cancelled. Ritorna None se lo stato di partenza non coincide."""
    if status not in {"executed", "cancelled"}:
        raise ValueError("Stato finale non valido")
    if from_status not in {"pending", "executing"}:
        raise ValueError("Stato di partenza non valido")
    resolved_at = _now()
    with connect() as conn:
        cur = conn.execute(
            """
            UPDATE pending_actions
            SET status = ?, resolved_at = ?
            WHERE id = ? AND status = ?
            """,
            (status, resolved_at, action_id, from_status),
        )
        if cur.rowcount != 1:
            return None
        row = conn.execute(
            """
            SELECT id, action_type, summary, payload_json, status, created_at, resolved_at
            FROM pending_actions WHERE id = ?
            """,
            (action_id,),
        ).fetchone()
    if row is None:
        return None
    return _public_action(row)


def _public_action(row: sqlite3.Row) -> dict[str, Any]:
    data = dict(row)
    try:
        data["payload"] = json.loads(data.pop("payload_json"))
    except json.JSONDecodeError:
        data["payload"] = {}
        data.pop("payload_json", None)
    return data
