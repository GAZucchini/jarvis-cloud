"""Strumenti dell'assistente.

Gli strumenti sicuri leggono mock o scrivono su SQLite ed eseguiti subito.
Gli strumenti sensibili non fanno mai l'operazione qui: il backend li mette
in coda e li simula solo dopo la conferma umana.
"""

from __future__ import annotations

import base64
import logging
import re
from datetime import date, datetime, timedelta
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Any, Callable

from . import storage
from .paths import BASE_DIR

log = logging.getLogger("jarvis.tools")

ROOT = BASE_DIR
CREDENTIALS_PATH = BASE_DIR / "credentials.json"
TOKEN_PATH = BASE_DIR / "token.json"

MAX_TITLE_LEN = 200
MAX_CONTENT_LEN = 8000
MAX_REMINDER_LEN = 500
MAX_EMAIL_LEN = 254
MAX_SUBJECT_LEN = 200
MAX_BODY_LEN = 20000
DUE_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2})?$")
GOOGLE_HTTP_TIMEOUT = 20
OAUTH_TIMEOUT_SECONDS = 90

GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/calendar.readonly",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/gmail.send",
]

_cached_creds: Any = None
_cached_services: dict[str, Any] = {}

SAFE_TOOL_NAMES = {
    "list_calendar_events",
    "summarize_unread_emails",
    "create_email_draft",
    "save_note",
    "list_notes",
    "add_reminder",
    "list_reminders",
}

SENSITIVE_TOOL_NAMES = {
    "send_email",
    "delete_file",
    "calendar.create_event",
    "calendar.update_event",
}

WEEKDAYS = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
MONTHS = [
    "gennaio",
    "febbraio",
    "marzo",
    "aprile",
    "maggio",
    "giugno",
    "luglio",
    "agosto",
    "settembre",
    "ottobre",
    "novembre",
    "dicembre",
]


def is_sensitive(name: str) -> bool:
    return name in SENSITIVE_TOOL_NAMES


def is_known(name: str) -> bool:
    return name in SAFE_TOOL_NAMES or name in SENSITIVE_TOOL_NAMES


def tool_specs() -> list[dict[str, Any]]:
    """Schema JSON degli strumenti, pronto per il function calling."""
    empty = {"type": "object", "properties": {}, "additionalProperties": False}
    email_props = {
        "type": "object",
        "properties": {
            "to": {"type": "string", "description": "Destinatario, indirizzo email"},
            "subject": {"type": "string", "description": "Oggetto"},
            "body": {"type": "string", "description": "Corpo del messaggio"},
        },
        "required": ["to", "subject", "body"],
        "additionalProperties": False,
    }
    return [
        {
            "name": "list_calendar_events",
            "description": "Elenca gli impegni di oggi e di domani da Google Calendar (o dati mock se credentials.json manca).",
            "parameters": empty,
        },
        {
            "name": "summarize_unread_emails",
            "description": "Restituisce le ultime email non lette da Gmail e un riassunto (o dati mock se credentials.json manca).",
            "parameters": empty,
        },
        {
            "name": "create_email_draft",
            "description": "Crea una bozza email in Gmail e la salva anche in locale. Non invia nulla.",
            "parameters": email_props,
        },
        {
            "name": "save_note",
            "description": "Salva una nota personale nel database locale.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["title", "content"],
                "additionalProperties": False,
            },
        },
        {
            "name": "list_notes",
            "description": "Elenca le note salvate.",
            "parameters": empty,
        },
        {
            "name": "add_reminder",
            "description": "Salva un promemoria con una scadenza.",
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Cosa ricordare"},
                    "due_date": {
                        "type": "string",
                        "description": "Scadenza, idealmente YYYY-MM-DD o YYYY-MM-DD HH:MM",
                    },
                },
                "required": ["text", "due_date"],
                "additionalProperties": False,
            },
        },
        {
            "name": "list_reminders",
            "description": "Elenca i promemoria salvati.",
            "parameters": empty,
        },
        {
            "name": "send_email",
            "description": (
                "Chiede conferma umana prima di inviare un'email. "
                "Non invia nulla da solo: il backend crea un'azione pending."
            ),
            "parameters": email_props,
        },
        {
            "name": "delete_file",
            "description": (
                "Chiede conferma umana prima di eliminare un file. "
                "Non cancella nulla da solo: il backend crea un'azione pending."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "Nome del file"},
                },
                "required": ["filename"],
                "additionalProperties": False,
            },
        },
    ]


def run_safe(name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    if name not in SAFE_TOOL_NAMES:
        raise ValueError(f"Strumento non eseguibile in automatico: {name}")
    handler = _SAFE_HANDLERS[name]
    return handler(args or {})


def queue_sensitive(name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
    """Valida e registra un'azione sensibile. Non la esegue."""
    if name not in SENSITIVE_TOOL_NAMES:
        raise ValueError(f"Strumento non sensibile: {name}")
    payload = _validate_sensitive(name, args or {})
    summary = _summary(name, payload)
    return storage.create_pending_action(name, summary, payload)


def simulation_text(name: str, payload: dict[str, Any]) -> str:
    """Testo di simulazione, senza effetti collaterali."""
    payload = _validate_sensitive(name, payload)
    if name == "send_email":
        return (
            f"[simulazione] Email verso {payload['to']} segnata come inviata. "
            f"Oggetto: {payload['subject']}. Nessun messaggio è uscito da questo computer."
        )
    if name == "delete_file":
        return (
            f"[simulazione] Eliminazione di «{payload['filename']}» segnata come eseguita. "
            "Nessun file è stato cancellato dal disco."
        )
    if name == "calendar.create_event":
        return (
            f"[simulazione] Creazione evento «{payload.get('title') or payload.get('summary') or 'evento'}» "
            "segnata come eseguita. Google Calendar resta in sola lettura."
        )
    if name == "calendar.update_event":
        return (
            f"[simulazione] Aggiornamento evento {payload.get('event_id') or 'n/d'} "
            "segnato come eseguito. Google Calendar resta in sola lettura."
        )
    raise ValueError(f"Azione sensibile sconosciuta: {name}")


def google_configured() -> bool:
    return CREDENTIALS_PATH.is_file()


def action_is_simulated(name: str) -> bool:
    """`delete_file` resta sempre simulato; `send_email` è reale solo con Gmail configurato."""
    if name == "send_email":
        return not google_configured()
    return True


def _get_google_credentials() -> Any | None:
    """Restituisce credenziali OAuth 2.0 valide (con cache in memoria), oppure None se credentials.json manca."""
    global _cached_creds

    if not google_configured():
        _cached_creds = None
        _cached_services.clear()
        return None

    if _cached_creds is not None and _cached_creds.valid and _cached_creds.has_scopes(GOOGLE_SCOPES):
        return _cached_creds

    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    creds: Any = _cached_creds
    if creds is None and TOKEN_PATH.is_file():
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), GOOGLE_SCOPES)
    if creds is not None and not creds.has_scopes(GOOGLE_SCOPES):
        creds = None

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file(str(CREDENTIALS_PATH), GOOGLE_SCOPES)
            creds = flow.run_local_server(port=0, timeout_seconds=OAUTH_TIMEOUT_SECONDS)
        if creds is None or not creds.valid:
            raise RuntimeError("Autorizzazione Google non completata")
        TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
        try:
            TOKEN_PATH.chmod(0o600)
        except OSError:
            pass
        _cached_services.clear()

    _cached_creds = creds
    return creds


def _get_google_service(api_name: str, version: str) -> Any | None:
    creds = _get_google_credentials()
    if creds is None:
        return None
    cached = _cached_services.get(api_name)
    if cached is not None:
        return cached
    import httplib2
    from google_auth_httplib2 import AuthorizedHttp
    from googleapiclient.discovery import build

    http = AuthorizedHttp(creds, http=httplib2.Http(timeout=GOOGLE_HTTP_TIMEOUT))
    service = build(api_name, version, http=http, cache_discovery=False)
    _cached_services[api_name] = service
    return service


def _calendar_service() -> Any | None:
    return _get_google_service("calendar", "v3")


def _gmail_service() -> Any | None:
    return _get_google_service("gmail", "v1")


def _build_raw_mime_message(to_addr: str, subject: str, body: str) -> str:
    msg = EmailMessage()
    msg["To"] = to_addr
    msg["Subject"] = subject
    msg.set_content(body)
    return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")


def execute_confirmed_sensitive(name: str, payload: dict[str, Any]) -> str:
    """Esegue un'azione sensibile SOLO dopo conferma umana esplicita.

    `delete_file` resta sempre simulato.
    `send_email` invia via Gmail API se `credentials.json` è presente,
    altrimenti esegue la simulazione mock.
    """
    validated = _validate_sensitive(name, payload)
    if name == "delete_file":
        return simulation_text(name, validated)
    if name in {"calendar.create_event", "calendar.update_event"}:
        return simulation_text(name, validated)
    if name == "send_email":
        service = _gmail_service()
        if service is None:
            return simulation_text(name, validated)
        raw = _build_raw_mime_message(validated["to"], validated["subject"], validated["body"])
        sent = service.users().messages().send(userId="me", body={"raw": raw}).execute()
        msg_id = sent.get("id", "n/d")
        return (
            f"Email inviata davvero tramite Gmail a {validated['to']}. "
            f"Oggetto: {validated['subject']}. ID messaggio: {msg_id}."
        )
    raise ValueError(f"Azione sensibile sconosciuta: {name}")


def _require_text(args: dict[str, Any], key: str, label: str, max_len: int | None = None) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Manca {label}")
    text = value.strip()
    if max_len is not None and len(text) > max_len:
        raise ValueError(f"Valore troppo lungo per {label}")
    return text


def _reject_header_injection(value: str, label: str) -> None:
    if any(char in value for char in ("\r", "\n", "\x00")):
        raise ValueError(f"{label} contiene caratteri non consentiti")


def _validate_email_fields(args: dict[str, Any]) -> dict[str, str]:
    to_addr = _require_text(args, "to", "il destinatario", MAX_EMAIL_LEN)
    subject = _require_text(args, "subject", "l'oggetto", MAX_SUBJECT_LEN)
    body = _require_text(args, "body", "il corpo", MAX_BODY_LEN)
    _reject_header_injection(to_addr, "Il destinatario")
    _reject_header_injection(subject, "L'oggetto")
    _, parsed = parseaddr(to_addr)
    if not parsed or "@" not in parsed or "." not in parsed.split("@")[-1]:
        raise ValueError("Il destinatario non sembra un indirizzo email")
    if parsed != to_addr:
        raise ValueError("Il destinatario deve essere un solo indirizzo email")
    return {"to": to_addr, "subject": subject, "body": body}


def _validate_due_date(due_date: str) -> str:
    if not DUE_DATE_RE.match(due_date):
        raise ValueError("La scadenza deve essere YYYY-MM-DD o YYYY-MM-DD HH:MM")
    day = due_date[:10]
    try:
        date.fromisoformat(day)
    except ValueError as exc:
        raise ValueError("La scadenza non è una data valida") from exc
    if len(due_date) > 10:
        hour = int(due_date[11:13])
        minute = int(due_date[14:16])
        if hour > 23 or minute > 59:
            raise ValueError("La scadenza non è un orario valido")
    return due_date


def _validate_sensitive(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "send_email":
        return _validate_email_fields(args)
    if name == "delete_file":
        filename = _require_text(args, "filename", "il nome del file")
        if len(filename) > 180:
            raise ValueError("Nome file troppo lungo")
        if any(part in filename for part in ("..", "/", "\\", "\x00")):
            raise ValueError("Nome file non consentito")
        return {"filename": filename}
    if name == "calendar.create_event":
        title = str(args.get("title") or args.get("summary") or "").strip()
        start = str(args.get("start") or "").strip()
        if not title:
            raise ValueError("Manca il titolo dell'evento")
        if not start:
            raise ValueError("Manca l'inizio dell'evento")
        payload = {"title": title, "start": start}
        if args.get("message_id"):
            payload["message_id"] = str(args["message_id"])
        return payload
    if name == "calendar.update_event":
        event_id = str(args.get("event_id") or "").strip()
        if not event_id:
            raise ValueError("Manca l'identificativo dell'evento")
        payload = {"event_id": event_id}
        if args.get("start"):
            payload["start"] = str(args["start"]).strip()
        if args.get("title") or args.get("summary"):
            payload["title"] = str(args.get("title") or args.get("summary")).strip()
        if args.get("message_id"):
            payload["message_id"] = str(args["message_id"])
        return payload
    raise ValueError(f"Azione sensibile sconosciuta: {name}")


def _summary(name: str, payload: dict[str, Any]) -> str:
    if name == "send_email":
        return f"Inviare un'email a {payload['to']} — {payload['subject']}"
    if name == "delete_file":
        return f"Eliminare il file «{payload['filename']}» (simulazione, il disco non viene toccato)"
    if name == "calendar.create_event":
        return f"Creare l'evento «{payload['title']}» (simulazione, il calendario non viene modificato)"
    if name == "calendar.update_event":
        return f"Aggiornare l'evento {payload['event_id']} (simulazione, il calendario non viene modificato)"
    raise ValueError(name)


def _mock_calendar_events() -> dict[str, Any]:
    today = date.today()
    tomorrow = today + timedelta(days=1)
    return {
        "today": _day_payload(today, _events_for(today, 0)),
        "tomorrow": _day_payload(tomorrow, _events_for(tomorrow, 1)),
        "is_mock": True,
    }


def _format_event_entry(item: dict[str, Any]) -> tuple[date | None, dict[str, str]]:
    start = item.get("start") or {}
    end = item.get("end") or {}
    title = (item.get("summary") or "(senza titolo)").strip()
    place = (item.get("location") or "").strip()

    if "dateTime" in start:
        start_dt = datetime.fromisoformat(start["dateTime"].replace("Z", "+00:00")).astimezone()
        end_dt = (
            datetime.fromisoformat(end["dateTime"].replace("Z", "+00:00")).astimezone()
            if "dateTime" in end
            else None
        )
        time_label = start_dt.strftime("%H:%M")
        if end_dt is not None:
            minutes = max(0, int((end_dt - start_dt).total_seconds() // 60))
            duration = f"{minutes} min"
        else:
            duration = "orario"
        return start_dt.date(), {"time": time_label, "title": title, "place": place, "duration": duration}

    if "date" in start:
        event_date = date.fromisoformat(start["date"])
        return event_date, {"time": "Tutto il giorno", "title": title, "place": place, "duration": "intera giornata"}

    return None, {"time": "—", "title": title, "place": place, "duration": "—"}


def _list_calendar_events(_: dict[str, Any]) -> dict[str, Any]:
    if not google_configured():
        return _mock_calendar_events()
    try:
        service = _calendar_service()
        if service is None:
            raise RuntimeError("Google Calendar non disponibile")
        today = date.today()
        tomorrow = today + timedelta(days=1)
        local_tz = datetime.now().astimezone().tzinfo
        start_dt = datetime(today.year, today.month, today.day, 0, 0, 0, tzinfo=local_tz)
        end_dt = start_dt + timedelta(days=2)

        response = (
            service.events()
            .list(
                calendarId="primary",
                timeMin=start_dt.isoformat(),
                timeMax=end_dt.isoformat(),
                singleEvents=True,
                orderBy="startTime",
            )
            .execute()
        )
        today_events: list[dict[str, str]] = []
        tomorrow_events: list[dict[str, str]] = []
        for item in response.get("items") or []:
            event_date, entry = _format_event_entry(item)
            if event_date == today:
                today_events.append(entry)
            elif event_date == tomorrow:
                tomorrow_events.append(entry)
        return {
            "today": _day_payload(today, today_events),
            "tomorrow": _day_payload(tomorrow, tomorrow_events),
            "is_mock": False,
        }
    except Exception as exc:
        log.warning("Errore Google Calendar: %s", exc)
        raise ValueError("Impossibile leggere Google Calendar. Riprova o controlla l'autorizzazione.") from exc


def _events_for(day: date, offset: int) -> list[dict[str, str]]:
    if day.weekday() >= 5:
        weekend = [
            {"time": "10:00", "title": "Spesa settimanale", "place": "Mercato rionale", "duration": "45 min"},
            {"time": "16:30", "title": "Passeggiata e telefonata a casa", "place": "Parco", "duration": "40 min"},
        ]
        if offset == 1:
            weekend = [
                {"time": "11:15", "title": "Pranzo con Luca", "place": "Trattoria del centro", "duration": "90 min"},
                {"time": "18:00", "title": "Preparare la settimana", "place": "Casa", "duration": "30 min"},
            ]
        return weekend
    catalogs = [
        [
            {"time": "09:15", "title": "Stand-up del team", "place": "Videochiamata", "duration": "20 min"},
            {"time": "11:00", "title": "Revisione bozza proposta", "place": "Studio", "duration": "45 min"},
            {"time": "15:30", "title": "Palestra", "place": "Centro sportivo", "duration": "60 min"},
        ],
        [
            {"time": "09:00", "title": "Blocco di lavoro profondo", "place": "Studio", "duration": "90 min"},
            {"time": "14:00", "title": "Call con il cliente Nord", "place": "Videochiamata", "duration": "45 min"},
            {"time": "17:45", "title": "Dentista", "place": "Studio Ricci", "duration": "30 min"},
        ],
    ]
    return catalogs[offset % 2]


def _day_payload(day: date, events: list[dict[str, str]]) -> dict[str, Any]:
    label = f"{WEEKDAYS[day.weekday()]} {day.day} {MONTHS[day.month - 1]}"
    return {"date": day.isoformat(), "label": label, "events": events}


def _mock_unread_emails() -> dict[str, Any]:
    emails = [
        {
            "from": "Giulia Rossi <giulia.rossi@example.com>",
            "subject": "Conferma riunione di domani",
            "preview": "Spostiamo la call alle 14:00. Ti mando l'ordine del giorno entro stasera.",
            "received": "08:12",
        },
        {
            "from": "Studio Bianchi <amministrazione@studio-bianchi.example>",
            "subject": "Fattura 184 in scadenza",
            "preview": "La fattura di marzo scade venerdì. In allegato il PDF e le coordinate.",
            "received": "09:41",
        },
        {
            "from": "Marco Vitali <marco.vitali@example.com>",
            "subject": "Bozza del preventivo",
            "preview": "Ho aggiornato i prezzi della sezione hardware. Puoi darci un'occhiata oggi?",
            "received": "11:05",
        },
    ]
    summary = (
        "Tre messaggi non letti: Giulia conferma la call di domani alle 14:00, "
        "lo studio Bianchi segnala una fattura in scadenza venerdì, "
        "Marco chiede un riscontro sulla bozza del preventivo."
    )
    return {"count": len(emails), "summary": summary, "emails": emails, "is_mock": True}


def _header_value(headers: list[dict[str, str]], name: str) -> str:
    target = name.lower()
    for header in headers:
        if (header.get("name") or "").lower() == target:
            return (header.get("value") or "").strip()
    return ""


def _summarize_unread_emails(_: dict[str, Any]) -> dict[str, Any]:
    if not google_configured():
        return _mock_unread_emails()
    try:
        service = _gmail_service()
        if service is None:
            raise RuntimeError("Gmail non disponibile")
        listed = (
            service.users()
            .messages()
            .list(userId="me", q="is:unread", maxResults=5)
            .execute()
        )
        refs = listed.get("messages") or []
        emails: list[dict[str, str]] = []
        for ref in refs:
            msg_id = ref.get("id")
            if not msg_id:
                continue
            detail = (
                service.users()
                .messages()
                .get(
                    userId="me",
                    id=msg_id,
                    format="metadata",
                    metadataHeaders=["From", "Subject", "Date"],
                )
                .execute()
            )
            headers = (detail.get("payload") or {}).get("headers") or []
            sender = _header_value(headers, "From") or "Mittente sconosciuto"
            subject = _header_value(headers, "Subject") or "(senza oggetto)"
            received = _header_value(headers, "Date") or ""
            snippet = (detail.get("snippet") or "").strip()
            emails.append(
                {
                    "from": sender,
                    "subject": subject,
                    "preview": snippet,
                    "received": received,
                }
            )
        if not emails:
            summary = "Nessuna email non letta in Gmail."
        else:
            summary = f"{len(emails)} email non lette recuperate da Gmail."
        return {"count": len(emails), "summary": summary, "emails": emails, "is_mock": False}
    except Exception as exc:
        log.warning("Errore Gmail: %s", exc)
        raise ValueError("Impossibile leggere Gmail. Riprova o controlla l'autorizzazione.") from exc


def _create_email_draft(args: dict[str, Any]) -> dict[str, Any]:
    fields = _validate_email_fields(args)
    draft = storage.create_email_draft(fields["to"], fields["subject"], fields["body"])
    if google_configured():
        try:
            service = _gmail_service()
            if service is not None:
                raw = _build_raw_mime_message(fields["to"], fields["subject"], fields["body"])
                created = (
                    service.users()
                    .drafts()
                    .create(userId="me", body={"message": {"raw": raw}})
                    .execute()
                )
                draft["gmail_draft_id"] = created.get("id")
                draft["source"] = "gmail"
        except Exception as exc:
            log.warning("Errore creazione bozza Gmail (%s): salvata solo in locale.", exc)
            draft["source"] = "local_fallback"
    else:
        draft["source"] = "mock"
    return {"draft": draft}


def _save_note(args: dict[str, Any]) -> dict[str, Any]:
    title = _require_text(args, "title", "il titolo", MAX_TITLE_LEN)
    content = _require_text(args, "content", "il contenuto", MAX_CONTENT_LEN)
    return {"note": storage.save_note(title, content)}


def _list_notes(_: dict[str, Any]) -> dict[str, Any]:
    notes = storage.list_notes()
    return {"count": len(notes), "notes": notes}


def _add_reminder(args: dict[str, Any]) -> dict[str, Any]:
    text = _require_text(args, "text", "il testo del promemoria", MAX_REMINDER_LEN)
    due_date = _validate_due_date(_require_text(args, "due_date", "la scadenza", 16))
    return {"reminder": storage.add_reminder(text, due_date)}


def _list_reminders(_: dict[str, Any]) -> dict[str, Any]:
    reminders = storage.list_reminders()
    return {"count": len(reminders), "reminders": reminders}


_SAFE_HANDLERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "list_calendar_events": _list_calendar_events,
    "summarize_unread_emails": _summarize_unread_emails,
    "create_email_draft": _create_email_draft,
    "save_note": _save_note,
    "list_notes": _list_notes,
    "add_reminder": _add_reminder,
    "list_reminders": _list_reminders,
}
