from __future__ import annotations

import pytest

from app import agent


def test_local_help_and_note_roundtrip():
    help_reply = agent.handle("aiuto")
    assert help_reply["mode"] == "local"
    assert "Riassumi le email" in help_reply["reply"]

    saved = agent.handle("Crea una nota titolo: Spesa contenuto: Comprare il latte")
    assert saved["tool"] == "save_note"
    listed = agent.handle("Mostra le note")
    assert "Spesa" in listed["reply"]
    assert "Comprare il latte" in listed["reply"]


def test_sensitive_email_is_queued_not_sent():
    result = agent.handle(
        "Invia una email a mario@example.com oggetto: Ciao corpo: Ci sentiamo domani"
    )
    assert result["pending_action"] is not None
    assert result["pending_action"]["action_type"] == "send_email"
    assert "Non è stata eseguita" in result["reply"]


def test_llm_failure_does_not_leak_exception(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("secret-token-should-not-leak")

    monkeypatch.setattr(agent, "resolve_selected", lambda: {
        "id": "gemini:gemini-2.5-flash",
        "provider": "gemini",
        "model": "gemini-2.5-flash",
        "available": True,
        "supports_tools": True,
    })
    monkeypatch.setattr(agent, "llm_status", lambda: {
        "mode": "llm",
        "provider": "gemini",
        "selected": "gemini:gemini-2.5-flash",
        "available": True,
        "supports_tools": True,
    })
    monkeypatch.setattr(agent, "_run_llm_loop", boom)

    result = agent.handle("Raccontami una barzelletta")
    assert result["mode"] == "llm"
    assert "secret-token-should-not-leak" not in result["reply"]


def test_post_json_rejects_non_http_url():
    with pytest.raises(RuntimeError, match="non valido"):
        agent._post_json("file:///etc/passwd", {}, {})
