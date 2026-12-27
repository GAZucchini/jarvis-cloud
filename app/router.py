"""Routing ibrido: classificazione locale e policy deterministica."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator

from . import storage, tools
from .paths import BASE_DIR, RESOURCE_DIR
from .privacy import redact_pii

Intent = Literal[
    "email_triage",
    "email_draft",
    "email_send",
    "calendar_check",
    "calendar_create",
    "calendar_reschedule",
    "daily_briefing",
    "other",
]
PrivacyLevel = Literal["local_only", "redacted_ok", "cloud_ok"]
Complexity = Literal["low", "medium", "high"]
TargetModel = Literal["local", "cloud_fast", "cloud_frontier"]

Classifier = Callable[[str], Union[dict[str, Any], "RoutingDecision"]]
ModelCaller = Callable[[str], str]

TOOL_ALIASES = {
    "gmail.search": "summarize_unread_emails",
    "calendar.list_events": "list_calendar_events",
    "gmail.create_draft": "create_email_draft",
    "gmail.send": "send_email",
}

HIGH_DRAFT_MARKERS = (
    "diplomatic",
    "legale",
    "legali",
    "negozia",
    "rinegozia",
    "scenari",
    "vincol",
    "istituzional",
    "articolat",
    "formale",
    "controproposta",
)
HIGH_RESCHEDULE_MARKERS = (
    "conflitt",
    "partecipant",
    "fuso",
    "ricorrente",
    "tutti i",
    "catena",
)
LOCAL_ONLY_MARKERS = (
    "solo locale",
    "soltanto in locale",
    "non inviare nulla al cloud",
    "non mandare al cloud",
    "resta in locale",
    "privacy locale",
    "local only",
    "local_only",
)


class RoutingDecision(BaseModel):
    """Decisione di routing validata. La policy deterministica può riscrivere i campi."""

    model_config = ConfigDict(extra="forbid")

    intent: Intent
    privacy_level: PrivacyLevel
    complexity: Complexity
    target_model: TargetModel
    needs_approval: bool
    reason: str = Field(min_length=1)
    action_plan: list[str]

    @field_validator("action_plan", mode="before")
    @classmethod
    def coerce_action_plan(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            text = value.strip()
            return [text] if text else []
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        raise ValueError("action_plan deve essere una lista o una stringa")


def load_router_config() -> dict[str, Any]:
    for root in (BASE_DIR, RESOURCE_DIR):
        path = Path(root) / "router_config.json"
        if path.is_file():
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                return payload
    raise FileNotFoundError("router_config.json non trovato")


def route(message: str, classifier: Classifier | None = None) -> RoutingDecision:
    text = (message or "").strip()
    if not text:
        raise ValueError("Scrivi un messaggio")
    local_guess = classify_locally(text)
    raw = classifier(text) if classifier is not None else local_guess
    merged = _merge_classification(local_guess, raw)
    decision = RoutingDecision.model_validate(merged)
    return enforce_policy(decision, text)


def classify_locally(message: str) -> dict[str, Any]:
    """Classificazione locale euristica, senza rete e senza fidarsi di un LLM cloud."""
    normalized = _normalize(message)
    intent = _infer_intent(normalized)
    privacy = _infer_privacy(message, normalized)
    complexity = _infer_complexity(normalized, intent)
    plan = _action_plan(intent)
    return {
        "intent": intent,
        "privacy_level": privacy,
        "complexity": complexity,
        "target_model": "local",
        "needs_approval": intent in {"email_send", "calendar_create", "calendar_reschedule"},
        "reason": "Classificazione locale in attesa della policy deterministica.",
        "action_plan": plan,
    }


def enforce_policy(decision: RoutingDecision, message: str = "") -> RoutingDecision:
    config = load_router_config()
    intent = decision.intent
    privacy = decision.privacy_level
    complexity = decision.complexity
    if _normalize(message) and _infer_privacy(message, _normalize(message)) == "local_only":
        privacy = "local_only"

    local_intents = set(config.get("local_intents") or [])
    frontier_intents = set(config.get("frontier_intents") or [])
    approval_intents = set(config.get("approval_intents") or [])

    if privacy == "local_only" or intent in local_intents or complexity == "low":
        target: TargetModel = "local"
        reason = "Policy: locale per privacy local_only, triage, briefing o bassa complessità."
    elif complexity == "high" and intent in frontier_intents:
        target = "cloud_frontier"
        reason = "Policy: cloud_frontier solo per bozza o riprogrammazione complesse."
    elif complexity == "medium":
        target = "cloud_fast"
        reason = "Policy: cloud_fast per i task di complessità media."
    else:
        target = "cloud_fast"
        reason = "Policy: cloud_fast; cloud_frontier resta riservato a bozza o riprogrammazione complesse."

    needs_approval = intent in approval_intents
    return decision.model_copy(
        update={
            "privacy_level": privacy,
            "target_model": target,
            "needs_approval": needs_approval,
            "reason": reason,
        }
    )


def prepare_cloud_prompt(message: str, decision: RoutingDecision) -> str:
    if decision.privacy_level == "local_only":
        raise PermissionError("privacy_level local_only: invio al cloud bloccato")
    if decision.privacy_level == "redacted_ok":
        return str(redact_pii(message))
    return message


def complete_routed(
    message: str,
    decision: RoutingDecision | None = None,
    callers: dict[str, ModelCaller] | None = None,
) -> dict[str, Any]:
    routed = decision or route(message)
    config = load_router_config()
    fallback_map = config.get("fallback") or {}
    chain = list(fallback_map.get(routed.target_model) or [routed.target_model])
    if routed.privacy_level == "local_only":
        chain = ["local"]

    invoke = callers or {}
    last_error: Exception | None = None
    used: TargetModel | None = None
    output = ""

    for candidate in chain:
        if routed.privacy_level == "local_only" and candidate != "local":
            continue
        caller = invoke.get(candidate)
        if caller is None:
            last_error = RuntimeError(f"Modello {candidate} non disponibile")
            continue
        prompt = message if candidate == "local" else prepare_cloud_prompt(message, routed)
        try:
            output = caller(prompt)
            used = candidate  # type: ignore[assignment]
            break
        except PermissionError:
            raise
        except Exception as exc:
            last_error = exc
            continue

    if used is None:
        raise RuntimeError("Nessun modello disponibile per il routing") from last_error

    status = "ok"
    if routed.complexity == "high" and used == "local" and routed.target_model != "local":
        status = "degraded_local"

    return {
        "status": status,
        "target_model": used,
        "requested_model": routed.target_model,
        "privacy_level": routed.privacy_level,
        "cloud_called": used != "local",
        "output": output,
        "decision": routed.model_dump(),
    }


def execute_tool(name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    tool_name = (name or "").strip()
    payload = dict(args or {})
    canonical = TOOL_ALIASES.get(tool_name, tool_name)
    config = load_router_config()
    read_tools = set(config.get("read_tools") or [])
    write_tools = set(config.get("write_tools") or [])
    draft_tools = set(config.get("draft_tools") or [])

    read_names = {
        "summarize_unread_emails",
        "list_calendar_events",
        "list_notes",
        "list_reminders",
    }
    if tool_name in read_tools or canonical in read_tools or canonical in read_names:
        mapped = canonical if canonical in read_names else TOOL_ALIASES.get(tool_name, canonical)
        if mapped not in tools.SAFE_TOOL_NAMES:
            raise ValueError(f"Strumento di lettura sconosciuto: {tool_name}")
        result = tools.run_safe(mapped, payload)
        return {
            "tool": tool_name,
            "needs_approval": False,
            "executed": True,
            "sent": False,
            "result": result,
            "pending_approvals": [],
        }

    if tool_name in draft_tools or canonical == "create_email_draft":
        created = tools.run_safe("create_email_draft", payload)
        return {
            "tool": tool_name,
            "needs_approval": False,
            "executed": True,
            "sent": False,
            "draft": created["draft"],
            "result": created,
            "pending_approvals": [],
        }

    if tool_name in write_tools or canonical in write_tools or canonical == "send_email":
        if canonical == "send_email" or tool_name in {"gmail.send", "send_email"}:
            return _queue_gmail_send(tool_name, payload)
        return _queue_calendar_write(tool_name, payload)

    raise ValueError(f"Strumento non gestito dal router: {tool_name}")


def _queue_gmail_send(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    to_addr = str(args.get("to") or "").strip()
    subject = str(args.get("subject") or "").strip()
    body = str(args.get("body") or "").strip()
    message_id = _message_id(to_addr, subject, body)
    existing = _find_pending_by_message_id(message_id)
    if existing is not None:
        stored_draft = existing["payload"].get("draft") or {
            "id": existing["payload"].get("draft_id"),
            "to": existing["payload"].get("to"),
            "subject": existing["payload"].get("subject"),
            "body": existing["payload"].get("body"),
        }
        return {
            "tool": tool_name,
            "needs_approval": True,
            "executed": False,
            "sent": False,
            "draft": stored_draft,
            "pending_approvals": [_approval_card(existing, message_id)],
        }

    created = tools.run_safe("create_email_draft", args)
    draft = created["draft"]
    pending = storage.create_pending_action(
        "send_email",
        f"Inviare un'email a {draft['to']} — {draft['subject']}",
        {
            "to": draft["to"],
            "subject": draft["subject"],
            "body": draft["body"],
            "message_id": message_id,
            "draft": draft,
            "draft_id": draft["id"],
        },
    )
    return {
        "tool": tool_name,
        "needs_approval": True,
        "executed": False,
        "sent": False,
        "draft": draft,
        "pending_approvals": [_approval_card(pending, message_id)],
    }


def _queue_calendar_write(tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
    message_id = _message_id(tool_name, json.dumps(args, sort_keys=True, ensure_ascii=False))
    existing = _find_pending_by_message_id(message_id)
    if existing is None:
        summary = (
            f"Creare evento calendario: {args.get('title') or args.get('summary') or 'evento'}"
            if "create" in tool_name
            else f"Aggiornare evento calendario: {args.get('event_id') or 'evento'}"
        )
        existing = storage.create_pending_action(
            tool_name,
            summary,
            {**args, "message_id": message_id},
        )
    return {
        "tool": tool_name,
        "needs_approval": True,
        "executed": False,
        "sent": False,
        "pending_approvals": [_approval_card(existing, message_id)],
    }


def _approval_card(action: dict[str, Any], message_id: str) -> dict[str, Any]:
    return {
        "id": action["id"],
        "action_type": action["action_type"],
        "summary": action["summary"],
        "status": action["status"],
        "payload": action["payload"],
        "message_id": message_id,
        "idempotency_key": message_id,
    }


def _find_pending_by_message_id(message_id: str) -> dict[str, Any] | None:
    for action in storage.list_actions("pending"):
        payload = action.get("payload") or {}
        if payload.get("message_id") == message_id:
            return action
    return None


def _message_id(*parts: str) -> str:
    blob = "|".join(part.strip() for part in parts)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]


def _merge_classification(local_guess: dict[str, Any], raw: Any) -> dict[str, Any]:
    if isinstance(raw, RoutingDecision):
        incoming = raw.model_dump()
    elif isinstance(raw, dict):
        incoming = dict(raw)
    else:
        raise ValueError("La classificazione deve essere un oggetto")
    merged = dict(local_guess)
    for key, value in incoming.items():
        if value is not None:
            merged[key] = value
    return merged


def _infer_intent(normalized: str) -> Intent:
    if re.search(r"\b(briefing|riassunto della giornata|riepilogo giornaliero|daily briefing)\b", normalized):
        return "daily_briefing"
    if re.search(r"\b(invia|manda|spedisci)\b", normalized) and re.search(r"\b(email|mail|e-mail)\b", normalized):
        return "email_send"
    if "bozza" in normalized or (
        re.search(r"\b(scrivi|prepara|redigi)\b", normalized) and re.search(r"\b(email|mail)\b", normalized)
    ):
        return "email_draft"
    if re.search(r"\b(riprogramma|sposta|posticipa|anticipa|reschedule)\b", normalized) and re.search(
        r"\b(riunione|evento|impegno|calendario|call|appuntamento)\b", normalized
    ):
        return "calendar_reschedule"
    if re.search(r"\b(crea|aggiungi|inserisci|nuovo)\b", normalized) and re.search(
        r"\b(evento|impegno|riunione|appuntamento|calendario)\b", normalized
    ):
        return "calendar_create"
    if re.search(r"\b(impegni|calendario|agenda|appuntamenti|eventi)\b", normalized):
        return "calendar_check"
    if re.search(r"\b(email|mail|e-mail|posta)\b", normalized):
        return "email_triage"
    return "other"


def _infer_privacy(message: str, normalized: str) -> PrivacyLevel:
    if any(marker in normalized for marker in LOCAL_ONLY_MARKERS):
        return "local_only"
    if redact_pii(message) != message:
        return "redacted_ok"
    if _infer_intent(normalized) in {"email_triage", "email_draft", "email_send", "daily_briefing"}:
        return "redacted_ok"
    return "cloud_ok"


def _infer_complexity(normalized: str, intent: Intent) -> Complexity:
    if intent in {"email_triage", "calendar_check", "daily_briefing"}:
        return "low"
    if intent == "email_draft":
        if len(normalized) > 160 or any(marker in normalized for marker in HIGH_DRAFT_MARKERS):
            return "high"
        return "medium"
    if intent == "calendar_reschedule":
        if any(marker in normalized for marker in HIGH_RESCHEDULE_MARKERS) or len(normalized) > 160:
            return "high"
        return "medium"
    if intent in {"email_send", "calendar_create"}:
        return "medium" if len(normalized) < 160 else "high"
    if intent == "other":
        return "low" if len(normalized) < 80 else "medium"
    return "medium"


def _action_plan(intent: Intent) -> list[str]:
    plans = {
        "email_triage": ["gmail.search"],
        "email_draft": ["gmail.create_draft"],
        "email_send": ["gmail.create_draft", "gmail.send"],
        "calendar_check": ["calendar.list_events"],
        "calendar_create": ["calendar.create_event"],
        "calendar_reschedule": ["calendar.list_events", "calendar.update_event"],
        "daily_briefing": ["gmail.search", "calendar.list_events"],
        "other": [],
    }
    return list(plans[intent])


def _normalize(text: str) -> str:
    folded = unicodedata.normalize("NFD", (text or "").strip().lower())
    without = "".join(char for char in folded if unicodedata.category(char) != "Mn")
    return re.sub(r"\s+", " ", without)
