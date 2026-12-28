"""API locale di J.A.R.V.I.S. Chat, azioni in attesa, file statici."""

from __future__ import annotations

import hmac
import json
import logging
import os
import secrets
from contextlib import asynccontextmanager
from urllib.parse import urlparse

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import agent, model_catalog, providers, settings_store, storage, tools
from .paths import BASE_DIR, RESOURCE_DIR

ROOT = BASE_DIR
STATIC_DIR = RESOURCE_DIR / "static"
SESSION_TOKEN = secrets.token_urlsafe(32)
TOKEN_HEADER = "X-Jarvis-Token"
LOCAL_BROWSER_HOSTS = {"127.0.0.1", "localhost", "::1"}

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("jarvis")


def debug_enabled() -> bool:
    return os.getenv("JARVIS_DEBUG", "").strip() == "1"


def _decorate_action(action: dict) -> dict:
    decorated = dict(action)
    simulated = tools.action_is_simulated(str(action.get("action_type") or ""))
    decorated["is_simulated"] = simulated
    decorated["mode"] = "simulated" if simulated else "real"
    return decorated


def _request_host(value: str) -> str:
    parsed = urlparse(value)
    return (parsed.hostname or "").lower()


def require_action_guard(request: Request) -> None:
    provided = request.headers.get(TOKEN_HEADER) or ""
    if not provided or not hmac.compare_digest(provided, SESSION_TOKEN):
        raise HTTPException(status_code=403, detail="Token di sessione non valido")
    for header_name in ("origin", "referer"):
        raw = (request.headers.get(header_name) or "").strip()
        if not raw:
            continue
        if _request_host(raw) not in LOCAL_BROWSER_HOSTS:
            raise HTTPException(status_code=403, detail="Origine non consentita")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings_store.ensure_ready()
    settings_store.migrate_selected_model()
    status = agent.llm_status()
    log.info("Database pronto in %s", storage.DB_PATH)
    if status["mode"] == "llm" and status["provider"]:
        log.info("Modalità agente: %s (modello: %s)", status["provider"], status["model"])
    else:
        log.info("Modalità agente: local")
    if tools.google_configured():
        log.info("Google Calendar/Gmail: credentials.json trovato (%s)", tools.CREDENTIALS_PATH)
    else:
        log.info("Google Calendar/Gmail: credentials.json assente, uso dati mock")
    yield


_DEBUG = debug_enabled()
app = FastAPI(
    title="J.A.R.V.I.S.",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs" if _DEBUG else None,
    redoc_url="/redoc" if _DEBUG else None,
    openapi_url="/openapi.json" if _DEBUG else None,
)
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=["127.0.0.1", "localhost", "[::1]"],
)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)

    @field_validator("message")
    @classmethod
    def message_must_not_be_blank(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("Scrivi un messaggio")
        return text


class ChatOut(BaseModel):
    reply: str
    mode: str
    model: str | None = None
    tool: str | None = None
    pending_action: dict | None = None


class SelectedModelIn(BaseModel):
    id: str = Field(min_length=1)


class CloudProviderIn(BaseModel):
    api_key: str = Field(min_length=1)


class OllamaProviderIn(BaseModel):
    host: str = Field(min_length=1)


class CompatProviderIn(BaseModel):
    base_url: str = Field(min_length=1)
    api_key: str | None = None


def _settings_payload() -> dict:
    rows: list[dict] = []
    for provider_id, spec in providers.PROVIDERS.items():
        if provider_id == "parser":
            continue
        row = {"id": spec.id, "label": spec.label, "kind": spec.kind}
        if spec.kind == "cloud":
            row.update(settings_store.secret_status(provider_id))
        elif provider_id == "ollama":
            ui_host = settings_store.get_setting("ollama_host")
            env_host = (os.getenv("OLLAMA_HOST") or "").strip()
            try:
                resolved_host = model_catalog.ollama_host()
            except ValueError:
                resolved_host = ""
            row.update(
                {
                    "configured": bool(resolved_host),
                    "hint": "",
                    "source": "ui" if ui_host else ("env" if env_host else "default"),
                    "reachable": model_catalog.probe_ollama_reachable(),
                }
            )
        elif provider_id == "compat":
            ui_url = settings_store.get_setting("local_llm_base_url")
            key_status = settings_store.secret_status("compat")
            row.update(
                {
                    "configured": bool(ui_url.strip()),
                    "hint": key_status["hint"],
                    "source": key_status["source"] if key_status["configured"] else ("ui" if ui_url else ""),
                    "reachable": model_catalog.probe_compat_reachable() if ui_url.strip() else False,
                }
            )
        rows.append(row)

    return {
        "selected": settings_store.selected_model(),
        "ollama_host": settings_store.get_setting("ollama_host") or os.getenv("OLLAMA_HOST", ""),
        "local_llm_base_url": settings_store.get_setting("local_llm_base_url")
        or os.getenv("LOCAL_LLM_BASE_URL", ""),
        "ollama_reachable": model_catalog.probe_ollama_reachable(),
        "compat_reachable": model_catalog.probe_compat_reachable(),
        "providers": rows,
    }


class ActionOut(BaseModel):
    ok: bool
    status: str
    log: str | None = None
    action: dict


@app.get("/")
def index() -> HTMLResponse:
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    meta = f'<meta name="jarvis-token" content="{SESSION_TOKEN}">'
    needle = '<meta charset="utf-8">'
    if needle in html:
        html = html.replace(needle, needle + "\n  " + meta, 1)
    else:
        html = html.replace("<head>", "<head>\n  " + meta, 1)
    return HTMLResponse(
        html,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "Pragma": "no-cache",
        },
    )


@app.get("/favicon.ico")
def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "favicon.ico")


@app.get("/api/health")
def health() -> dict:
    status = agent.llm_status()
    payload = {
        "ok": True,
        "mode": status["mode"],
        "provider": status["provider"],
        "model": status["selected"],
        "available": status["available"],
        "supports_tools": status["supports_tools"],
    }
    if debug_enabled():
        payload["db"] = str(storage.DB_PATH)
    return payload


@app.get("/api/models")
def get_models() -> dict:
    return model_catalog.list_models()


@app.put("/api/models/selected")
def put_selected_model(body: SelectedModelIn) -> dict:
    try:
        return model_catalog.select_model(body.id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/settings")
def get_settings() -> dict:
    return _settings_payload()


@app.put("/api/settings/providers/{provider}")
def put_settings_provider(provider: str, body: dict) -> dict:
    try:
        spec = providers.get_provider(provider)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if provider == "parser":
        raise HTTPException(status_code=400, detail="Provider non configurabile")
    try:
        if spec.kind == "cloud":
            payload = CloudProviderIn.model_validate(body)
            settings_store.set_secret(provider, payload.api_key)
        elif provider == "ollama":
            payload = OllamaProviderIn.model_validate(body)
            host = model_catalog.validate_local_provider_url(payload.host)
            settings_store.set_setting("ollama_host", host)
        elif provider == "compat":
            payload = CompatProviderIn.model_validate(body)
            base_url = model_catalog.validate_local_provider_url(payload.base_url)
            settings_store.set_setting("local_llm_base_url", base_url)
            if payload.api_key is not None and payload.api_key.strip():
                settings_store.set_secret("compat", payload.api_key)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _settings_payload()


@app.delete("/api/settings/providers/{provider}")
def delete_settings_provider(provider: str) -> dict:
    try:
        spec = providers.get_provider(provider)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if provider == "parser":
        raise HTTPException(status_code=400, detail="Provider non configurabile")
    if spec.kind == "cloud":
        settings_store.delete_secret(provider)
    elif provider == "ollama":
        settings_store.set_setting("ollama_host", "")
    elif provider == "compat":
        settings_store.delete_secret("compat")
        settings_store.set_setting("local_llm_base_url", "")
    return _settings_payload()


@app.get("/api/chat/history")
def chat_history() -> dict:
    return {
        "messages": storage.list_chat_messages(limit=100),
        "session_id": storage.active_chat_session_id(),
    }


@app.get("/api/chat/sessions")
def chat_sessions(q: str = "") -> dict:
    return {
        "sessions": storage.list_chat_sessions(q),
        "active_id": storage.active_chat_session_id(),
    }


@app.post("/api/chat/sessions")
def create_chat_session() -> dict:
    session = storage.create_chat_session()
    return {"session": session, "active_id": session["id"]}


@app.put("/api/chat/sessions/{session_id}/activate")
def activate_chat_session(session_id: int) -> dict:
    session = storage.activate_chat_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Sessione non trovata")
    return {
        "session": session,
        "active_id": session["id"],
        "messages": storage.list_chat_messages(limit=100, session_id=session["id"]),
    }


@app.get("/api/notes")
def notes() -> dict:
    return {"notes": storage.list_notes()}


@app.get("/api/reminders")
def reminders() -> dict:
    return {"reminders": storage.list_reminders()}


@app.post("/api/chat", response_model=ChatOut)
def chat(body: ChatIn) -> ChatOut:
    try:
        result = agent.handle(body.message)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ChatOut(**result)


@app.post("/api/chat/stream")
def chat_stream(body: ChatIn):
    def events():
        try:
            for item in agent.handle_stream(body.message):
                yield f"event: {item['event']}\ndata: {json.dumps(item['data'], ensure_ascii=False)}\n\n"
        except ValueError as exc:
            payload = json.dumps({"message": str(exc)}, ensure_ascii=False)
            yield f"event: error\ndata: {payload}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream")


@app.get("/api/actions")
def actions(status: str = "pending") -> dict:
    try:
        items = storage.list_actions(status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"actions": [_decorate_action(item) for item in items]}


@app.post("/api/actions/{action_id}/confirm", response_model=ActionOut)
def confirm_action(action_id: int, request: Request) -> ActionOut:
    require_action_guard(request)
    existing = storage.get_action(action_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Azione non trovata")
    if existing["status"] != "pending":
        raise HTTPException(status_code=409, detail=f"Azione già {existing['status']}")
    if existing["action_type"] not in tools.SENSITIVE_TOOL_NAMES:
        raise HTTPException(status_code=400, detail="Tipo di azione non confermabile")
    claimed = storage.claim_action(action_id)
    if claimed is None:
        raise HTTPException(status_code=409, detail="Azione già risolta")
    try:
        message = tools.execute_confirmed_sensitive(claimed["action_type"], claimed["payload"])
    except ValueError as exc:
        storage.release_action(action_id)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        storage.release_action(action_id)
        log.exception("Errore esecuzione azione #%s", action_id)
        raise HTTPException(status_code=502, detail="Errore durante l'esecuzione dell'azione") from exc
    updated = storage.resolve_action(action_id, "executed", from_status="executing")
    if updated is None:
        raise HTTPException(status_code=409, detail="Azione già risolta")
    log.info("Azione #%s confermata: %s", action_id, message)
    return ActionOut(ok=True, status="executed", log=message, action=_decorate_action(updated))


@app.post("/api/actions/{action_id}/cancel", response_model=ActionOut)
def cancel_action(action_id: int, request: Request) -> ActionOut:
    require_action_guard(request)
    existing = storage.get_action(action_id)
    if existing is None:
        raise HTTPException(status_code=404, detail="Azione non trovata")
    if existing["status"] != "pending":
        raise HTTPException(status_code=409, detail=f"Azione già {existing['status']}")
    updated = storage.resolve_action(action_id, "cancelled")
    if updated is None:
        raise HTTPException(status_code=409, detail="Azione già risolta")
    message = f"Azione #{action_id} annullata: {existing['summary']}"
    log.info(message)
    return ActionOut(ok=True, status="cancelled", log=message, action=_decorate_action(updated))


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
