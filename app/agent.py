"""Orchestratore: parser locale gratuito e aggancio per un LLM cloud.

Il parser italiano copre l'MVP senza chiave API. Se nel .env c'è una chiave
valida, `decide` prova il function calling e, in caso di errore di rete o di
risposta, torna al parser.
"""

from __future__ import annotations

import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from datetime import date, timedelta
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from . import model_catalog, providers, settings_store, storage, tools
from .llm import get_adapter
from .llm.base import LLMRequest, ToolsUnsupportedError
from .paths import BASE_DIR

resolve_selected = model_catalog.resolve_selected

CLOUD_LLM_TIMEOUT = 60.0
LOCAL_LLM_TIMEOUT = 120.0

ROOT = BASE_DIR
load_dotenv(ROOT / ".env")

PLACEHOLDER_KEYS = {
    "",
    "your-api-key",
    "changeme",
    "inserisci-qui",
    "sk-...",
    "none",
    "null",
    "xxx",
}

FAST_PATH_TOOLS = {
    "list_calendar_events",
    "list_notes",
    "list_reminders",
}
MAX_TOOL_ROUNDS = 4
CHAT_HISTORY_LIMIT = 24
GEMINI_CALL_TIMEOUT = 8.0

FAST_PATH_TEXT_COMMANDS = {
    "aiuto",
    "help",
    "comandi",
    "ciao",
    "buongiorno",
    "salve",
}

_gemini_client_cache: tuple[str, Any] | None = None

DEFAULT_GEMINI_MODEL = "gemini-helium"

EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})(?:[ T](\d{2}:\d{2}))?\b")

HELP_TEXT = """Posso aiutarti da subito, anche senza una chiave API. Prova con una frase alla volta:

- Riassumi le email
- Che impegni ho
- Crea una nota titolo: Spesa contenuto: Comprare il latte
- Mostra le note
- Ricordami di chiamare Marco domani
- Mostra i promemoria
- Crea una bozza email a mario@example.com oggetto: Ciao corpo: Ti scrivo per confermare l'orario
- Invia una email a mario@example.com oggetto: Ciao corpo: Ci sentiamo domani
- Elimina il file report.pdf

Invio email e cancellazione file restano in attesa finché non premi Conferma. Con Google configurato l'invio email è reale; la cancellazione file resta simulata."""


def llm_status() -> dict[str, Any]:
    selected = resolve_selected()
    is_parser = selected["id"] == "parser"
    return {
        "mode": "local" if is_parser else "llm",
        "provider": None if is_parser else selected["provider"],
        "model": None if is_parser else selected["model"],
        "selected": selected["id"],
        "available": True if is_parser else bool(selected["available"]),
        "supports_tools": False if is_parser else selected["supports_tools"],
    }


def handle(message: str) -> dict[str, Any]:
    text = (message or "").strip()
    if not text:
        raise ValueError("Scrivi un messaggio")

    session_id = storage.active_chat_session_id()
    storage.append_chat_message("user", text, session_id=session_id)
    result = _handle_turn(text, session_id=session_id)
    storage.append_chat_message("assistant", result["reply"], session_id=session_id)
    return result


def _tool_event(name: str | None, *, status: str, result: str | None = None, arguments: dict[str, Any] | None = None, call_id: str | None = None) -> dict[str, Any]:
    return {
        "event": "tool",
        "data": {
            "id": call_id,
            "name": name,
            "arguments": arguments or {},
            "result": result,
            "status": status,
        },
    }


def handle_stream(message: str) -> Iterator[dict[str, Any]]:
    text = (message or "").strip()
    if not text:
        raise ValueError("Scrivi un messaggio")

    session_id = storage.active_chat_session_id()
    storage.append_chat_message("user", text, session_id=session_id)
    selected = resolve_selected()
    model_id = selected["id"]
    reply_parts: list[str] = []
    mode = "local"
    tool: str | None = None
    pending_action: dict[str, Any] | None = None
    llm_on = False

    try:
        local_decision = local_decide(text)
        status = llm_status()
        llm_on = status["mode"] == "llm"

        if _is_fast_path(text, local_decision, llm_on=llm_on):
            turn = _fast_path_turn(local_decision)
            mode = turn["mode"]
            tool = turn["tool"]
            pending_action = turn["pending_action"]
            reply_parts.append(turn["reply"])
            yield _stream_delta(turn["reply"])
            if tool:
                yield _tool_event(
                    tool,
                    status="pending" if pending_action is not None else "done",
                    result=turn["reply"],
                    arguments=local_decision.get("arguments") if local_decision.get("kind") == "tool" else {},
                )
            if pending_action is not None:
                yield {"event": "pending_action", "data": pending_action}
        elif llm_on and not selected["available"]:
            mode = "llm"
            reply = _unavailable_reply(selected)
            reply_parts.append(reply)
            yield {"event": "error", "data": {"message": reply}}
        elif llm_on:
            mode = "llm"
            for event in _run_llm_stream_loop(text, session_id=session_id):
                yield event
                if event["event"] == "delta":
                    reply_parts.append(event["text"])
                elif event["event"] == "pending_action":
                    pending_action = event["data"]
                elif event["event"] == "status" and event["data"].get("phase") == "tool":
                    tool = event["data"].get("tool")
        else:
            turn = _local_parser_turn(local_decision)
            mode = turn["mode"]
            tool = turn["tool"]
            pending_action = turn["pending_action"]
            reply_parts.append(turn["reply"])
            yield _stream_delta(turn["reply"])
            if tool:
                yield _tool_event(
                    tool,
                    status="pending" if pending_action is not None else "done",
                    result=turn["reply"],
                    arguments=local_decision.get("arguments") if local_decision.get("kind") == "tool" else {},
                )
            if pending_action is not None:
                yield {"event": "pending_action", "data": pending_action}
    except Exception as exc:
        if llm_on:
            mode = "llm"
            err = _llm_failure_reply(exc, selected)
            if reply_parts:
                reply_parts.append("\n")
            reply_parts.append(err)
            yield {"event": "error", "data": {"message": err}}
        else:
            raise

    reply = "".join(reply_parts)
    storage.append_chat_message("assistant", reply, session_id=session_id)
    yield {
        "event": "done",
        "data": {
            "mode": mode,
            "model": model_id,
            "tool": tool,
            "supports_tools": _done_supports_tools(selected, llm_on=llm_on),
            "pending_action": pending_action,
            "reply": reply,
        },
    }


def _stream_delta(text: str) -> dict[str, Any]:
    return {"event": "delta", "data": {"text": text}, "text": text}


def _handle_turn(message: str, session_id: int | None = None) -> dict[str, Any]:
    selected = resolve_selected()
    model_id = selected["id"]
    local_decision = local_decide(message)
    status = llm_status()
    llm_on = status["mode"] == "llm"

    if _is_fast_path(message, local_decision, llm_on=llm_on):
        return _with_model(_fast_path_turn(local_decision), model_id)

    if llm_on:
        if not selected["available"]:
            return _with_model(_llm_error_turn(_unavailable_reply(selected)), model_id)
        try:
            return _with_model(_run_llm_loop(message, session_id=session_id), model_id)
        except Exception as exc:
            return _with_model(_llm_error_turn(_llm_failure_reply(exc, selected)), model_id)

    return _with_model(_local_parser_turn(local_decision), model_id)


def _with_model(result: dict[str, Any], model_id: str) -> dict[str, Any]:
    merged = dict(result)
    merged["model"] = model_id
    return merged


def _llm_error_turn(reply: str) -> dict[str, Any]:
    return {"reply": reply, "mode": "llm", "tool": None, "pending_action": None}


def _unavailable_reply(selected: dict[str, Any]) -> str:
    return f"Modello non disponibile ({selected['provider']} · {selected['model']})."


def _unreachable_reply(selected: dict[str, Any]) -> str:
    return f"Modello non raggiungibile ({selected['provider']} · {selected['model']})."


def _llm_failure_reply(exc: Exception, selected: dict[str, Any]) -> str:
    detail = f"{type(exc).__name__} {exc}".lower()
    if "http 401" in detail or "http 403" in detail:
        try:
            label = providers.get_provider(selected["provider"]).label
        except KeyError:
            label = selected["provider"]
        return f"Chiave non valida per {label}."
    return _unreachable_reply(selected)


def _fast_path_turn(local_decision: dict[str, Any]) -> dict[str, Any]:
    if local_decision["kind"] == "text":
        return {"reply": local_decision["text"], "mode": "local", "tool": None, "pending_action": None}
    calls = [{"name": local_decision["name"], "arguments": local_decision["arguments"]}]
    return _execute(calls, "", "local", "")


def _local_parser_turn(local_decision: dict[str, Any]) -> dict[str, Any]:
    if local_decision["kind"] == "text":
        return {"reply": local_decision["text"], "mode": "local", "tool": None, "pending_action": None}
    calls = [{"name": local_decision["name"], "arguments": local_decision["arguments"]}]
    return _execute(calls, "", "local", "")


def _is_fast_path(message: str, decision: dict[str, Any], llm_on: bool = False) -> bool:
    if decision["kind"] == "tool":
        name = decision["name"]
        if name in FAST_PATH_TOOLS:
            return True
        return name == "summarize_unread_emails" and not llm_on
    if decision["kind"] == "text":
        normalized = _normalize(message)
        return (
            normalized in FAST_PATH_TEXT_COMMANDS
            or normalized.startswith("cosa sai fare")
            or normalized.startswith("che cosa sai fare")
        )
    return False


def _history_transcript(session_id: int | None = None) -> list[dict[str, Any]]:
    return [
        {"role": item["role"], "content": item["content"]}
        for item in storage.list_chat_messages(CHAT_HISTORY_LIMIT, session_id=session_id)
    ]


def _run_llm_loop(message: str, session_id: int | None = None) -> dict[str, Any]:
    transcript = _history_transcript(session_id)
    last_tool: str | None = None
    formatted_fallback = ""

    for _round in range(MAX_TOOL_ROUNDS):
        calls, prose = cloud_decide(message, transcript)
        if not calls:
            reply = prose.strip() or formatted_fallback or "Non ho azioni da eseguire."
            return {"reply": reply, "mode": "llm", "tool": last_tool, "pending_action": None}

        outcome = _run_tool_calls(calls)
        last_tool = outcome["tool"]
        formatted_fallback = outcome["formatted"]
        if outcome["pending_action"] is not None:
            return {
                "reply": outcome["formatted"],
                "mode": "llm",
                "tool": last_tool,
                "pending_action": outcome["pending_action"],
            }

        transcript.append(
            {
                "role": "assistant",
                "content": prose,
                "tool_calls": outcome["calls"],
            }
        )
        transcript.extend(outcome["tool_messages"])

    calls, prose = cloud_decide(message, transcript)
    if not calls and prose.strip():
        return {"reply": prose.strip(), "mode": "llm", "tool": last_tool, "pending_action": None}
    return {
        "reply": formatted_fallback or "Ho raggiunto il limite di passaggi sugli strumenti.",
        "mode": "llm",
        "tool": last_tool,
        "pending_action": None,
    }


def _stream_status(phase: str, tool: str | None = None) -> dict[str, Any]:
    return {"event": "status", "data": {"phase": phase, "tool": tool}}


def _emit_tool_events(outcome: dict[str, Any]) -> Iterator[dict[str, Any]]:
    pending = outcome.get("pending_action") is not None
    messages = list(outcome.get("tool_messages") or [])
    for index, call in enumerate(outcome.get("calls") or []):
        result = None
        if index < len(messages):
            result = messages[index].get("content")
        yield _tool_event(
            str(call.get("name") or ""),
            status="pending" if pending else "done",
            result=None if result is None else str(result),
            arguments=dict(call.get("arguments") or {}),
            call_id=str(call.get("id") or ""),
        )


def _run_llm_stream_loop(message: str, session_id: int | None = None) -> Iterator[dict[str, Any]]:
    transcript = _history_transcript(session_id)
    selected = resolve_selected()
    last_tool: str | None = None
    formatted_fallback = ""

    for _round in range(MAX_TOOL_ROUNDS):
        yield _stream_status("thinking")
        streaming_status = False
        prose_parts: list[str] = []
        calls: list[dict[str, Any]] = []
        for chunk in _adapter_stream(selected, transcript):
            if chunk.get("type") == "delta" and chunk.get("text"):
                if not streaming_status:
                    yield _stream_status("streaming")
                    streaming_status = True
                prose_parts.append(str(chunk["text"]))
                yield _stream_delta(str(chunk["text"]))
            elif chunk.get("type") == "tool_calls":
                calls = list(chunk.get("calls") or [])
        prose = "".join(prose_parts)
        if not calls:
            if not prose.strip() and formatted_fallback:
                yield _stream_delta(formatted_fallback)
            return

        outcome = _run_tool_calls(calls)
        last_tool = outcome["tool"]
        formatted_fallback = outcome["formatted"]
        yield _stream_status("tool", last_tool)
        yield from _emit_tool_events(outcome)
        if outcome["pending_action"] is not None:
            if outcome["formatted"]:
                yield _stream_delta(outcome["formatted"])
            yield {"event": "pending_action", "data": outcome["pending_action"]}
            return

        transcript.append(
            {
                "role": "assistant",
                "content": prose,
                "tool_calls": outcome["calls"],
            }
        )
        transcript.extend(outcome["tool_messages"])

    yield _stream_status("thinking")
    streaming_status = False
    prose_parts = []
    calls = []
    for chunk in _adapter_stream(selected, transcript):
        if chunk.get("type") == "delta" and chunk.get("text"):
            if not streaming_status:
                yield _stream_status("streaming")
                streaming_status = True
            prose_parts.append(str(chunk["text"]))
            yield _stream_delta(str(chunk["text"]))
        elif chunk.get("type") == "tool_calls":
            calls = list(chunk.get("calls") or [])
    prose = "".join(prose_parts)
    if not calls and prose.strip():
        return
    if formatted_fallback:
        yield _stream_delta(formatted_fallback or "Ho raggiunto il limite di passaggi sugli strumenti.")


def _tools_enabled(selected: dict[str, Any]) -> bool:
    model_id = selected["id"]
    stored = settings_store.get_setting(f"tools:{model_id}")
    if stored == "false":
        return False
    if stored == "true":
        return True
    catalog = selected.get("supports_tools")
    if catalog is False:
        return False
    if catalog is True:
        return True
    return True


def _done_supports_tools(selected: dict[str, Any], *, llm_on: bool) -> bool | str:
    if not llm_on or selected["id"] == "parser":
        return False
    stored = settings_store.get_setting(f"tools:{selected['id']}")
    if stored == "true":
        return True
    if stored == "false":
        return False
    catalog = selected.get("supports_tools")
    if catalog is False:
        return False
    if catalog is True:
        return True
    return catalog if catalog is not None else True


def _mark_tools_observed(selected: dict[str, Any], *, supported: bool) -> None:
    settings_store.set_setting(f"tools:{selected['id']}", "true" if supported else "false")


def _llm_timeout(selected: dict[str, Any]) -> float:
    return LOCAL_LLM_TIMEOUT if selected.get("kind") == "local" else CLOUD_LLM_TIMEOUT


def _llm_request(
    selected: dict[str, Any],
    transcript: list[dict[str, Any]],
    *,
    include_tools: bool,
) -> LLMRequest:
    tool_list = tools.tool_specs() if include_tools and _tools_enabled(selected) else None
    return LLMRequest(
        model=selected["model"],
        messages=transcript,
        tools=tool_list,
        timeout=_llm_timeout(selected),
        api_key=settings_store.get_secret(selected["provider"]) or "",
        base_url=selected["base_url"],
    )


def _adapter_complete(selected: dict[str, Any], transcript: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str]:
    adapter = get_adapter(selected["provider"])
    request = _llm_request(selected, transcript, include_tools=True)
    used_tools = request.tools is not None
    try:
        result = adapter.complete(request)
    except ToolsUnsupportedError:
        if used_tools:
            _mark_tools_observed(selected, supported=False)
        request = _llm_request(selected, transcript, include_tools=False)
        result = adapter.complete(request)
    else:
        if used_tools:
            _mark_tools_observed(selected, supported=True)
    return result.tool_calls, result.text


def _adapter_stream(selected: dict[str, Any], transcript: list[dict[str, Any]]) -> Iterator[dict[str, Any]]:
    adapter = get_adapter(selected["provider"])
    request = _llm_request(selected, transcript, include_tools=True)
    used_tools = request.tools is not None
    try:
        yield from adapter.stream(request)
    except ToolsUnsupportedError:
        if used_tools:
            _mark_tools_observed(selected, supported=False)
        request = _llm_request(selected, transcript, include_tools=False)
        yield from adapter.stream(request)
    else:
        if used_tools:
            _mark_tools_observed(selected, supported=True)


def local_decide(message: str) -> dict[str, Any]:
    """Interpreta un comando italiano di test. Nessuna rete."""
    normalized = _normalize(message)

    if normalized in {"aiuto", "help", "comandi", "ciao", "buongiorno", "salve"} or normalized.startswith(
        "cosa sai fare"
    ) or normalized.startswith("che cosa sai fare"):
        if normalized in {"ciao", "buongiorno", "salve"}:
            return {"kind": "text", "text": "Ciao. Sono J.A.R.V.I.S., in locale.\n\n" + HELP_TEXT}
        return {"kind": "text", "text": HELP_TEXT}

    if re.search(r"\b(elimina|cancella|rimuovi|delete)\b", normalized) and "file" in normalized:
        filename = _parse_filename(message)
        if not filename:
            return {
                "kind": "text",
                "text": "Dimmi il nome del file, ad esempio: Elimina il file report.pdf",
            }
        return {"kind": "tool", "name": "delete_file", "arguments": {"filename": filename}}

    if re.search(r"\b(invia|manda|spedisci)\b", normalized) and re.search(
        r"\b(email|mail|e-mail)\b", normalized
    ):
        fields = _parse_email_fields(message)
        missing = _missing_email_fields(fields)
        if missing:
            return {"kind": "text", "text": _ask_email_fields("inviare l'email", missing)}
        return {"kind": "tool", "name": "send_email", "arguments": fields}

    if "bozza" in normalized:
        fields = _parse_email_fields(message)
        missing = _missing_email_fields(fields)
        if missing:
            return {"kind": "text", "text": _ask_email_fields("salvare la bozza", missing)}
        return {"kind": "tool", "name": "create_email_draft", "arguments": fields}

    if re.search(r"\b(email|mail|e-mail|posta)\b", normalized) and re.search(
        r"\b(riassun\w*|non lette|non letti|unread|in arrivo)\b", normalized
    ):
        return {"kind": "tool", "name": "summarize_unread_emails", "arguments": {}}

    if re.search(r"\b(promemoria|reminder)\b", normalized) and re.search(
        r"\b(mostra|elenca|lista|vedi|quali|elenco)\b", normalized
    ):
        return {"kind": "tool", "name": "list_reminders", "arguments": {}}

    if normalized.startswith("ricordami") or (
        "promemoria" in normalized and re.search(r"\b(crea|aggiungi|nuovo|imposta|metti)\b", normalized)
    ):
        reminder_text, due_date, assumed = _parse_reminder(message)
        if not reminder_text:
            return {
                "kind": "text",
                "text": "Dimmi cosa ricordarti. Esempio: Ricordami di chiamare Marco domani",
            }
        return {
            "kind": "tool",
            "name": "add_reminder",
            "arguments": {"text": reminder_text, "due_date": due_date, "_assumed_due": assumed},
        }

    if re.search(r"\b(note|nota|appunti|appunto)\b", normalized) and re.search(
        r"\b(mostra|elenca|lista|vedi|leggi|elenco)\b", normalized
    ):
        return {"kind": "tool", "name": "list_notes", "arguments": {}}

    if re.search(r"\b(note|nota|appunti|appunto)\b", normalized) and re.search(
        r"\b(crea|salva|aggiungi|nuova|nuovo|scrivi|annota)\b", normalized
    ):
        title, content = _parse_note(message)
        if not title or not content:
            return {
                "kind": "text",
                "text": (
                    "Per salvare una nota usa, ad esempio: "
                    "Crea una nota titolo: Spesa contenuto: Comprare il latte"
                ),
            }
        return {"kind": "tool", "name": "save_note", "arguments": {"title": title, "content": content}}

    if re.search(r"\b(impegni|impegno|calendario|agenda|appuntamenti|appuntamento)\b", normalized):
        return {"kind": "tool", "name": "list_calendar_events", "arguments": {}}

    if re.search(r"\b(email|mail|posta)\b", normalized):
        return {"kind": "tool", "name": "summarize_unread_emails", "arguments": {}}

    return {
        "kind": "text",
        "text": "Non ho riconosciuto il comando.\n\n" + HELP_TEXT,
    }


def cloud_decide(
    message: str,
    transcript: list[dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], str]:
    """Chiama il modello selezionato e restituisce (tool_calls, testo)."""
    selected = resolve_selected()
    turns = list(transcript) if transcript is not None else [{"role": "user", "content": message}]
    return _adapter_complete(selected, turns)


def _execute(
    calls: list[dict[str, Any]],
    prose: str,
    mode: str,
    notice: str,
) -> dict[str, Any]:
    if not calls:
        reply = prose.strip() or "Non ho azioni da eseguire."
        if notice:
            reply = notice + "\n\n" + reply
        return {"reply": reply, "mode": mode, "tool": None, "pending_action": None}

    outcome = _run_tool_calls(calls)
    reply = outcome["formatted"]
    if outcome["pending_action"] is None and prose.strip() and not reply:
        reply = prose.strip()
    if notice:
        reply = notice + "\n\n" + reply
    return {
        "reply": reply,
        "mode": mode,
        "tool": outcome["tool"],
        "pending_action": outcome["pending_action"],
    }


def _run_tool_calls(calls: list[dict[str, Any]]) -> dict[str, Any]:
    parts: list[str] = []
    pending: dict[str, Any] | None = None
    last_tool: str | None = None
    executed_calls: list[dict[str, Any]] = []
    tool_messages: list[dict[str, Any]] = []

    for index, call in enumerate(calls, start=1):
        name = str(call.get("name") or "")
        args = dict(call.get("arguments") or {})
        if not isinstance(args, dict):
            args = {}
        call_id = str(call.get("id") or f"call_{index}")
        last_tool = name
        executed_calls.append({"id": call_id, "name": name, "arguments": args})
        if not tools.is_known(name):
            error = f"Strumento sconosciuto: {name}"
            parts.append(error)
            tool_messages.append({"role": "tool", "name": name, "call_id": call_id, "content": error})
            continue
        assumed = bool(args.pop("_assumed_due", False))
        try:
            if tools.is_sensitive(name):
                pending = tools.queue_sensitive(name, args)
                parts.append(_format_pending(pending))
                tool_messages.append(
                    {
                        "role": "tool",
                        "name": name,
                        "call_id": call_id,
                        "content": json.dumps(
                            {"status": "pending_confirmation", "summary": pending["summary"]},
                            ensure_ascii=False,
                        ),
                    }
                )
            else:
                result = tools.run_safe(name, args)
                formatted = _format_result(name, result, assumed_due=assumed)
                parts.append(formatted)
                tool_messages.append(
                    {
                        "role": "tool",
                        "name": name,
                        "call_id": call_id,
                        "content": json.dumps(result, ensure_ascii=False),
                    }
                )
        except ValueError as exc:
            parts.append(str(exc))
            tool_messages.append(
                {"role": "tool", "name": name, "call_id": call_id, "content": str(exc)}
            )

    return {
        "formatted": "\n\n".join(part for part in parts if part),
        "tool": last_tool,
        "pending_action": _public_pending(pending),
        "calls": executed_calls,
        "tool_messages": tool_messages,
    }


def _public_pending(action: dict[str, Any] | None) -> dict[str, Any] | None:
    if action is None:
        return None
    simulated = tools.action_is_simulated(action["action_type"])
    return {
        "id": action["id"],
        "action_type": action["action_type"],
        "summary": action["summary"],
        "status": action["status"],
        "payload": action["payload"],
        "is_simulated": simulated,
        "mode": "simulated" if simulated else "real",
    }


def _format_pending(action: dict[str, Any]) -> str:
    return (
        f"Ho preparato un'azione che richiede la tua conferma.\n"
        f"{action['summary']}\n"
        "Non è stata eseguita. Usa Conferma o Annulla."
    )


def _format_result(name: str, result: dict[str, Any], assumed_due: bool = False) -> str:
    if name == "list_calendar_events":
        return _format_calendar(result)
    if name == "summarize_unread_emails":
        return _format_emails(result)
    if name == "create_email_draft":
        draft = result["draft"]
        source = draft.get("source")
        if source == "gmail":
            header = f"Bozza #{draft['id']} salvata in Gmail e in locale, non inviata."
        elif source == "local_fallback":
            header = f"Bozza #{draft['id']} salvata solo in locale (errore Gmail), non inviata."
        else:
            header = f"Bozza #{draft['id']} salvata in locale (modalità mock), non inviata."
        return (
            f"{header}\n"
            f"A: {draft['to']}\n"
            f"Oggetto: {draft['subject']}\n"
            f"{draft['body']}"
        )
    if name == "save_note":
        note = result["note"]
        return f"Nota #{note['id']} salvata: {note['title']}"
    if name == "list_notes":
        return _format_notes(result)
    if name == "add_reminder":
        item = result["reminder"]
        extra = " Ho usato domani come scadenza perché non ne hai indicata una." if assumed_due else ""
        return f"Promemoria #{item['id']} salvato per il {item['due_date']}: {item['text']}.{extra}"
    if name == "list_reminders":
        return _format_reminders(result)
    return json.dumps(result, ensure_ascii=False)


def _format_calendar(result: dict[str, Any]) -> str:
    header = "Impegni mock di oggi e domani:" if result.get("is_mock") else "Impegni di oggi e domani:"
    lines = [header]
    for key in ("today", "tomorrow"):
        day = result[key]
        prefix = "Oggi" if key == "today" else "Domani"
        lines.append(f"\n{prefix}, {day['label']}")
        if not day["events"]:
            lines.append("- Nessun impegno")
        else:
            for event in day["events"]:
                place = f" — {event['place']}" if event.get("place") else ""
                lines.append(f"- {event['time']} {event['title']} ({event['duration']}){place}")
    return "\n".join(lines)


def _format_emails(result: dict[str, Any]) -> str:
    suffix = " (dati mock)" if result.get("is_mock") else ""
    lines = [f"{result['count']} email non lette{suffix}.", result["summary"], ""]
    for index, email in enumerate(result["emails"], start=1):
        lines.append(f"{index}. {email['subject']} — {email['from']} ({email['received']})")
        lines.append(f"   {email['preview']}")
    return "\n".join(lines).strip()


def _format_notes(result: dict[str, Any]) -> str:
    notes = result["notes"]
    if not notes:
        return "Non ci sono note salvate."
    lines = [f"Note salvate ({result['count']}):"]
    for note in notes:
        lines.append(f"- #{note['id']} {note['title']} — {note['content']}")
    return "\n".join(lines)


def _format_reminders(result: dict[str, Any]) -> str:
    items = result["reminders"]
    if not items:
        return "Non ci sono promemoria."
    lines = [f"Promemoria ({result['count']}):"]
    for item in items:
        lines.append(f"- #{item['id']} {item['due_date']} — {item['text']}")
    return "\n".join(lines)


def _provider_config() -> tuple[str, str, str]:
    forced = os.getenv("LLM_PROVIDER", "").strip().lower()
    openai_key = _clean_key(os.getenv("OPENAI_API_KEY", ""))
    gemini_key = _clean_key(os.getenv("GEMINI_API_KEY", ""))
    anthropic_key = _clean_key(os.getenv("ANTHROPIC_API_KEY", ""))
    keys = {"openai": openai_key, "gemini": gemini_key, "anthropic": anthropic_key}
    models = {
        "openai": os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini",
        "gemini": os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL,
        "anthropic": os.getenv("ANTHROPIC_MODEL", "claude-3-5-haiku-latest").strip()
        or "claude-3-5-haiku-latest",
    }
    if forced in keys:
        return forced, keys[forced], models[forced]
    for name in ("gemini", "openai", "anthropic"):
        if keys[name]:
            return name, keys[name], models[name]
    return "", "", ""


def _clean_key(value: str) -> str:
    key = value.strip().strip('"').strip("'")
    if key.lower() in PLACEHOLDER_KEYS:
        return ""
    return key


def _system_prompt() -> str:
    return (
        "Sei J.A.R.V.I.S., assistente personale di produttività. "
        "Rispondi in italiano, in modo breve. "
        "Usa gli strumenti per calendario, email, note e promemoria: non inventare dati. "
        "Dopo i risultati degli strumenti, rispondi usando quei dati: riassumi, collega e "
        "fai riferimento ai turni precedenti della conversazione. "
        "Per send_email e delete_file chiama lo strumento, ma non dire mai che l'azione "
        "è già stata eseguita: un umano deve confermarla."
    )


def _openai_messages(transcript: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": _system_prompt()}]
    for item in transcript:
        role = item.get("role")
        if role in {"user", "assistant"} and not item.get("tool_calls"):
            messages.append({"role": role, "content": item.get("content") or ""})
        elif role == "assistant" and item.get("tool_calls"):
            messages.append(
                {
                    "role": "assistant",
                    "content": item.get("content") or "",
                    "tool_calls": [
                        {
                            "id": call.get("id") or f"call_{index}",
                            "type": "function",
                            "function": {
                                "name": call.get("name") or "",
                                "arguments": json.dumps(call.get("arguments") or {}, ensure_ascii=False),
                            },
                        }
                        for index, call in enumerate(item.get("tool_calls") or [], start=1)
                    ],
                }
            )
        elif role == "tool":
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": item.get("call_id") or item.get("name") or "call",
                    "content": item.get("content") or "",
                }
            )
    return messages


def _decide_openai(
    transcript: list[dict[str, Any]],
    api_key: str,
    model: str,
) -> tuple[list[dict[str, Any]], str]:
    base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")
    body = {
        "model": model,
        "temperature": 0.2,
        "messages": _openai_messages(transcript),
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": spec["name"],
                    "description": spec["description"],
                    "parameters": spec["parameters"],
                },
            }
            for spec in tools.tool_specs()
        ],
        "tool_choice": "auto",
    }
    payload = _post_json(
        f"{base}/chat/completions",
        body,
        {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
    )
    message_out = payload["choices"][0]["message"]
    calls = []
    for tool_call in message_out.get("tool_calls") or []:
        function = tool_call.get("function") or {}
        calls.append(
            {
                "id": tool_call.get("id") or "",
                "name": function.get("name", ""),
                "arguments": _load_args(function.get("arguments")),
            }
        )
    return calls, message_out.get("content") or ""


_TRANSIENT_GEMINI_MARKERS = (
    "503",
    "service unavailable",
)


def _is_transient_gemini_error(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    detail = f"{type(exc).__name__} {exc}".lower()
    return any(marker in detail for marker in _TRANSIENT_GEMINI_MARKERS)


def _get_gemini_client(api_key: str) -> Any:
    global _gemini_client_cache
    if _gemini_client_cache is not None and _gemini_client_cache[0] == api_key:
        return _gemini_client_cache[1]
    from google import genai
    from google.genai import types

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=30000,
            retry_options=types.HttpRetryOptions(
                attempts=2,
                initial_delay=1.0,
                max_delay=3.0,
                http_status_codes=[408, 429, 500, 502, 503, 504],
            ),
        ),
    )
    _gemini_client_cache = (api_key, client)
    return client


def _gemini_input(transcript: list[dict[str, Any]]) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for item in transcript:
        role = item.get("role")
        if role == "user":
            steps.append(
                {
                    "type": "user_input",
                    "content": [{"type": "text", "text": item.get("content") or ""}],
                }
            )
        elif role == "assistant" and item.get("tool_calls"):
            for call in item.get("tool_calls") or []:
                steps.append(
                    {
                        "type": "function_call",
                        "id": call.get("id") or call.get("name") or "call",
                        "name": call.get("name") or "",
                        "arguments": call.get("arguments") or {},
                    }
                )
        elif role == "assistant":
            steps.append(
                {
                    "type": "model_output",
                    "content": [{"type": "text", "text": item.get("content") or ""}],
                }
            )
        elif role == "tool":
            steps.append(
                {
                    "type": "function_result",
                    "name": item.get("name") or "",
                    "call_id": item.get("call_id") or item.get("name") or "call",
                    "result": [{"type": "text", "text": item.get("content") or ""}],
                }
            )
    return steps


def _create_gemini_interaction(
    client: Any,
    *,
    model: str,
    gemini_input: list[dict[str, Any]],
    gemini_tools: list[dict[str, Any]],
) -> Any:
    pool = ThreadPoolExecutor(max_workers=1)
    future = pool.submit(
        client.interactions.create,
        model=model,
        input=gemini_input,
        system_instruction=_system_prompt(),
        tools=gemini_tools,
        store=False,
        timeout=30.0,
    )
    try:
        return future.result(timeout=GEMINI_CALL_TIMEOUT)
    except FuturesTimeout as exc:
        raise RuntimeError("timeout Gemini") from exc
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _decide_gemini(
    transcript: list[dict[str, Any]],
    api_key: str,
    model: str,
) -> tuple[list[dict[str, Any]], str]:
    client = _get_gemini_client(api_key)
    gemini_tools = [
        {
            "type": "function",
            "name": spec["name"],
            "description": spec["description"],
            "parameters": spec["parameters"],
        }
        for spec in tools.tool_specs()
    ]
    delays = (1.5, 3.0)
    interaction = None
    gemini_input = _gemini_input(transcript)
    for attempt in range(len(delays) + 1):
        try:
            interaction = _create_gemini_interaction(
                client,
                model=model,
                gemini_input=gemini_input,
                gemini_tools=gemini_tools,
            )
            break
        except Exception as exc:
            detail = f"{type(exc).__name__} {exc}".lower()
            if "timeout gemini" in detail or "429" in detail or "too_many_requests" in detail:
                raise
            if attempt >= len(delays) or not _is_transient_gemini_error(exc):
                raise
            time.sleep(delays[attempt])
    calls: list[dict[str, Any]] = []
    for step in getattr(interaction, "steps", None) or []:
        if getattr(step, "type", None) == "function_call":
            raw_args = getattr(step, "arguments", None)
            calls.append(
                {
                    "id": getattr(step, "id", "") or "",
                    "name": getattr(step, "name", "") or "",
                    "arguments": dict(raw_args) if isinstance(raw_args, dict) else _load_args(raw_args),
                }
            )
    prose = (getattr(interaction, "output_text", None) or "").strip()
    return calls, prose


def _anthropic_messages(transcript: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    pending_tool_results: list[dict[str, Any]] = []

    def flush_tools() -> None:
        nonlocal pending_tool_results
        if pending_tool_results:
            messages.append({"role": "user", "content": pending_tool_results})
            pending_tool_results = []

    for item in transcript:
        role = item.get("role")
        if role == "tool":
            pending_tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": item.get("call_id") or item.get("name") or "call",
                    "content": item.get("content") or "",
                }
            )
            continue
        flush_tools()
        if role == "user":
            messages.append({"role": "user", "content": item.get("content") or ""})
        elif role == "assistant" and item.get("tool_calls"):
            content: list[dict[str, Any]] = []
            if item.get("content"):
                content.append({"type": "text", "text": item["content"]})
            for call in item.get("tool_calls") or []:
                content.append(
                    {
                        "type": "tool_use",
                        "id": call.get("id") or call.get("name") or "call",
                        "name": call.get("name") or "",
                        "input": call.get("arguments") or {},
                    }
                )
            messages.append({"role": "assistant", "content": content})
        elif role == "assistant":
            messages.append({"role": "assistant", "content": item.get("content") or ""})
    flush_tools()
    return messages


def _decide_anthropic(
    transcript: list[dict[str, Any]],
    api_key: str,
    model: str,
) -> tuple[list[dict[str, Any]], str]:
    body = {
        "model": model,
        "max_tokens": 800,
        "temperature": 0.2,
        "system": _system_prompt(),
        "messages": _anthropic_messages(transcript),
        "tools": [
            {
                "name": spec["name"],
                "description": spec["description"],
                "input_schema": spec["parameters"],
            }
            for spec in tools.tool_specs()
        ],
    }
    payload = _post_json(
        "https://api.anthropic.com/v1/messages",
        body,
        {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        },
    )
    calls = []
    texts = []
    for block in payload.get("content") or []:
        if block.get("type") == "tool_use":
            calls.append(
                {
                    "id": block.get("id") or "",
                    "name": block.get("name", ""),
                    "arguments": block.get("input") or {},
                }
            )
        elif block.get("type") == "text" and block.get("text"):
            texts.append(block["text"])
    return calls, "\n".join(texts).strip()


def _post_json(url: str, body: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
    if not url.startswith(("https://", "http://")):
        raise RuntimeError("URL del provider LLM non valido")
    data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"HTTP {exc.code} {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError("rete non disponibile") from exc
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise RuntimeError("risposta LLM non valida")
    return parsed


def _load_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    if isinstance(raw, str):
        try:
            loaded = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return loaded if isinstance(loaded, dict) else {}
    return {}


def _normalize(text: str) -> str:
    folded = unicodedata.normalize("NFD", text.strip().lower())
    without = "".join(char for char in folded if unicodedata.category(char) != "Mn")
    return re.sub(r"\s+", " ", without)


def _parse_filename(message: str) -> str:
    match = re.search(r"(?i)\bfile\s+[\"']?(.+?)[\"']?\s*$", message.strip())
    if not match:
        return ""
    return match.group(1).strip().strip("\"'").rstrip(".")


def _parse_email_fields(message: str) -> dict[str, str]:
    match = EMAIL_RE.search(message)
    to_addr = match.group(0) if match else ""
    subject_match = re.search(
        r"(?is)\boggetto\s*[:\-]\s*(.+?)(?=\s+(?:corpo|testo|messaggio)\s*[:\-]|$)",
        message,
    )
    body_match = re.search(r"(?is)\b(?:corpo|testo|messaggio)\s*[:\-]\s*(.+)\s*$", message)
    subject = subject_match.group(1).strip(" .") if subject_match else ""
    body = body_match.group(1).strip() if body_match else ""
    return {"to": to_addr, "subject": subject, "body": body}


def _missing_email_fields(fields: dict[str, str]) -> list[str]:
    labels = {"to": "destinatario", "subject": "oggetto", "body": "corpo"}
    return [labels[key] for key in ("to", "subject", "body") if not fields.get(key)]


def _ask_email_fields(action: str, missing: list[str]) -> str:
    joined = ", ".join(missing)
    return (
        f"Per {action} mi servono ancora: {joined}.\n"
        "Esempio: a mario@example.com oggetto: Ciao corpo: Ci sentiamo domani"
    )


def _parse_note(message: str) -> tuple[str, str]:
    patterns = [
        r"(?is)\btitolo\s*[:\-]\s*(.+?)\s+\bcontenuto\s*[:\-]\s*(.+)\s*$",
        r"(?is)\b(?:chiamata|intitolata|dal titolo)\s+(.+?)\s+(?:con\s+)?(?:contenuto|testo)\s*[:\-]?\s+(.+)\s*$",
        r"(?is)\b(?:nota|appunto)\b\s*[:\-]\s*(.+?)\s+[:\-–—]\s+(.+)\s*$",
    ]
    for pattern in patterns:
        match = re.search(pattern, message)
        if match:
            return match.group(1).strip(" ."), match.group(2).strip()
    match = re.search(
        r"(?is)\b(?:crea|salva|aggiungi|scrivi|annota)\b.*?\b(?:nota|appunto)\b\s*[:\-]?\s*(.+)\s*$",
        message,
    )
    if not match:
        return "", ""
    blob = match.group(1).strip()
    if not blob:
        return "", ""
    title = blob if len(blob) <= 60 else blob[:60].rstrip() + "…"
    return title, blob


def _parse_reminder(message: str) -> tuple[str, str, bool]:
    due_date, assumed, removable = _extract_due(message)
    cleaned = message.strip()
    cleaned = re.sub(
        r"(?is)^.*?\bricordami(?:\s+di)?\s*",
        "",
        cleaned,
        count=1,
    )
    if cleaned == message.strip():
        cleaned = re.sub(
            r"(?is)^.*?\b(?:crea|aggiungi|imposta|metti)\b.*?\bpromemoria\b\s*[:\-]?\s*",
            "",
            cleaned,
            count=1,
        )
    for token in removable:
        cleaned = re.sub(
            rf"(?i)\b(?:per|entro|il|alle)?\s*{token}",
            " ",
            cleaned,
        )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .,-:;")
    return cleaned, due_date, assumed


def _extract_due(message: str) -> tuple[str, bool, list[str]]:
    normalized = _normalize(message)
    match = DATE_RE.search(message)
    if match:
        due = match.group(1)
        token = re.escape(match.group(0))
        if match.group(2):
            due = f"{due} {match.group(2)}"
        return due, False, [token]
    today = date.today()
    if "dopodomani" in normalized:
        return (today + timedelta(days=2)).isoformat(), False, [r"\bdopodomani\b"]
    if re.search(r"\bdomani\b", normalized):
        return (today + timedelta(days=1)).isoformat(), False, [r"\bdomani\b"]
    if re.search(r"\boggi\b", normalized):
        return today.isoformat(), False, [r"\boggi\b"]
    return (today + timedelta(days=1)).isoformat(), True, []
