from __future__ import annotations

import pytest

from app import storage, tools
from app.privacy import redact_pii
from app.router import (
    RoutingDecision,
    complete_routed,
    execute_tool,
    route,
)


PRIVACY_PROMPT = "Riassumi le email non lette e non inviare nulla al cloud."
COMPLEX_DRAFT_PROMPT = (
    "Scrivi una bozza email diplomatica a mario@example.com per rinegoziare "
    "il contratto, tenendo conto dei vincoli legali, del tono istituzionale "
    "e di tre scenari alternativi di pagamento."
)


def test_local_only_privacy_stays_on_local_model():
    seen: list[str] = []

    def spy(name: str):
        def _call(prompt: str) -> str:
            seen.append(name)
            return f"{name}:{prompt}"

        return _call

    decision = route(
        PRIVACY_PROMPT,
        classifier=lambda _message: {
            "intent": "email_triage",
            "privacy_level": "local_only",
            "complexity": "high",
            "target_model": "cloud_frontier",
            "needs_approval": False,
            "reason": "proposta LLM non affidabile",
            "action_plan": ["gmail.search"],
        },
    )

    assert isinstance(decision, RoutingDecision)
    assert decision.privacy_level == "local_only"
    assert decision.target_model == "local"

    result = complete_routed(
        PRIVACY_PROMPT,
        decision,
        callers={
            "local": spy("local"),
            "cloud_fast": spy("cloud_fast"),
            "cloud_frontier": spy("cloud_frontier"),
        },
    )

    assert seen == ["local"]
    assert result["target_model"] == "local"
    assert result["cloud_called"] is False


def test_complex_email_draft_escalates_to_cloud_frontier():
    decision = route(COMPLEX_DRAFT_PROMPT)

    assert decision.intent == "email_draft"
    assert decision.complexity == "high"
    assert decision.target_model == "cloud_frontier"

    overridden = route(
        COMPLEX_DRAFT_PROMPT,
        classifier=lambda _message: {
            "intent": "email_draft",
            "privacy_level": "cloud_ok",
            "complexity": "high",
            "target_model": "local",
            "needs_approval": False,
            "reason": "LLM sottostima la complessità",
            "action_plan": ["create_email_draft"],
        },
    )
    assert overridden.target_model == "cloud_frontier"


def test_gmail_send_creates_draft_and_pending_approval(monkeypatch):
    sent = {"called": False}

    def boom(*_args, **_kwargs):
        sent["called"] = True
        raise AssertionError("gmail.send non deve inviare senza approvazione")

    monkeypatch.setattr(tools, "execute_confirmed_sensitive", boom)

    payload = {
        "to": "mario@example.com",
        "subject": "Ciao",
        "body": "Ci sentiamo domani",
    }
    result = execute_tool("gmail.send", payload)

    assert sent["called"] is False
    assert result["sent"] is False
    assert result["draft"]["to"] == "mario@example.com"
    assert result["draft"]["subject"] == "Ciao"
    assert result["pending_approvals"]
    card = result["pending_approvals"][0]
    assert card["status"] == "pending"
    assert card["message_id"]
    assert card["idempotency_key"] == card["message_id"]
    assert card["action_type"] in {"gmail.send", "send_email"}

    replay = execute_tool("gmail.send", payload)
    assert replay["pending_approvals"][0]["message_id"] == card["message_id"]
    assert replay["draft"]["id"] == result["draft"]["id"]
    assert storage.list_actions("pending")
    assert len(storage.list_actions("pending")) == 1


def test_redacted_ok_strips_pii_before_cloud():
    raw = "Scrivi a mario@example.com, codice 847291, IBAN IT60X0542811101000000123456"
    redacted = redact_pii(raw)

    assert "mario@example.com" not in redacted
    assert "847291" not in redacted
    assert "IT60X0542811101000000123456" not in redacted

    seen: list[str] = []

    def cloud(prompt: str) -> str:
        seen.append(prompt)
        return "ok"

    decision = route(
        raw,
        classifier=lambda _message: {
            "intent": "email_draft",
            "privacy_level": "redacted_ok",
            "complexity": "medium",
            "target_model": "cloud_fast",
            "needs_approval": False,
            "reason": "bozza media",
            "action_plan": ["create_email_draft"],
        },
    )
    complete_routed(
        raw,
        decision,
        callers={
            "local": lambda prompt: prompt,
            "cloud_fast": cloud,
            "cloud_frontier": cloud,
        },
    )
    assert seen
    assert "mario@example.com" not in seen[0]
    assert "IT60X0542811101000000123456" not in seen[0]


def test_complex_fallback_to_local_sets_degraded_status():
    decision = route(
        COMPLEX_DRAFT_PROMPT,
        classifier=lambda _message: {
            "intent": "email_draft",
            "privacy_level": "cloud_ok",
            "complexity": "high",
            "target_model": "cloud_frontier",
            "needs_approval": False,
            "reason": "bozza complessa",
            "action_plan": ["create_email_draft"],
        },
    )

    def fail(_prompt: str) -> str:
        raise RuntimeError("modello non disponibile")

    result = complete_routed(
        COMPLEX_DRAFT_PROMPT,
        decision,
        callers={
            "cloud_frontier": fail,
            "cloud_fast": fail,
            "local": lambda prompt: f"locale:{prompt[:12]}",
        },
    )

    assert result["target_model"] == "local"
    assert result["status"] == "degraded_local"


def test_read_tools_run_without_approval():
    events = execute_tool("calendar.list_events", {})
    mail = execute_tool("gmail.search", {})

    assert events["needs_approval"] is False
    assert "today" in events["result"]
    assert mail["needs_approval"] is False
    assert "emails" in mail["result"]


def test_calendar_write_requires_approval():
    created = execute_tool(
        "calendar.create_event",
        {"title": "Stand-up", "start": "2026-12-28 09:15"},
    )
    updated = execute_tool(
        "calendar.update_event",
        {"event_id": "evt-1", "start": "2026-12-28 10:00"},
    )

    assert created["executed"] is False
    assert created["pending_approvals"]
    assert updated["executed"] is False
    assert updated["pending_approvals"]

    confirmed = tools.execute_confirmed_sensitive(
        "calendar.create_event",
        created["pending_approvals"][0]["payload"],
    )
    assert "simulazione" in confirmed.lower()


def test_routing_decision_rejects_unknown_intent():
    with pytest.raises(Exception):
        RoutingDecision.model_validate(
            {
                "intent": "hack_the_planet",
                "privacy_level": "cloud_ok",
                "complexity": "low",
                "target_model": "local",
                "needs_approval": False,
                "reason": "no",
                "action_plan": [],
            }
        )
