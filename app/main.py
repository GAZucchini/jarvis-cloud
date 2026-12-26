"""API locale di J.A.R.V.I.S. Chat, azioni in attesa, file statici."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import agent, storage, tools
from .paths import BASE_DIR, RESOURCE_DIR

ROOT = BASE_DIR
STATIC_DIR = RESOURCE_DIR / "static"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("jarvis")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    storage.init_db()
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


app = FastAPI(title="J.A.R.V.I.S.", version="0.1.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ModelSelectIn(BaseModel):
    id: str = Field(min_length=1, max_length=200)


class ChatOut(BaseModel):
    reply: str
    mode: str
    tool: str | None = None
    pending_action: dict | None = None


class ActionOut(BaseModel):
    ok: bool
    status: str
    log: str | None = None
    action: dict


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/api/health")
def health() -> dict:
    status = agent.llm_status()
    return {
        "ok": True,
        "mode": status["mode"],
        "provider": status["provider"],
        "model": status["model"],
        "google": tools.google_configured(),
        "selected": status.get("selected"),
        "label": status.get("label"),
        "group": status.get("group"),
    }


@app.get("/api/models")
def models() -> dict:
    return agent.list_models()


@app.put("/api/models/selected")
def select_model(body: ModelSelectIn) -> dict:
    try:
        return agent.select_model(body.id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/chat", response_model=ChatOut)
def chat(body: ChatIn) -> ChatOut:
    try:
        result = agent.handle(body.message)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return ChatOut(**result)


@app.get("/api/actions")
def actions(status: str = "pending") -> dict:
    try:
        items = storage.list_actions(status)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"actions": items}


@app.post("/api/actions/{action_id}/confirm", response_model=ActionOut)
def confirm_action(action_id: int) -> ActionOut:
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
    return ActionOut(ok=True, status="executed", log=message, action=updated)


@app.post("/api/actions/{action_id}/cancel", response_model=ActionOut)
def cancel_action(action_id: int) -> ActionOut:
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
    return ActionOut(ok=True, status="cancelled", log=message, action=updated)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8000)
