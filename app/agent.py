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
from datetime import date, timedelta
from typing import Any
from urllib.parse import urlparse

from dotenv import load_dotenv

from . import storage, tools
from .paths import BASE_DIR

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
    "summarize_unread_emails",
    "list_notes",
    "list_reminders",
}

FAST_PATH_TEXT_COMMANDS = {
    "aiuto",
    "help",
    "comandi",
    "ciao",
    "buongiorno",
    "salve",
}

_gemini_client_cache: tuple[str, Any] | None = None
_model_catalog_cache: tuple[float, list[dict[str, Any]]] | None = None

DEFAULT_GEMINI_MODEL = "gemini-helium"
PARSER_MODEL_ID = "local:parser"
SELECTED_MODEL_KEY = "selected_model"
MODEL_CATALOG_TTL = 20.0
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
CLOUD_FALLBACK_MODELS = {
    "gemini": ["gemini-helium", "gemini-4-neon", "gemini-4-carbon", "gemini-4-hydrogen"],
    "openai": ["gpt-4o-mini", "gpt-4o"],
    "anthropic": ["claude-3-5-haiku-latest", "claude-sonnet-4-0"],
}
GEMINI_SKIP_MARKERS = (
    "live",
    "image",
    "tts",
    "embed",
    "imagen",
    "nano-banana",
    "transcribe",
    "robotics",
    "decision",
    "computer-use",
    "omni",
)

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
    choice = resolve_selection()
    if choice["id"] == PARSER_MODEL_ID:
        return {
            "mode": "local",
            "provider": None,
            "model": None,
            "selected": choice["id"],
            "label": choice["label"],
            "group": "local",
        }
    return {
        "mode": "llm",
        "provider": choice["provider"],
        "model": choice["model"],
        "selected": choice["id"],
        "label": choice["label"],
        "group": choice["group"],
    }


def handle(message: str) -> dict[str, Any]:
    text = (message or "").strip()
    if not text:
        raise ValueError("Scrivi un messaggio")

    mode = "local"
    notice = ""
    calls: list[dict[str, Any]] = []
    prose = ""

    local_decision = local_decide(text)
    if _is_fast_path(text, local_decision):
        if local_decision["kind"] == "text":
            return {"reply": local_decision["text"], "mode": "local", "tool": None, "pending_action": None}
        calls = [{"name": local_decision["name"], "arguments": local_decision["arguments"]}]
        return _execute(calls, "", "local", "")

    status = llm_status()
    if status["mode"] == "llm":
        try:
            calls, prose = cloud_decide(text)
            mode = "llm"
        except Exception as exc:
            notice = f"LLM non raggiungibile ({type(exc).__name__}). Uso il parser locale."
            calls, prose = [], ""

    if mode == "local":
        if local_decision["kind"] == "text":
            reply = local_decision["text"]
            if notice:
                reply = notice + "\n\n" + reply
            return {"reply": reply, "mode": "local", "tool": None, "pending_action": None}
        calls = [{"name": local_decision["name"], "arguments": local_decision["arguments"]}]

    return _execute(calls, prose, mode, notice)


def _is_fast_path(message: str, decision: dict[str, Any]) -> bool:
    if decision["kind"] == "tool":
        return decision["name"] in FAST_PATH_TOOLS
    if decision["kind"] == "text":
        normalized = _normalize(message)
        return (
            normalized in FAST_PATH_TEXT_COMMANDS
            or normalized.startswith("cosa sai fare")
            or normalized.startswith("che cosa sai fare")
        )
    return False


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


def cloud_decide(message: str) -> tuple[list[dict[str, Any]], str]:
    """Chiama il provider configurato e restituisce (tool_calls, testo).

    Punto di innesto del function calling: il resto dell'app non dipende
    dal provider. Un tool call sensibile viene intercettato da `_execute`.
    """
    choice = resolve_selection()
    if choice["id"] == PARSER_MODEL_ID:
        raise RuntimeError("LLM non configurato")
    if choice["provider"] == "ollama":
        return _decide_openai(message, "ollama", choice["model"], base=_ollama_openai_base())
    if choice["provider"] == "compat":
        return _decide_openai(message, "local", choice["model"], base=_compat_openai_base())
    api_key = _provider_key(choice["provider"])
    if not api_key:
        raise RuntimeError("LLM non configurato")
    if choice["provider"] == "openai":
        return _decide_openai(message, api_key, choice["model"])
    if choice["provider"] == "gemini":
        return _decide_gemini(message, api_key, choice["model"])
    if choice["provider"] == "anthropic":
        return _decide_anthropic(message, api_key, choice["model"])
    raise RuntimeError(f"Provider sconosciuto: {choice['provider']}")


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

    parts: list[str] = []
    pending: dict[str, Any] | None = None
    last_tool: str | None = None
    sensitive_called = False

    for call in calls:
        name = str(call.get("name") or "")
        raw_args = call.get("arguments") or {}
        args = dict(raw_args) if isinstance(raw_args, dict) else {}
        last_tool = name
        if not tools.is_known(name):
            parts.append(f"Strumento sconosciuto: {name}")
            continue
        assumed = bool(args.pop("_assumed_due", False))
        try:
            if tools.is_sensitive(name):
                pending = tools.queue_sensitive(name, args)
                sensitive_called = True
                parts.append(_format_pending(pending))
            else:
                result = tools.run_safe(name, args)
                parts.append(_format_result(name, result, assumed_due=assumed))
        except ValueError as exc:
            parts.append(str(exc))
        except Exception:
            parts.append(f"Errore durante l'esecuzione di {name}.")

    if sensitive_called:
        # Il testo del modello non deve affermare che l'azione sia già avvenuta.
        reply = "\n\n".join(parts)
    else:
        reply = "\n\n".join(part for part in parts if part)
        if prose.strip() and not reply:
            reply = prose.strip()
    if notice:
        reply = notice + "\n\n" + reply
    return {
        "reply": reply,
        "mode": mode,
        "tool": last_tool,
        "pending_action": _public_pending(pending),
    }


def _public_pending(action: dict[str, Any] | None) -> dict[str, Any] | None:
    if action is None:
        return None
    return {
        "id": action["id"],
        "action_type": action["action_type"],
        "summary": action["summary"],
        "status": action["status"],
        "payload": action["payload"],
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


def list_models(*, refresh: bool = False) -> dict[str, Any]:
    models = _catalog(refresh=refresh)
    selected = resolve_selection(models)
    return {"selected": selected["id"], "models": models}


def select_model(model_id: str) -> dict[str, Any]:
    wanted = (model_id or "").strip()
    models = _catalog(refresh=True)
    match = next((item for item in models if item["id"] == wanted), None)
    if match is None or not match.get("available", True):
        raise ValueError("Modello non disponibile")
    storage.set_setting(SELECTED_MODEL_KEY, match["id"])
    _invalidate_catalog()
    return list_models()


def resolve_selection(models: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    catalog = models if models is not None else _catalog()
    saved = storage.get_setting(SELECTED_MODEL_KEY)
    if saved:
        match = next(
            (item for item in catalog if item["id"] == saved and item.get("available", True)),
            None,
        )
        if match is not None:
            return match
    default_id = _default_model_id(catalog)
    return next(item for item in catalog if item["id"] == default_id)


def _default_model_id(catalog: list[dict[str, Any]]) -> str:
    provider, key, model = _provider_config()
    if provider and key:
        candidate = f"cloud:{provider}:{model}"
        if any(item["id"] == candidate for item in catalog):
            return candidate
    return PARSER_MODEL_ID


def _catalog(*, refresh: bool = False) -> list[dict[str, Any]]:
    global _model_catalog_cache
    now = time.monotonic()
    if (
        not refresh
        and _model_catalog_cache is not None
        and now - _model_catalog_cache[0] < MODEL_CATALOG_TTL
    ):
        return _model_catalog_cache[1]
    models = [_model_entry(PARSER_MODEL_ID, "Parser locale", "local", "parser", "parser")]
    for name in _probe_ollama_models():
        models.append(_model_entry(f"local:ollama:{name}", f"Ollama · {name}", "local", "ollama", name))
    for name in _probe_compat_models():
        models.append(
            _model_entry(f"local:compat:{name}", f"Locale · {name}", "local", "compat", name)
        )
    for provider, env_name in (
        ("gemini", "GEMINI_API_KEY"),
        ("openai", "OPENAI_API_KEY"),
        ("anthropic", "ANTHROPIC_API_KEY"),
    ):
        key = _clean_key(os.getenv(env_name, ""))
        configured = _configured_cloud_model(provider)
        if key:
            names = _list_cloud_models(provider, key)
            if configured and configured not in names:
                names = [configured, *names]
            available = True
        else:
            names = [configured] if configured else list(CLOUD_FALLBACK_MODELS.get(provider, []))
            available = False
        for name in names:
            label = f"{_provider_label(provider)} · {name}"
            if not available:
                label += " (chiave mancante)"
            models.append(
                _model_entry(
                    f"cloud:{provider}:{name}",
                    label,
                    "cloud",
                    provider,
                    name,
                    available=available,
                )
            )
    _model_catalog_cache = (now, models)
    return models


def _invalidate_catalog() -> None:
    global _model_catalog_cache
    _model_catalog_cache = None


def _model_entry(
    model_id: str,
    label: str,
    group: str,
    provider: str,
    model: str,
    *,
    available: bool = True,
) -> dict[str, Any]:
    return {
        "id": model_id,
        "label": label,
        "group": group,
        "provider": provider,
        "model": model,
        "available": available,
    }


def _provider_label(provider: str) -> str:
    return {"gemini": "Gemini", "openai": "OpenAI", "anthropic": "Anthropic"}.get(provider, provider)


def _configured_cloud_model(provider: str) -> str:
    defaults = {
        "gemini": os.getenv("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL,
        "openai": os.getenv("OPENAI_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini",
        "anthropic": os.getenv("ANTHROPIC_MODEL", "claude-3-5-haiku-latest").strip()
        or "claude-3-5-haiku-latest",
    }
    return defaults.get(provider, "")


def _provider_key(provider: str) -> str:
    env_name = {
        "gemini": "GEMINI_API_KEY",
        "openai": "OPENAI_API_KEY",
        "anthropic": "ANTHROPIC_API_KEY",
    }.get(provider, "")
    return _clean_key(os.getenv(env_name, "")) if env_name else ""


def _probe_ollama_models() -> list[str]:
    base = _ollama_base()
    if not base:
        return []
    try:
        payload = _get_json(f"{base}/api/tags", timeout=0.6)
    except Exception:
        return []
    names: list[str] = []
    for item in payload.get("models") or []:
        name = str(item.get("name") or item.get("model") or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def _probe_compat_models() -> list[str]:
    base = _compat_openai_base()
    if not base:
        return []
    try:
        payload = _get_json(f"{base}/models", timeout=0.6)
    except Exception:
        return []
    names: list[str] = []
    for item in payload.get("data") or []:
        name = str(item.get("id") or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def _list_cloud_models(provider: str, api_key: str) -> list[str]:
    try:
        if provider == "gemini":
            names = _list_gemini_models(api_key)
        elif provider == "openai":
            names = _list_openai_models(api_key)
        elif provider == "anthropic":
            names = _list_anthropic_models(api_key)
        else:
            names = []
    except Exception:
        names = []
    fallback = list(CLOUD_FALLBACK_MODELS.get(provider, []))
    merged: list[str] = []
    for name in names or fallback:
        if name and name not in merged:
            merged.append(name)
    return merged[:24]


def _list_gemini_models(api_key: str) -> list[str]:
    client = _get_gemini_client(api_key)
    names: list[str] = []
    for model in client.models.list():
        raw = str(getattr(model, "name", "") or "")
        name = raw.split("/")[-1].strip()
        if name and _is_chat_gemini_model(name) and name not in names:
            names.append(name)
    return names


def _is_chat_gemini_model(name: str) -> bool:
    lowered = name.lower()
    return not any(marker in lowered for marker in GEMINI_SKIP_MARKERS)


def _list_openai_models(api_key: str) -> list[str]:
    base = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").strip().rstrip("/")
    payload = _get_json(
        f"{base}/models",
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=2.0,
    )
    names: list[str] = []
    preferred: list[str] = []
    for item in payload.get("data") or []:
        name = str(item.get("id") or "").strip()
        if not name:
            continue
        lowered = name.lower()
        if any(token in lowered for token in ("gpt", "o1", "o3", "o4", "chatgpt")):
            preferred.append(name)
        else:
            names.append(name)
    return (preferred or names)[:24]


def _list_anthropic_models(api_key: str) -> list[str]:
    payload = _get_json(
        "https://api.anthropic.com/v1/models",
        headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
        timeout=2.0,
    )
    names: list[str] = []
    for item in payload.get("data") or []:
        name = str(item.get("id") or "").strip()
        if name and name not in names:
            names.append(name)
    return names


def _ollama_base() -> str:
    return _local_http_base(os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434"))


def _ollama_openai_base() -> str:
    base = _ollama_base()
    return f"{base}/v1" if base else ""


def _compat_openai_base() -> str:
    return _local_http_base(os.getenv("LOCAL_LLM_BASE_URL", ""), require_v1=True)


def _local_http_base(raw: str, *, require_v1: bool = False) -> str:
    value = (raw or "").strip().rstrip("/")
    if not value:
        return ""
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in LOCAL_HOSTS:
        return ""
    if require_v1 and not value.endswith("/v1"):
        value = f"{value}/v1"
    return value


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
        "Per send_email e delete_file chiama lo strumento, ma non dire mai che l'azione "
        "è già stata eseguita: un umano deve confermarla."
    )


def _decide_openai(
    message: str,
    api_key: str,
    model: str,
    base: str | None = None,
) -> tuple[list[dict[str, Any]], str]:
    base = (base or os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")).strip().rstrip("/")
    body = {
        "model": model,
        "temperature": 0.2,
        "messages": [
            {"role": "system", "content": _system_prompt()},
            {"role": "user", "content": message},
        ],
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
                "name": function.get("name", ""),
                "arguments": _load_args(function.get("arguments")),
            }
        )
    return calls, message_out.get("content") or ""


_TRANSIENT_GEMINI_MARKERS = (
    "503",
    "429",
    "service unavailable",
    "resource_exhausted",
    "timeout",
    "timed out",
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

    client = genai.Client(api_key=api_key)
    _gemini_client_cache = (api_key, client)
    return client


def _decide_gemini(message: str, api_key: str, model: str) -> tuple[list[dict[str, Any]], str]:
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
    for attempt in range(len(delays) + 1):
        try:
            interaction = client.interactions.create(
                model=model,
                input=message,
                system_instruction=_system_prompt(),
                tools=gemini_tools,
                store=False,
            )
            break
        except Exception as exc:
            if attempt >= len(delays) or not _is_transient_gemini_error(exc):
                raise
            time.sleep(delays[attempt])
    calls: list[dict[str, Any]] = []
    for step in getattr(interaction, "steps", None) or []:
        if getattr(step, "type", None) == "function_call":
            raw_args = getattr(step, "arguments", None)
            calls.append(
                {
                    "name": getattr(step, "name", "") or "",
                    "arguments": dict(raw_args) if isinstance(raw_args, dict) else _load_args(raw_args),
                }
            )
    prose = (getattr(interaction, "output_text", None) or "").strip()
    return calls, prose


def _decide_anthropic(message: str, api_key: str, model: str) -> tuple[list[dict[str, Any]], str]:
    body = {
        "model": model,
        "max_tokens": 800,
        "temperature": 0.2,
        "system": _system_prompt(),
        "messages": [{"role": "user", "content": message}],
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
            calls.append({"name": block.get("name", ""), "arguments": block.get("input") or {}})
        elif block.get("type") == "text" and block.get("text"):
            texts.append(block["text"])
    return calls, "\n".join(texts).strip()


def _get_json(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: float = 2.0,
) -> dict[str, Any]:
    if not url.startswith(("https://", "http://")):
        raise RuntimeError("URL del provider LLM non valido")
    request = urllib.request.Request(url, headers=headers or {}, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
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
