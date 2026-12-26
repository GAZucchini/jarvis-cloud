"""Ciclo agente: risultati tool al modello, memoria breve, fast-path stretto."""

from __future__ import annotations

from app import agent, storage


def _enable_llm(monkeypatch) -> None:
    monkeypatch.setattr(
        agent,
        "llm_status",
        lambda: {"mode": "llm", "provider": "gemini", "model": "test-model"},
    )


def test_llm_reply_uses_tool_results(isolated_db, monkeypatch):
    _enable_llm(monkeypatch)
    seen: list[list[dict]] = []

    def fake_cloud_decide(message, transcript=None):
        transcript = list(transcript or [])
        seen.append(transcript)
        if any(item.get("role") == "tool" for item in transcript):
            tool_text = " ".join(str(item.get("content") or "") for item in transcript if item.get("role") == "tool")
            assert "fattura" in tool_text.lower() or "email" in tool_text.lower()
            return [], "Hai una fattura in scadenza e una call da confermare."
        return [{"name": "summarize_unread_emails", "arguments": {}}], ""

    monkeypatch.setattr(agent, "cloud_decide", fake_cloud_decide)

    result = agent.handle("Riassumi le email")

    assert result["mode"] == "llm"
    assert result["reply"] == "Hai una fattura in scadenza e una call da confermare."
    assert any(item.get("role") == "tool" for transcript in seen for item in transcript)


def test_followup_receives_previous_turns(isolated_db, monkeypatch):
    _enable_llm(monkeypatch)
    transcripts: list[list[dict]] = []

    def fake_cloud_decide(message, transcript=None):
        transcripts.append(list(transcript or []))
        if message == "Come organizzo la giornata?":
            return [], "Parti dalla call delle 14."
        return [], "Domani tieni libera la mattina."

    monkeypatch.setattr(agent, "cloud_decide", fake_cloud_decide)

    first = agent.handle("Come organizzo la giornata?")
    second = agent.handle("E domani?")

    assert first["reply"] == "Parti dalla call delle 14."
    assert second["reply"] == "Domani tieni libera la mattina."
    followup = transcripts[-1]
    joined = " ".join(str(item.get("content") or "") for item in followup)
    assert "Come organizzo la giornata?" in joined
    assert "Parti dalla call delle 14." in joined
    assert "E domani?" in joined


def test_summarize_emails_skips_fast_path_when_llm_is_on(isolated_db, monkeypatch):
    _enable_llm(monkeypatch)
    called = {"count": 0}

    def fake_cloud_decide(message, transcript=None):
        called["count"] += 1
        if any(item.get("role") == "tool" for item in (transcript or [])):
            return [], "Riassunto dal modello."
        return [{"name": "summarize_unread_emails", "arguments": {}}], ""

    monkeypatch.setattr(agent, "cloud_decide", fake_cloud_decide)

    result = agent.handle("Riassumi le email")

    assert called["count"] >= 1
    assert result["mode"] == "llm"
    assert result["reply"] == "Riassunto dal modello."


def test_list_notes_stays_on_fast_path_when_llm_is_on(isolated_db, monkeypatch):
    _enable_llm(monkeypatch)
    storage.save_note("Spesa", "Comprare il latte")

    def boom(message, transcript=None):
        raise AssertionError("Il fast-path non deve chiamare l'LLM")

    monkeypatch.setattr(agent, "cloud_decide", boom)

    result = agent.handle("Mostra le note")

    assert result["mode"] == "local"
    assert "Spesa" in result["reply"]
    assert result["tool"] == "list_notes"


def test_sensitive_email_stays_pending_without_claiming_send(isolated_db, monkeypatch):
    _enable_llm(monkeypatch)

    def fake_cloud_decide(message, transcript=None):
        if any(item.get("role") == "tool" for item in (transcript or [])):
            raise AssertionError("Un'azione sensibile non deve tornare al modello come già eseguita")
        return [
            {
                "name": "send_email",
                "arguments": {
                    "to": "mario@example.com",
                    "subject": "Ciao",
                    "body": "Ci sentiamo domani",
                },
            }
        ], "Email inviata."

    monkeypatch.setattr(agent, "cloud_decide", fake_cloud_decide)

    result = agent.handle("Invia una email a mario@example.com oggetto: Ciao corpo: Ci sentiamo domani")

    assert result["pending_action"] is not None
    assert result["pending_action"]["status"] == "pending"
    assert "inviata" not in result["reply"].lower()
    assert "conferma" in result["reply"].lower()


def test_llm_error_falls_back_to_local_parser(isolated_db, monkeypatch):
    _enable_llm(monkeypatch)

    def boom(message, transcript=None):
        raise RuntimeError("429 Too Many Requests")

    monkeypatch.setattr(agent, "cloud_decide", boom)

    result = agent.handle("Riassumi le email")

    assert result["mode"] == "local"
    assert "LLM non raggiungibile" in result["reply"]
    assert result["tool"] == "summarize_unread_emails"


def test_local_mode_still_lists_emails_without_llm(isolated_db, monkeypatch):
    monkeypatch.setattr(
        agent,
        "llm_status",
        lambda: {"mode": "local", "provider": None, "model": None},
    )

    result = agent.handle("Riassumi le email")

    assert result["mode"] == "local"
    assert result["tool"] == "summarize_unread_emails"
    assert "email" in result["reply"].lower()
