from __future__ import annotations

from app import agent


def test_provider_prefers_gemini_when_multiple_keys(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    status = agent.llm_status()
    assert status["mode"] == "llm"
    assert status["provider"] == "gemini"


def test_forced_provider_without_key_stays_local(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    status = agent.llm_status()
    assert status["mode"] == "local"
    assert status["provider"] == "openai"


def test_placeholder_keys_are_ignored(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "changeme")
    status = agent.llm_status()
    assert status["mode"] == "local"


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


def test_llm_failure_falls_back_without_leaking_exception(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")

    def boom(_message: str):
        raise RuntimeError("secret-token-should-not-leak")

    monkeypatch.setattr(agent, "cloud_decide", boom)
    result = agent.handle("Raccontami una barzelletta")
    assert result["mode"] == "local"
    assert "secret-token-should-not-leak" not in result["reply"]
    assert "RuntimeError" in result["reply"]


def test_post_json_rejects_non_http_url():
    try:
        agent._post_json("file:///etc/passwd", {}, {})
        raise AssertionError("URL non HTTP doveva essere rifiutato")
    except RuntimeError as exc:
        assert "non valido" in str(exc)
