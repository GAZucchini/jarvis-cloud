"""Launcher desktop nativo per J.A.R.V.I.S. (pywebview + uvicorn)."""

from __future__ import annotations

import inspect
import logging
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import uvicorn
import webview

from app.main import app
from app.paths import BASE_DIR, RESOURCE_DIR

HOST = "127.0.0.1"
PORT = 8000
URL = f"http://{HOST}:{PORT}"
HEALTH_URL = f"{URL}/api/health"
LOG_PATH = BASE_DIR / "data" / "jarvis.log"
ICON_PATH = RESOURCE_DIR / "static" / "favicon.ico"


def _setup_logging() -> logging.Logger:
    LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None:
        sys.stdout = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
    if sys.stderr is None:
        sys.stderr = open(LOG_PATH, "a", encoding="utf-8", buffering=1)

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)
    has_file = any(
        isinstance(h, logging.FileHandler) and Path(h.baseFilename).resolve() == LOG_PATH.resolve()
        for h in root_logger.handlers
    )
    if not has_file:
        handler = logging.FileHandler(LOG_PATH, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        root_logger.addHandler(handler)
    return logging.getLogger("jarvis.desktop")


def _wait_for_health(timeout: float = 15.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(HEALTH_URL, timeout=1.5) as resp:
                if resp.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, OSError):
            time.sleep(0.2)
    return False


def main() -> None:
    log = _setup_logging()
    log.info("Avvio J.A.R.V.I.S. desktop (BASE_DIR=%s)", BASE_DIR)

    config = uvicorn.Config(app, host=HOST, port=PORT, log_config=None)
    server = uvicorn.Server(config)

    server_thread = threading.Thread(target=server.run, name="jarvis-uvicorn", daemon=True)
    server_thread.start()

    try:
        if not _wait_for_health(timeout=15.0):
            log.error("Il server non ha risposto su %s entro 15s", HEALTH_URL)
            server.should_exit = True
            server_thread.join(timeout=3.0)
            sys.exit(1)

        log.info("Server pronto su %s, apertura finestra pywebview", URL)
        webview.create_window("J.A.R.V.I.S.", URL, width=1100, height=760)
        start_kwargs = {}
        if ICON_PATH.is_file() and "icon" in inspect.signature(webview.start).parameters:
            start_kwargs["icon"] = str(ICON_PATH)
        webview.start(**start_kwargs)
    except Exception:
        log.exception("Errore inatteso nell'app desktop")
        raise
    finally:
        log.info("Chiusura server uvicorn in corso...")
        server.should_exit = True
        server_thread.join(timeout=5.0)
        log.info("J.A.R.V.I.S. desktop terminato.")


if __name__ == "__main__":
    main()
