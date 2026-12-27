from __future__ import annotations

import pytest

from app import tools


def test_email_rejects_header_injection():
    with pytest.raises(ValueError, match="caratteri non consentiti"):
        tools.queue_sensitive(
            "send_email",
            {
                "to": "mario@example.com\nBcc: attacker@example.com",
                "subject": "Ciao",
                "body": "Test",
            },
        )


def test_email_rejects_display_name_and_invalid_address():
    with pytest.raises(ValueError, match="solo indirizzo"):
        tools.run_safe(
            "create_email_draft",
            {"to": "Mario <mario@example.com>", "subject": "Ciao", "body": "Test"},
        )
    with pytest.raises(ValueError, match="indirizzo email"):
        tools.run_safe(
            "create_email_draft",
            {"to": "non-una-email", "subject": "Ciao", "body": "Test"},
        )


def test_note_length_limits():
    with pytest.raises(ValueError, match="troppo lungo"):
        tools.run_safe("save_note", {"title": "x" * 201, "content": "ok"})
    with pytest.raises(ValueError, match="troppo lungo"):
        tools.run_safe("save_note", {"title": "ok", "content": "y" * 8001})


def test_reminder_due_date_validation():
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        tools.run_safe("add_reminder", {"text": "Chiamare Marco", "due_date": "domani"})
    with pytest.raises(ValueError, match="data valida"):
        tools.run_safe("add_reminder", {"text": "Chiamare Marco", "due_date": "2026-13-40"})
    saved = tools.run_safe(
        "add_reminder",
        {"text": "Chiamare Marco", "due_date": "2026-12-27 09:30"},
    )
    assert saved["reminder"]["due_date"] == "2026-12-27 09:30"


def test_mock_calendar_without_credentials():
    result = tools.run_safe("list_calendar_events", {})
    assert result["is_mock"] is True


def test_calendar_error_is_not_replaced_by_mock(monkeypatch):
    monkeypatch.setattr(tools, "google_configured", lambda: True)

    def boom():
        raise RuntimeError("token scaduto")

    monkeypatch.setattr(tools, "_calendar_service", boom)
    with pytest.raises(ValueError, match="Google Calendar"):
        tools.run_safe("list_calendar_events", {})


def test_gmail_error_is_not_replaced_by_mock(monkeypatch):
    monkeypatch.setattr(tools, "google_configured", lambda: True)

    def boom():
        raise RuntimeError("quota")

    monkeypatch.setattr(tools, "_gmail_service", boom)
    with pytest.raises(ValueError, match="Gmail"):
        tools.run_safe("summarize_unread_emails", {})


def test_delete_file_rejects_path_traversal():
    with pytest.raises(ValueError, match="non consentito"):
        tools.queue_sensitive("delete_file", {"filename": "..\\secret.txt"})
