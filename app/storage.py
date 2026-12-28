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
ACTIVE_SESSION_KEY = "active_chat_session"
DEFAULT_SESSION_TITLE = "Nuova chat"
LEGACY_SESSION_TITLE = "Conversazione"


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

            CREATE TABLE IF NOT EXISTS chat_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                session_id INTEGER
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
        _ensure_chat_sessions(conn)


def _rows(rows: list[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}


def _ensure_chat_sessions(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS chat_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    columns = _table_columns(conn, "chat_messages")
    if "session_id" not in columns:
        conn.execute("ALTER TABLE chat_messages ADD COLUMN session_id INTEGER")

    now = _now()
    session_row = conn.execute("SELECT id FROM chat_sessions ORDER BY id ASC LIMIT 1").fetchone()
    if session_row is None:
        has_messages = conn.execute("SELECT 1 FROM chat_messages LIMIT 1").fetchone() is not None
        title = LEGACY_SESSION_TITLE if has_messages else DEFAULT_SESSION_TITLE
        cur = conn.execute(
            "INSERT INTO chat_sessions (title, created_at, updated_at) VALUES (?, ?, ?)",
            (title, now, now),
        )
        session_id = int(cur.lastrowid)
    else:
        session_id = int(session_row["id"])

    conn.execute(
        "UPDATE chat_messages SET session_id = ? WHERE session_id IS NULL",
        (session_id,),
    )
    active = conn.execute(
        "SELECT value FROM app_settings WHERE key = ?",
        (ACTIVE_SESSION_KEY,),
    ).fetchone()
    if active is None:
        conn.execute(
            "INSERT INTO app_settings (key, value) VALUES (?, ?)",
            (ACTIVE_SESSION_KEY, str(session_id)),
        )
    else:
        try:
            active_id = int(str(active["value"]))
        except ValueError:
            active_id = session_id
        exists = conn.execute("SELECT 1 FROM chat_sessions WHERE id = ?", (active_id,)).fetchone()
        if exists is None:
            conn.execute(
                "UPDATE app_settings SET value = ? WHERE key = ?",
                (str(session_id), ACTIVE_SESSION_KEY),
            )


def _session_dict(row: sqlite3.Row, preview: str = "") -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "title": row["title"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "preview": preview,
    }


def active_chat_session_id() -> int:
    with connect() as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = ?",
            (ACTIVE_SESSION_KEY,),
        ).fetchone()
        if row is not None:
            try:
                session_id = int(str(row["value"]))
            except ValueError:
                session_id = 0
            exists = conn.execute("SELECT id FROM chat_sessions WHERE id = ?", (session_id,)).fetchone()
            if exists is not None:
                return session_id
        fallback = conn.execute("SELECT id FROM chat_sessions ORDER BY id DESC LIMIT 1").fetchone()
        if fallback is None:
            now = _now()
            cur = conn.execute(
                "INSERT INTO chat_sessions (title, created_at, updated_at) VALUES (?, ?, ?)",
                (DEFAULT_SESSION_TITLE, now, now),
            )
            session_id = int(cur.lastrowid)
        else:
            session_id = int(fallback["id"])
        conn.execute(
            """
            INSERT INTO app_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (ACTIVE_SESSION_KEY, str(session_id)),
        )
        return session_id


def list_chat_sessions(query: str = "") -> list[dict[str, Any]]:
    needle = (query or "").strip()
    with connect() as conn:
        if needle:
            like = f"%{needle}%"
            rows = conn.execute(
                """
                SELECT DISTINCT s.id, s.title, s.created_at, s.updated_at
                FROM chat_sessions s
                LEFT JOIN chat_messages m ON m.session_id = s.id
                WHERE s.title LIKE ? OR m.content LIKE ?
                ORDER BY s.updated_at DESC, s.id DESC
                """,
                (like, like),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, title, created_at, updated_at
                FROM chat_sessions
                ORDER BY updated_at DESC, id DESC
                """
            ).fetchall()
        sessions: list[dict[str, Any]] = []
        for row in rows:
            preview_row = conn.execute(
                """
                SELECT content FROM chat_messages
                WHERE session_id = ?
                ORDER BY id DESC LIMIT 1
                """,
                (int(row["id"]),),
            ).fetchone()
            preview = str(preview_row["content"])[:120] if preview_row else ""
            sessions.append(_session_dict(row, preview))
    return sessions


def create_chat_session(title: str = DEFAULT_SESSION_TITLE) -> dict[str, Any]:
    now = _now()
    clean = (title or DEFAULT_SESSION_TITLE).strip() or DEFAULT_SESSION_TITLE
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO chat_sessions (title, created_at, updated_at) VALUES (?, ?, ?)",
            (clean, now, now),
        )
        session_id = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO app_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (ACTIVE_SESSION_KEY, str(session_id)),
        )
        row = conn.execute(
            "SELECT id, title, created_at, updated_at FROM chat_sessions WHERE id = ?",
            (session_id,),
        ).fetchone()
    return _session_dict(row)


def activate_chat_session(session_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT id, title, created_at, updated_at FROM chat_sessions WHERE id = ?",
            (int(session_id),),
        ).fetchone()
        if row is None:
            return None
        conn.execute(
            """
            INSERT INTO app_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (ACTIVE_SESSION_KEY, str(int(session_id))),
        )
    return _session_dict(row)


def append_chat_message(role: str, content: str, session_id: int | None = None) -> dict[str, Any]:
    if role not in {"user", "assistant"}:
        raise ValueError("Ruolo chat non valido")
    created_at = _now()
    text = content.strip()
    target_session = int(session_id) if session_id is not None else active_chat_session_id()
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO chat_messages (role, content, created_at, session_id)
            VALUES (?, ?, ?, ?)
            """,
            (role, text, created_at, target_session),
        )
        message_id = int(cur.lastrowid)
        conn.execute(
            "UPDATE chat_sessions SET updated_at = ? WHERE id = ?",
            (created_at, target_session),
        )
        if role == "user":
            current = conn.execute(
                "SELECT title FROM chat_sessions WHERE id = ?",
                (target_session,),
            ).fetchone()
            if current is not None and current["title"] in {DEFAULT_SESSION_TITLE, LEGACY_SESSION_TITLE}:
                next_title = text.replace("\n", " ").strip()[:48] or DEFAULT_SESSION_TITLE
                conn.execute(
                    "UPDATE chat_sessions SET title = ? WHERE id = ?",
                    (next_title, target_session),
                )
    return {
        "id": message_id,
        "role": role,
        "content": text,
        "created_at": created_at,
        "session_id": target_session,
    }


def list_chat_messages(limit: int = 24, session_id: int | None = None) -> list[dict[str, Any]]:
    capped = max(1, min(int(limit), 100))
    target_session = int(session_id) if session_id is not None else active_chat_session_id()
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id, role, content, created_at, session_id
            FROM chat_messages
            WHERE session_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (target_session, capped),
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
