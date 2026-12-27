# Motore modelli locali e cloud Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Far scegliere a Jarvis un modello locale (Ollama o endpoint OpenAI-compatible) o cloud (Gemini, OpenAI, Anthropic, xAI, Mistral, DeepSeek, OpenRouter), con chiavi da `.env` o Impostazioni e risposte in streaming.

**Architecture:** Il ciclo agente resta in `app/agent.py` e non conosce il vendor. Registro, chiavi, catalogo e adattatori vivono in moduli separati. Gemini e Anthropic hanno adattatori nativi; tutti gli altri provider e i runtime locali usano `/chat/completions`. La UI attuale (`static/index.html`) guadagna selettore, Impostazioni e SSE. Aether non viene toccato.

**Tech Stack:** Python 3.11+, FastAPI, SQLite, `google-genai`, `urllib` per HTTP, pytest, UI statica esistente.

## Global Constraints

- Specifica di riferimento: `docs/superpowers/specs/2026-12-27-model-engine-design.md`
- Identificativi modello: `parser`, `ollama:<nome>`, `compat:<nome>`, `<provider>:<nome>`
- Default `selected_model`: `parser`
- Timeout probe catalogo: 1,5 s; completion/stream cloud: 60 s; locali: 120 s
- Probe Ollama: `GET {OLLAMA_HOST}/api/tags`; completion Ollama: `{OLLAMA_HOST}/v1/chat/completions`
- `OLLAMA_HOST` default: `http://127.0.0.1:11434`
- URL locali ammessi solo su `127.0.0.1`, `localhost`, `::1` e solo `http`/`https`
- Le API di lettura non restituiscono mai la chiave intera: `configured` + `hint` (ultimi 4 caratteri)
- Se la stessa chiave è in Impostazioni e `.env`, vince Impostazioni
- Nessun fallback automatico da LLM a parser o ad altro modello
- Fast-path di sola lettura resta attivo anche con LLM selezionato
- Azioni sensibili restano in coda fino a conferma umana
- Messaggi di errore in italiano, senza chiavi né body grezzi del provider
- Test automatici senza chiamate reali ai cloud
- Marker pytest `live_ollama` escluso di default; attivo solo con `OLLAMA_LIVE=1`
- Non modificare `agent-ui/`
- Non committare `.env`, `data/jarvis.db`, chiavi
- I commit di ogni task si eseguono solo se l’utente ha chiesto di committare; altrimenti saltare lo step Commit
- Comandi test su Windows: `.\venv\Scripts\python.exe -m pytest ...`

## File Structure

- Create: `app/providers.py` — registro provider
- Create: `app/settings_store.py` — chiavi, preferenze, maschera
- Create: `app/model_catalog.py` — listing, probe, selezione
- Create: `app/llm/__init__.py` — factory adattatori
- Create: `app/llm/base.py` — tipi e contratto
- Create: `app/llm/openai_compat.py` — OpenAI-compatible + Ollama
- Create: `app/llm/gemini.py` — adattatore Gemini
- Create: `app/llm/anthropic.py` — adattatore Anthropic
- Create: `app/http_client.py` — GET/POST JSON e SSE condivisi
- Modify: `app/storage.py` — crea tabelle `app_settings` e `provider_secrets` in `init_db`
- Modify: `app/agent.py` — modello selezionato, niente fallback LLM→parser, `handle_stream`
- Modify: `app/main.py` — `/api/models`, `/api/settings`, `/api/chat/stream`, health esteso
- Modify: `static/index.html` — selettore, badge, Impostazioni, stream
- Modify: `.env.example`, `README.md`, `pytest.ini`
- Create: `tests/test_settings_store.py`, `tests/test_providers.py`, `tests/test_model_catalog.py`, `tests/test_llm_openai_compat.py`, `tests/test_llm_native.py`, `tests/test_agent_models.py`, `tests/test_models_api.py`, `tests/test_chat_stream.py`, `tests/test_live_ollama.py`
- Modify: `tests/conftest.py`, `tests/test_agent_loop.py`

---

### Task 1: Deposito chiavi e preferenze

**Files:**
- Modify: `app/storage.py` (dentro `init_db`, dopo la tabella `chat_messages`)
- Create: `app/settings_store.py`
- Modify: `tests/conftest.py`
- Test: `tests/test_settings_store.py`

**Interfaces:**
- Consumes: `storage.connect()`, `storage.init_db()`, `storage.DB_PATH`
- Produces:
  - `settings_store.PLACEHOLDER_KEYS: set[str]`
  - `settings_store.clean_key(value: str) -> str`
  - `settings_store.get_secret(provider: str) -> str`
  - `settings_store.set_secret(provider: str, api_key: str) -> None`
  - `settings_store.delete_secret(provider: str) -> None`
  - `settings_store.secret_status(provider: str) -> dict` con chiavi `configured: bool`, `hint: str`, `source: str` (`ui` | `env` | ``)
  - `settings_store.get_setting(key: str, default: str = "") -> str`
  - `settings_store.set_setting(key: str, value: str) -> None`
  - `settings_store.selected_model() -> str`
  - `settings_store.set_selected_model(model_id: str) -> None`
  - `settings_store.migrate_selected_model() -> None`
  - `settings_store.mask_secret(value: str) -> str`

- [ ] **Step 1: Write the failing test**

Crea `tests/test_settings_store.py`:

```python
from __future__ import annotations

from app import settings_store


def test_ui_secret_wins_over_env(isolated_db, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "env-openai-key-1111")
    settings_store.set_secret("openai", "ui-openai-key-2222")
    assert settings_store.get_secret("openai") == "ui-openai-key-2222"
    status = settings_store.secret_status("openai")
    assert status == {"configured": True, "hint": "2222", "source": "ui"}


def test_env_secret_used_when_ui_empty(isolated_db, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "env-gemini-key-3333")
    status = settings_store.secret_status("gemini")
    assert settings_store.get_secret("gemini") == "env-gemini-key-3333"
    assert status["source"] == "env"
    assert status["hint"] == "3333"


def test_placeholder_env_is_ignored(isolated_db, monkeypatch):
    monkeypatch.setenv("XAI_API_KEY", "changeme")
    assert settings_store.get_secret("xai") == ""
    assert settings_store.secret_status("xai")["configured"] is False


def test_secret_status_never_returns_full_key(isolated_db):
    settings_store.set_secret("anthropic", "sk-ant-secret-value")
    status = settings_store.secret_status("anthropic")
    dumped = str(status)
    assert "sk-ant-secret-value" not in dumped
    assert status["hint"] == "alue"


def test_selected_model_defaults_to_parser_and_persists(isolated_db):
    assert settings_store.selected_model() == "parser"
    settings_store.set_selected_model("ollama:qwen3.5:4b")
    assert settings_store.selected_model() == "ollama:qwen3.5:4b"


def test_migrate_selects_single_env_cloud_key(isolated_db, monkeypatch):
    monkeypatch.setenv("MISTRAL_API_KEY", "mistral-key-4444")
    monkeypatch.setenv("MISTRAL_MODEL", "mistral-small-latest")
    settings_store.migrate_selected_model()
    assert settings_store.selected_model() == "mistral:mistral-small-latest"


def test_migrate_keeps_parser_when_multiple_keys(isolated_db, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key-aaaa")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key-bbbb")
    settings_store.migrate_selected_model()
    assert settings_store.selected_model() == "parser"
```

In `tests/conftest.py`, nella fixture `isolated_db`, azzera le chiavi d’ambiente e poi inizializza lo store:

```python
    for env_name in (
        "GEMINI_API_KEY",
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "XAI_API_KEY",
        "MISTRAL_API_KEY",
        "DEEPSEEK_API_KEY",
        "OPENROUTER_API_KEY",
        "LOCAL_LLM_API_KEY",
        "LOCAL_LLM_BASE_URL",
        "OLLAMA_HOST",
        "OPENAI_BASE_URL",
        "LLM_PROVIDER",
    ):
        monkeypatch.delenv(env_name, raising=False)
    storage.init_db()
    from app import settings_store
    settings_store.ensure_ready()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_settings_store.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'app.settings_store'`

- [ ] **Step 3: Write minimal implementation**

In `app/storage.py` `init_db`, aggiungi alle `executescript`:

```python
            CREATE TABLE IF NOT EXISTS app_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS provider_secrets (
                provider TEXT PRIMARY KEY,
                api_key TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
```

Crea `app/settings_store.py`:

```python
"""Chiavi API e preferenze locali. Le API pubbliche vedono solo la maschera."""

from __future__ import annotations

import os
from datetime import datetime

from . import storage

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

ENV_KEYS = {
    "gemini": "GEMINI_API_KEY",
    "openai": "OPENAI_API_KEY",
    "anthropic": "ANTHROPIC_API_KEY",
    "xai": "XAI_API_KEY",
    "mistral": "MISTRAL_API_KEY",
    "deepseek": "DEEPSEEK_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "compat": "LOCAL_LLM_API_KEY",
}

ENV_MODELS = {
    "gemini": ("GEMINI_MODEL", "gemini-helium"),
    "openai": ("OPENAI_MODEL", "gpt-4o-mini"),
    "anthropic": ("ANTHROPIC_MODEL", "claude-3-5-haiku-latest"),
    "xai": ("XAI_MODEL", "grok-3-mini"),
    "mistral": ("MISTRAL_MODEL", "mistral-small-latest"),
    "deepseek": ("DEEPSEEK_MODEL", "deepseek-chat"),
    "openrouter": ("OPENROUTER_MODEL", "openrouter/auto"),
}

CLOUD_PROVIDERS = (
    "gemini",
    "openai",
    "anthropic",
    "xai",
    "mistral",
    "deepseek",
    "openrouter",
)


def ensure_ready() -> None:
    storage.init_db()


def clean_key(value: str) -> str:
    key = (value or "").strip().strip('"').strip("'")
    if key.lower() in PLACEHOLDER_KEYS:
        return ""
    return key


def mask_secret(value: str) -> str:
    key = clean_key(value)
    if not key:
        return ""
    return key[-4:]


def _ui_secret(provider: str) -> str:
    with storage.connect() as conn:
        row = conn.execute(
            "SELECT api_key FROM provider_secrets WHERE provider = ?",
            (provider,),
        ).fetchone()
    return clean_key(row["api_key"]) if row else ""


def _env_secret(provider: str) -> str:
    env_name = ENV_KEYS.get(provider, "")
    if not env_name:
        return ""
    return clean_key(os.getenv(env_name, ""))


def get_secret(provider: str) -> str:
    return _ui_secret(provider) or _env_secret(provider)


def set_secret(provider: str, api_key: str) -> None:
    key = clean_key(api_key)
    if not key:
        raise ValueError("Chiave API vuota")
    now = datetime.now().isoformat(timespec="seconds")
    with storage.connect() as conn:
        conn.execute(
            """
            INSERT INTO provider_secrets (provider, api_key, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(provider) DO UPDATE SET api_key = excluded.api_key, updated_at = excluded.updated_at
            """,
            (provider, key, now),
        )


def delete_secret(provider: str) -> None:
    with storage.connect() as conn:
        conn.execute("DELETE FROM provider_secrets WHERE provider = ?", (provider,))


def secret_status(provider: str) -> dict:
    ui = _ui_secret(provider)
    env = _env_secret(provider)
    value = ui or env
    source = "ui" if ui else ("env" if env else "")
    return {"configured": bool(value), "hint": mask_secret(value), "source": source}


def get_setting(key: str, default: str = "") -> str:
    with storage.connect() as conn:
        row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    if row is None:
        return default
    return str(row["value"])


def set_setting(key: str, value: str) -> None:
    with storage.connect() as conn:
        conn.execute(
            """
            INSERT INTO app_settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )


def selected_model() -> str:
    return get_setting("selected_model", "parser") or "parser"


def set_selected_model(model_id: str) -> None:
    set_setting("selected_model", model_id)


def migrate_selected_model() -> None:
    if get_setting("selected_model"):
        return
    present = [name for name in CLOUD_PROVIDERS if get_secret(name)]
    if len(present) != 1:
        set_selected_model("parser")
        return
    provider = present[0]
    env_name, default = ENV_MODELS[provider]
    model = os.getenv(env_name, "").strip() or default
    set_selected_model(f"{provider}:{model}")
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_settings_store.py -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/storage.py app/settings_store.py tests/conftest.py tests/test_settings_store.py
git commit -m "feat: store model preferences and masked provider keys"
```

---

### Task 2: Registro provider

**Files:**
- Create: `app/providers.py`
- Test: `tests/test_providers.py`

**Interfaces:**
- Consumes: nothing
- Produces:
  - `providers.Provider` dataclass: `id, label, kind, default_base_url, env_key, env_model, default_model`
  - `providers.PROVIDERS: dict[str, Provider]`
  - `providers.get_provider(provider_id: str) -> Provider`
  - `providers.cloud_ids() -> tuple[str, ...]`
  - `providers.parse_model_id(model_id: str) -> tuple[str, str]` restituisce `(provider, model_name)`; `parser` → `("parser", "parser")`
  - `providers.format_model_id(provider: str, model_name: str) -> str`

- [ ] **Step 1: Write the failing test**

```python
from app import providers


def test_registry_contains_required_providers():
    ids = set(providers.PROVIDERS)
    assert ids == {
        "parser",
        "ollama",
        "compat",
        "gemini",
        "openai",
        "anthropic",
        "xai",
        "mistral",
        "deepseek",
        "openrouter",
    }


def test_parse_and_format_model_ids():
    assert providers.parse_model_id("parser") == ("parser", "parser")
    assert providers.parse_model_id("ollama:qwen3.5:4b") == ("ollama", "qwen3.5:4b")
    assert providers.parse_model_id("compat:local-model") == ("compat", "local-model")
    assert providers.parse_model_id("gemini:gemini-helium") == ("gemini", "gemini-helium")
    assert providers.format_model_id("openai", "gpt-4o-mini") == "openai:gpt-4o-mini"


def test_unknown_provider_raises():
    try:
        providers.get_provider("acme")
    except KeyError as exc:
        assert "acme" in str(exc)
    else:
        raise AssertionError("provider sconosciuto accettato")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_providers.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'app.providers'`

- [ ] **Step 3: Write minimal implementation**

```python
"""Registro fisso dei provider locali e cloud."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Provider:
    id: str
    label: str
    kind: str
    default_base_url: str
    env_key: str
    env_model: str
    default_model: str


PROVIDERS = {
    "parser": Provider("parser", "Parser locale", "parser", "", "", "", "parser"),
    "ollama": Provider("ollama", "Ollama", "local", "http://127.0.0.1:11434", "", "", ""),
    "compat": Provider("compat", "Locale OpenAI-compatible", "local", "", "LOCAL_LLM_API_KEY", "", ""),
    "gemini": Provider("gemini", "Google Gemini", "cloud", "", "GEMINI_API_KEY", "GEMINI_MODEL", "gemini-helium"),
    "openai": Provider("openai", "OpenAI", "cloud", "https://api.openai.com/v1", "OPENAI_API_KEY", "OPENAI_MODEL", "gpt-4o-mini"),
    "anthropic": Provider("anthropic", "Anthropic", "cloud", "https://api.anthropic.com", "ANTHROPIC_API_KEY", "ANTHROPIC_MODEL", "claude-3-5-haiku-latest"),
    "xai": Provider("xai", "xAI", "cloud", "https://api.x.ai/v1", "XAI_API_KEY", "XAI_MODEL", "grok-3-mini"),
    "mistral": Provider("mistral", "Mistral", "cloud", "https://api.mistral.ai/v1", "MISTRAL_API_KEY", "MISTRAL_MODEL", "mistral-small-latest"),
    "deepseek": Provider("deepseek", "DeepSeek", "cloud", "https://api.deepseek.com/v1", "DEEPSEEK_API_KEY", "DEEPSEEK_MODEL", "deepseek-chat"),
    "openrouter": Provider("openrouter", "OpenRouter", "cloud", "https://openrouter.ai/api/v1", "OPENROUTER_API_KEY", "OPENROUTER_MODEL", "openrouter/auto"),
}


def get_provider(provider_id: str) -> Provider:
    try:
        return PROVIDERS[provider_id]
    except KeyError as exc:
        raise KeyError(f"Provider sconosciuto: {provider_id}") from exc


def cloud_ids() -> tuple[str, ...]:
    return tuple(item.id for item in PROVIDERS.values() if item.kind == "cloud")


def parse_model_id(model_id: str) -> tuple[str, str]:
    value = (model_id or "").strip()
    if value == "parser":
        return "parser", "parser"
    if ":" not in value:
        raise ValueError(f"Identificativo modello non valido: {model_id}")
    provider, name = value.split(":", 1)
    if provider not in PROVIDERS or not name:
        raise ValueError(f"Identificativo modello non valido: {model_id}")
    return provider, name


def format_model_id(provider: str, model_name: str) -> str:
    if provider == "parser":
        return "parser"
    return f"{provider}:{model_name}"
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_providers.py -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/providers.py tests/test_providers.py
git commit -m "feat: add local and cloud provider registry"
```

---

### Task 3: Catalogo modelli

**Files:**
- Create: `app/http_client.py`
- Create: `app/model_catalog.py`
- Test: `tests/test_model_catalog.py`

**Interfaces:**
- Consumes: `providers.*`, `settings_store.*`
- Produces:
  - `http_client.get_json(url: str, headers: dict[str, str], timeout: float) -> dict | list`
  - `http_client.post_json(url: str, body: dict, headers: dict[str, str], timeout: float) -> dict`
  - `model_catalog.PROBE_TIMEOUT = 1.5`
  - `model_catalog.list_models() -> dict` con `selected` e `models`
  - `model_catalog.select_model(model_id: str) -> dict`
  - `model_catalog.resolve_selected() -> dict` con `id, provider, model, available, supports_tools, base_url, kind`
  - `model_catalog.ollama_host() -> str`
  - `model_catalog.local_llm_base_url() -> str`
  - `model_catalog.is_allowed_local_url(url: str) -> bool`

- [ ] **Step 1: Write the failing test**

```python
from app import model_catalog, settings_store


def test_parser_always_listed(isolated_db, monkeypatch):
    monkeypatch.setattr(model_catalog, "_probe_ollama_models", lambda: [])
    monkeypatch.setattr(model_catalog, "_probe_compat_models", lambda: [])
    payload = model_catalog.list_models()
    ids = [item["id"] for item in payload["models"]]
    assert payload["selected"] == "parser"
    assert ids[0] == "parser"
    assert payload["models"][0]["supports_tools"] is True


def test_ollama_models_appear_only_when_probe_succeeds(isolated_db, monkeypatch):
    monkeypatch.setattr(model_catalog, "_probe_ollama_models", lambda: ["qwen3.5:4b"])
    monkeypatch.setattr(model_catalog, "_probe_compat_models", lambda: [])
    ids = [item["id"] for item in model_catalog.list_models()["models"]]
    assert "ollama:qwen3.5:4b" in ids


def test_cloud_models_require_key(isolated_db, monkeypatch):
    monkeypatch.setattr(model_catalog, "_probe_ollama_models", lambda: [])
    monkeypatch.setattr(model_catalog, "_probe_compat_models", lambda: [])
    monkeypatch.setattr(model_catalog, "_list_cloud_models", lambda provider, key: ["gpt-4o-mini"])
    ids = [item["id"] for item in model_catalog.list_models()["models"]]
    assert "openai:gpt-4o-mini" not in ids
    settings_store.set_secret("openai", "openai-key-zzzz")
    ids = [item["id"] for item in model_catalog.list_models()["models"]]
    assert "openai:gpt-4o-mini" in ids


def test_selected_unavailable_model_stays_listed(isolated_db, monkeypatch):
    settings_store.set_selected_model("ollama:qwen3.5:4b")
    monkeypatch.setattr(model_catalog, "_probe_ollama_models", lambda: [])
    monkeypatch.setattr(model_catalog, "_probe_compat_models", lambda: [])
    payload = model_catalog.list_models()
    selected = next(item for item in payload["models"] if item["id"] == "ollama:qwen3.5:4b")
    assert payload["selected"] == "ollama:qwen3.5:4b"
    assert selected["available"] is False


def test_select_unknown_model_rejected(isolated_db, monkeypatch):
    monkeypatch.setattr(model_catalog, "_probe_ollama_models", lambda: [])
    monkeypatch.setattr(model_catalog, "_probe_compat_models", lambda: [])
    try:
        model_catalog.select_model("openai:does-not-exist")
    except ValueError:
        return
    raise AssertionError("modello sconosciuto accettato")


def test_local_url_must_be_loopback():
    assert model_catalog.is_allowed_local_url("http://127.0.0.1:11434") is True
    assert model_catalog.is_allowed_local_url("http://localhost:1234/v1") is True
    assert model_catalog.is_allowed_local_url("https://example.com/v1") is False
    assert model_catalog.is_allowed_local_url("file:///tmp") is False
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_model_catalog.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'app.model_catalog'`

- [ ] **Step 3: Write minimal implementation**

`app/http_client.py`:

```python
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


def get_json(url: str, headers: dict[str, str], timeout: float) -> Any:
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError("rete non disponibile") from exc
    return json.loads(raw) if raw else {}


def post_json(url: str, body: dict[str, Any], headers: dict[str, str], timeout: float) -> dict[str, Any]:
    data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError("rete non disponibile") from exc
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise RuntimeError("risposta LLM non valida")
    return parsed
```

Crea `app/model_catalog.py` con questa implementazione:

```python
from __future__ import annotations

import os
from urllib.parse import urlparse

from . import providers, settings_store
from .http_client import get_json

PROBE_TIMEOUT = 1.5
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def is_allowed_local_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in {"http", "https"} and (parsed.hostname or "") in LOCAL_HOSTS


def _with_scheme(value: str) -> str:
    text = (value or "").strip().rstrip("/")
    if text and "://" not in text:
        return "http://" + text
    return text


def ollama_host() -> str:
    raw = settings_store.get_setting("ollama_host") or os.getenv("OLLAMA_HOST", "") or "http://127.0.0.1:11434"
    host = _with_scheme(raw)
    if not is_allowed_local_url(host):
        raise ValueError("URL locale non consentito")
    return host


def local_llm_base_url() -> str:
    raw = settings_store.get_setting("local_llm_base_url") or os.getenv("LOCAL_LLM_BASE_URL", "")
    base = _with_scheme(raw)
    if base and not is_allowed_local_url(base):
        raise ValueError("URL locale non consentito")
    return base


def _probe_ollama_models() -> list[str]:
    try:
        payload = get_json(ollama_host() + "/api/tags", {}, PROBE_TIMEOUT)
    except Exception:
        return []
    names = []
    for item in (payload or {}).get("models") or []:
        name = str(item.get("name") or "").strip()
        if name:
            names.append(name)
    return names


def _probe_compat_models() -> list[str]:
    base = local_llm_base_url()
    if not base:
        return []
    headers = {}
    key = settings_store.get_secret("compat")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        payload = get_json(base.rstrip("/") + "/models", headers, PROBE_TIMEOUT)
    except Exception:
        return []
    names = []
    for item in (payload or {}).get("data") or []:
        name = str(item.get("id") or "").strip()
        if name:
            names.append(name)
    return names


def _configured_cloud_model(provider: str) -> str:
    spec = providers.get_provider(provider)
    return os.getenv(spec.env_model, "").strip() or spec.default_model


def _list_cloud_models(provider: str, key: str) -> list[str]:
    spec = providers.get_provider(provider)
    fallback = [_configured_cloud_model(provider)]
    try:
        if provider == "gemini":
            from google import genai
            client = genai.Client(api_key=key)
            names = []
            for item in client.models.list():
                name = str(getattr(item, "name", "") or "")
                if name.startswith("models/"):
                    name = name.split("/", 1)[1]
                if name:
                    names.append(name)
            return names or fallback
        if provider == "anthropic":
            payload = get_json(
                "https://api.anthropic.com/v1/models",
                {"x-api-key": key, "anthropic-version": "2023-06-01"},
                PROBE_TIMEOUT,
            )
            names = [str(item.get("id") or "") for item in (payload or {}).get("data") or [] if item.get("id")]
            return names or fallback
        base = spec.default_base_url
        if provider == "openai":
            base = os.getenv("OPENAI_BASE_URL", "").strip().rstrip("/") or base
        payload = get_json(base.rstrip("/") + "/models", {"Authorization": f"Bearer {key}"}, PROBE_TIMEOUT)
        names = [str(item.get("id") or "") for item in (payload or {}).get("data") or [] if item.get("id")]
        return names or fallback
    except Exception:
        return fallback


def _supports_tools(model_id: str, provider: str):
    if provider in {"parser"} or providers.get_provider(provider).kind == "cloud":
        stored = settings_store.get_setting(f"tools:{model_id}")
        if stored == "false":
            return False
        return True
    stored = settings_store.get_setting(f"tools:{model_id}")
    if stored == "true":
        return True
    if stored == "false":
        return False
    return "unknown"


def _entry(model_id: str, label: str, provider: str, available: bool) -> dict:
    group = "local" if provider in {"parser", "ollama", "compat"} else "cloud"
    return {
        "id": model_id,
        "label": label,
        "provider": provider,
        "group": group,
        "available": available,
        "supports_tools": _supports_tools(model_id, provider),
    }


def list_models() -> dict:
    settings_store.migrate_selected_model()
    selected = settings_store.selected_model()
    models = [_entry("parser", "Parser locale", "parser", True)]
    for name in _probe_ollama_models():
        models.append(_entry(f"ollama:{name}", f"Ollama · {name}", "ollama", True))
    for name in _probe_compat_models():
        models.append(_entry(f"compat:{name}", f"Locale · {name}", "compat", True))
    for provider in providers.cloud_ids():
        key = settings_store.get_secret(provider)
        if not key:
            continue
        label = providers.get_provider(provider).label
        for name in _list_cloud_models(provider, key):
            models.append(_entry(f"{provider}:{name}", f"{label} · {name}", provider, True))
    ids = {item["id"] for item in models}
    if selected not in ids:
        try:
            provider, name = providers.parse_model_id(selected)
        except ValueError:
            provider, name = "parser", "parser"
            selected = "parser"
            settings_store.set_selected_model("parser")
        else:
            prefix = {"ollama": "Ollama", "compat": "Locale"}.get(provider, providers.get_provider(provider).label)
            label = "Parser locale" if provider == "parser" else f"{prefix} · {name}"
            models.append(_entry(selected, label, provider, False))
    return {"selected": selected, "models": models}


def select_model(model_id: str) -> dict:
    catalog = list_models()
    allowed = {item["id"] for item in catalog["models"]}
    allowed.add("parser")
    allowed.add(settings_store.selected_model())
    if model_id not in allowed:
        raise ValueError("Modello sconosciuto")
    settings_store.set_selected_model(model_id)
    return list_models()


def resolve_selected() -> dict:
    catalog = list_models()
    selected = catalog["selected"]
    entry = next(item for item in catalog["models"] if item["id"] == selected)
    provider, name = providers.parse_model_id(selected)
    spec = providers.get_provider(provider)
    base_url = spec.default_base_url
    if provider == "ollama":
        base_url = ollama_host().rstrip("/") + "/v1"
    elif provider == "compat":
        base_url = local_llm_base_url()
    elif provider == "openai":
        base_url = os.getenv("OPENAI_BASE_URL", "").strip().rstrip("/") or base_url
    return {
        "id": selected,
        "provider": provider,
        "model": name,
        "available": entry["available"],
        "supports_tools": entry["supports_tools"],
        "base_url": base_url,
        "kind": spec.kind,
    }
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_model_catalog.py tests/test_settings_store.py tests/test_providers.py -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/http_client.py app/model_catalog.py tests/test_model_catalog.py
git commit -m "feat: list local and cloud models from probes and keys"
```

---

### Task 4: Adattatore OpenAI-compatible

**Files:**
- Create: `app/llm/__init__.py`
- Create: `app/llm/base.py`
- Create: `app/llm/openai_compat.py`
- Test: `tests/test_llm_openai_compat.py`

**Interfaces:**
- Consumes: `http_client.post_json`, `tools.tool_specs` non serve qui: i tool arrivano in `LLMRequest.tools`
- Produces:
  - `llm.base.LLMRequest(model, messages, tools, timeout, api_key, base_url)`
  - `llm.base.LLMResult(text: str, tool_calls: list[dict])`
  - `llm.base.ToolsUnsupportedError(RuntimeError)`
  - `llm.openai_compat.complete(request: LLMRequest) -> LLMResult`
  - `llm.openai_compat.stream(request: LLMRequest) -> Iterator[dict]`
  - `llm.openai_compat.openai_tools(specs: list[dict] | None) -> list[dict]`
  - `llm.get_adapter(provider: str)` → modulo con `complete` e `stream`

- [ ] **Step 1: Write the failing test**

```python
from app.llm import openai_compat
from app.llm.base import LLMRequest


def test_complete_reads_text_and_tool_calls(monkeypatch):
    def fake_post(url, body, headers, timeout):
        assert url == "https://api.openai.com/v1/chat/completions"
        assert body["model"] == "gpt-4o-mini"
        assert body["tools"][0]["function"]["name"] == "list_notes"
        return {
            "choices": [
                {
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "function": {"name": "list_notes", "arguments": "{}"},
                            }
                        ],
                    }
                }
            ]
        }

    monkeypatch.setattr(openai_compat, "post_json", fake_post)
    result = openai_compat.complete(
        LLMRequest(
            model="gpt-4o-mini",
            messages=[{"role": "user", "content": "Mostra le note"}],
            tools=[{"name": "list_notes", "description": "Elenca", "parameters": {"type": "object", "properties": {}}}],
            timeout=60,
            api_key="k",
            base_url="https://api.openai.com/v1",
        )
    )
    assert result.tool_calls == [{"id": "call_1", "name": "list_notes", "arguments": {}}]


def test_complete_without_tools_omits_tool_fields(monkeypatch):
    seen = {}

    def fake_post(url, body, headers, timeout):
        seen["body"] = body
        return {"choices": [{"message": {"content": "Ciao"}}]}

    monkeypatch.setattr(openai_compat, "post_json", fake_post)
    result = openai_compat.complete(
        LLMRequest("qwen3.5:4b", [{"role": "user", "content": "Ciao"}], None, 120, "ollama", "http://127.0.0.1:11434/v1")
    )
    assert "tools" not in seen["body"]
    assert result.text == "Ciao"
    assert result.tool_calls == []


def test_tools_unsupported_raises(monkeypatch):
    def fake_post(url, body, headers, timeout):
        raise RuntimeError("HTTP 400 does not support tools")

    monkeypatch.setattr(openai_compat, "post_json", fake_post)
    try:
        openai_compat.complete(
            LLMRequest("tiny", [{"role": "user", "content": "Ciao"}], [{"name": "list_notes", "description": "", "parameters": {}}], 60, "k", "http://127.0.0.1:11434/v1")
        )
    except openai_compat.ToolsUnsupportedError:
        return
    raise AssertionError("doveva segnalare tool non supportati")


def test_stream_yields_text_deltas(monkeypatch):
    def fake_stream(url, body, headers, timeout):
        yield {"choices": [{"delta": {"content": "Ciao"}}]}
        yield {"choices": [{"delta": {"content": " Jarvis"}}]}

    monkeypatch.setattr(openai_compat, "iter_sse_json", fake_stream)
    events = list(
        openai_compat.stream(
            LLMRequest("gpt-4o-mini", [{"role": "user", "content": "Ciao"}], None, 60, "k", "https://api.openai.com/v1")
        )
    )
    assert events == [
        {"type": "delta", "text": "Ciao"},
        {"type": "delta", "text": " Jarvis"},
    ]


def test_stream_yields_tool_calls_at_end(monkeypatch):
    def fake_stream(url, body, headers, timeout):
        yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_9", "function": {"name": "list_notes", "arguments": ""}}]}}]}
        yield {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": "{}"}}]}}]}

    monkeypatch.setattr(openai_compat, "iter_sse_json", fake_stream)
    events = list(
        openai_compat.stream(
            LLMRequest("gpt-4o-mini", [{"role": "user", "content": "Note"}], [{"name": "list_notes", "description": "", "parameters": {"type": "object", "properties": {}}}], 60, "k", "https://api.openai.com/v1")
        )
    )
    assert events[-1] == {"type": "tool_calls", "calls": [{"id": "call_9", "name": "list_notes", "arguments": {}}]}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_llm_openai_compat.py -v`

Expected: FAIL with `ModuleNotFoundError: No module named 'app.llm'`

- [ ] **Step 3: Write minimal implementation**

`app/llm/base.py`:

```python
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


class ToolsUnsupportedError(RuntimeError):
    """Il modello o il runtime ha rifiutato il function calling."""


@dataclass
class LLMRequest:
    model: str
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]] | None
    timeout: float
    api_key: str
    base_url: str


@dataclass
class LLMResult:
    text: str
    tool_calls: list[dict[str, Any]]
```

`app/http_client.py` aggiungi `iter_sse_json(url, body, headers, timeout)` che fa POST, legge linee `data:`, salta `[DONE]`, `yield json.loads(...)`.

`app/llm/openai_compat.py`:
- system prompt uguale a `agent._system_prompt()` spostato in `app/llm/prompt.py` come `SYSTEM_PROMPT` per non creare import circolari. Crea `app/llm/prompt.py` con il testo attuale.
- `complete` POST `{base}/chat/completions`
- se `tools` è lista, aggiungi `tools` e `tool_choice=auto`
- Authorization Bearer solo se `api_key` non vuota
- se errore contiene `tool` e (`support` o `unsupported` o `function`), raise `ToolsUnsupportedError`
- `stream` invia `"stream": true` e accumula `delta.tool_calls`; a fine stream, se ci sono call, yield `{"type":"tool_calls","calls":[...]}`; i `delta.content` diventano `{"type":"delta","text":...}`

`app/llm/__init__.py`:

```python
from . import anthropic, gemini, openai_compat

def get_adapter(provider: str):
    if provider == "gemini":
        return gemini
    if provider == "anthropic":
        return anthropic
    return openai_compat
```

In questo task `gemini.py` e `anthropic.py` possono essere stub che raise `RuntimeError("adapter non pronto")` solo se i test nativi non girano ancora. Meglio crearli nel Task 5 e in `__init__.py` importarli solo dopo. Per questo task:

```python
def get_adapter(provider: str):
    from . import openai_compat
    if provider in {"gemini", "anthropic"}:
        raise RuntimeError(f"Adattatore {provider} non ancora collegato")
    return openai_compat
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_llm_openai_compat.py -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/http_client.py app/llm tests/test_llm_openai_compat.py
git commit -m "feat: add OpenAI-compatible complete and stream adapter"
```

---

### Task 5: Adattatori Gemini e Anthropic

**Files:**
- Create: `app/llm/gemini.py`
- Create: `app/llm/anthropic.py`
- Modify: `app/llm/__init__.py`
- Test: `tests/test_llm_native.py`

**Interfaces:**
- Consumes: `LLMRequest`, `LLMResult`, `ToolsUnsupportedError`, `SYSTEM_PROMPT`, conversioni transcript già in `agent._gemini_input` e `agent._anthropic_messages`
- Produces:
  - `gemini.complete(request) -> LLMResult`
  - `gemini.stream(request) -> Iterator[dict]`
  - `anthropic.complete(request) -> LLMResult`
  - `anthropic.stream(request) -> Iterator[dict]`
  - `llm.get_adapter("gemini")` e `llm.get_adapter("anthropic")` restituiscono quei moduli

Sposta da `app/agent.py` a `app/llm/gemini.py`: `_gemini_client_cache`, `_is_transient_gemini_error`, `_get_gemini_client`, `_gemini_input`, `_create_gemini_interaction`, logica di `_decide_gemini`. Timeout client: 60 s. Mantieni retry 503.

Sposta da `app/agent.py` a `app/llm/anthropic.py`: `_anthropic_messages` e `_decide_anthropic`. URL `https://api.anthropic.com/v1/messages`, `max_tokens` 800.

Streaming:
- Anthropic: POST con `"stream": true`, parse SSE `content_block_delta` / `content_block_start` (`tool_use`)
- Gemini: se lo SDK espone stream sulle interactions, usarlo; altrimenti `complete` e poi yield di un solo `delta` o `tool_calls`. Il test deve coprire questo fallback: `complete` mockato, `stream` emette gli stessi eventi.

- [ ] **Step 1: Write the failing test**

```python
from app.llm import anthropic, gemini
from app.llm.base import LLMRequest, LLMResult


def test_anthropic_complete_reads_tool_use(monkeypatch):
    def fake_post(url, body, headers, timeout):
        assert url.endswith("/v1/messages")
        assert headers["x-api-key"] == "ak"
        return {"content": [{"type": "tool_use", "id": "t1", "name": "list_notes", "input": {}}]}

    monkeypatch.setattr(anthropic, "post_json", fake_post)
    result = anthropic.complete(
        LLMRequest("claude-3-5-haiku-latest", [{"role": "user", "content": "Note"}], [{"name": "list_notes", "description": "", "parameters": {"type": "object", "properties": {}}}], 60, "ak", "https://api.anthropic.com")
    )
    assert result.tool_calls[0]["name"] == "list_notes"


def test_gemini_complete_uses_injected_client(monkeypatch):
    class Step:
        type = "function_call"
        id = "g1"
        name = "list_reminders"
        arguments = {}

    class Interaction:
        steps = [Step()]
        output_text = ""

    monkeypatch.setattr(gemini, "_create_gemini_interaction", lambda *args, **kwargs: Interaction())
    monkeypatch.setattr(gemini, "_get_gemini_client", lambda api_key: object())
    result = gemini.complete(
        LLMRequest("gemini-helium", [{"role": "user", "content": "Promemoria"}], [{"name": "list_reminders", "description": "", "parameters": {"type": "object", "properties": {}}}], 60, "gk", "")
    )
    assert result.tool_calls[0]["name"] == "list_reminders"


def test_gemini_stream_falls_back_to_complete(monkeypatch):
    monkeypatch.setattr(gemini, "complete", lambda request: LLMResult("Ciao", []))
    events = list(gemini.stream(LLMRequest("gemini-helium", [{"role": "user", "content": "Ciao"}], None, 60, "gk", "")))
    assert events == [{"type": "delta", "text": "Ciao"}]
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_llm_native.py -v`

Expected: FAIL because `app.llm.gemini` / `app.llm.anthropic` missing or stub

- [ ] **Step 3: Write minimal implementation**

Implementa i due moduli spostando il codice attuale, adattato a `LLMRequest`/`LLMResult`. Aggiorna `get_adapter` per importare i moduli veri. Se `request.tools` è `None`, non inviare tool.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_llm_native.py tests/test_llm_openai_compat.py -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/llm tests/test_llm_native.py
git commit -m "feat: add native Gemini and Anthropic adapters"
```

---

### Task 6: Ciclo agente sul modello selezionato

**Files:**
- Modify: `app/agent.py`
- Modify: `tests/test_agent_loop.py`
- Test: `tests/test_agent_models.py`

**Interfaces:**
- Consumes: `model_catalog.resolve_selected()`, `settings_store`, `llm.get_adapter`, `ToolsUnsupportedError`
- Produces:
  - `agent.llm_status() -> dict` con `mode, provider, model, selected, available, supports_tools`
  - `agent.handle(message: str) -> dict` invariato nelle chiavi `reply, mode, tool, pending_action`, più `model`
  - `agent.handle_stream(message: str) -> Iterator[dict]` eventi `status|delta|pending_action|error|done`
  - `agent.cloud_decide(message, transcript=None) -> tuple[list, str]` usa il modello selezionato

Regole:
- Se selected è `parser`, comportamento locale attuale
- Fast-path invariato
- Se LLM non disponibile o adapter fallisce: `reply` di errore italiano, `mode="llm"`, nessun parser
- Se `ToolsUnsupportedError`: un retry senza tool, `settings_store.set_setting(f"tools:{id}", "false")`
- `handle_stream` salva user message, emette eventi, salva assistant a fine turno; su errore salva testo parziale + riga errore
- `_run_llm_loop` per `handle` usa `complete`; `handle_stream` usa `stream`

- [ ] **Step 1: Write the failing test**

Aggiorna `tests/test_agent_loop.py::test_llm_error_falls_back_to_local_parser` in:

```python
def test_llm_error_does_not_fall_back_to_local_parser(isolated_db, monkeypatch):
    _enable_llm(monkeypatch)

    def boom(message, transcript=None):
        raise RuntimeError("429 Too Many Requests")

    monkeypatch.setattr(agent, "cloud_decide", boom)

    result = agent.handle("Riassumi le email")

    assert result["mode"] == "llm"
    assert "non raggiungibile" in result["reply"].lower()
    assert result["tool"] is None
```

Crea `tests/test_agent_models.py`:

```python
from app import agent, settings_store
from app.llm.base import LLMResult, ToolsUnsupportedError


def test_selected_ollama_complete_is_used(isolated_db, monkeypatch):
    settings_store.set_selected_model("ollama:qwen3.5:4b")
    monkeypatch.setattr(
        agent,
        "resolve_selected",
        lambda: {
            "id": "ollama:qwen3.5:4b",
            "provider": "ollama",
            "model": "qwen3.5:4b",
            "available": True,
            "supports_tools": True,
            "base_url": "http://127.0.0.1:11434/v1",
            "kind": "local",
        },
    )

    class Fake:
        def complete(self, request):
            assert request.model == "qwen3.5:4b"
            return LLMResult("Ciao dal modello locale.", [])

        def stream(self, request):
            yield {"type": "delta", "text": "Ciao dal modello locale."}

    monkeypatch.setattr(agent, "get_adapter", lambda provider: Fake())
    result = agent.handle("Come stai?")
    assert result["mode"] == "llm"
    assert result["model"] == "ollama:qwen3.5:4b"
    assert result["reply"] == "Ciao dal modello locale."


def test_unavailable_model_returns_error(isolated_db, monkeypatch):
    settings_store.set_selected_model("ollama:qwen3.5:4b")
    monkeypatch.setattr(
        agent,
        "resolve_selected",
        lambda: {
            "id": "ollama:qwen3.5:4b",
            "provider": "ollama",
            "model": "qwen3.5:4b",
            "available": False,
            "supports_tools": "unknown",
            "base_url": "http://127.0.0.1:11434/v1",
            "kind": "local",
        },
    )
    result = agent.handle("Come stai?")
    assert result["mode"] == "llm"
    assert "non disponibile" in result["reply"].lower()
    assert settings_store.selected_model() == "ollama:qwen3.5:4b"


def test_tools_unsupported_retries_without_tools(isolated_db, monkeypatch):
    settings_store.set_selected_model("ollama:tiny")
    monkeypatch.setattr(
        agent,
        "resolve_selected",
        lambda: {
            "id": "ollama:tiny",
            "provider": "ollama",
            "model": "tiny",
            "available": True,
            "supports_tools": True,
            "base_url": "http://127.0.0.1:11434/v1",
            "kind": "local",
        },
    )
    calls = {"n": 0}

    class Fake:
        def complete(self, request):
            calls["n"] += 1
            if request.tools is not None:
                raise ToolsUnsupportedError("no tools")
            return LLMResult("Solo chat.", [])

        def stream(self, request):
            yield {"type": "delta", "text": "Solo chat."}

    monkeypatch.setattr(agent, "get_adapter", lambda provider: Fake())
    result = agent.handle("Come stai?")
    assert calls["n"] == 2
    assert result["reply"] == "Solo chat."
    assert settings_store.get_setting("tools:ollama:tiny") == "false"


def test_stream_emits_deltas(isolated_db, monkeypatch):
    settings_store.set_selected_model("openai:gpt-4o-mini")
    monkeypatch.setattr(
        agent,
        "resolve_selected",
        lambda: {
            "id": "openai:gpt-4o-mini",
            "provider": "openai",
            "model": "gpt-4o-mini",
            "available": True,
            "supports_tools": True,
            "base_url": "https://api.openai.com/v1",
            "kind": "cloud",
        },
    )
    monkeypatch.setattr(agent.settings_store, "get_secret", lambda provider: "k")

    class Fake:
        def complete(self, request):
            return LLMResult("Ciao", [])

        def stream(self, request):
            yield {"type": "delta", "text": "Ci"}
            yield {"type": "delta", "text": "ao"}

    monkeypatch.setattr(agent, "get_adapter", lambda provider: Fake())
    events = list(agent.handle_stream("Come stai?"))
    texts = [item["text"] for item in events if item["event"] == "delta"]
    assert "".join(texts) == "Ciao"
    assert events[-1]["event"] == "done"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_agent_models.py tests/test_agent_loop.py::test_llm_error_does_not_fall_back_to_local_parser -v`

Expected: FAIL, `handle_stream` mancante e/o fallback ancora attivo

- [ ] **Step 3: Write minimal implementation**

In `agent.py`:
- importa `settings_store`, `model_catalog`, `get_adapter`, `LLMRequest`, `ToolsUnsupportedError`
- `resolve_selected = model_catalog.resolve_selected` a livello modulo per i monkeypatch
- `llm_status` legge `resolve_selected()`
- `_handle_turn`: se parser, percorso attuale; se fast-path, invariato; altrimenti `_run_llm_loop` senza try/fallback. Eccezioni → reply `Modello non raggiungibile ({provider} · {model}).`
- `cloud_decide` costruisce `LLMRequest` con messaggi OpenAI-style già prodotti da `_openai_messages` senza il system, oppure passa transcript grezzo e lascia all’adapter. Scegli: gli adapter ricevono transcript Jarvis (`user/assistant/tool`) e aggiungono loro il system prompt. Aggiorna openai_compat, gemini e anthropic perché accettino quel transcript. I test del Task 4 usano già `messages=[{"role":"user",...}]`, quindi gli adapter devono accettare sia transcript semplice sia tool transcript.
- timeout 60 cloud / 120 local
- `handle_stream` è un generatore; `handle` resta sincrono e per i test esistenti continua a funzionare se `cloud_decide` è monkeypatchato. Quando `cloud_decide` non è monkeypatchato, usa gli adapter.

I test loop attuali monkeypatchano `llm_status` e `cloud_decide`. Mantieni quella cucitura: se `cloud_decide` è la funzione originale, usa gli adapter; i test esistenti continuano a sostituirla.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_agent_models.py tests/test_agent_loop.py tests/test_chat_history_api.py -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/agent.py app/llm tests/test_agent_loop.py tests/test_agent_models.py
git commit -m "feat: run the agent on the selected local or cloud model"
```

---

### Task 7: API modelli, impostazioni e health

**Files:**
- Modify: `app/main.py`
- Test: `tests/test_models_api.py`

**Interfaces:**
- Consumes: `model_catalog.list_models`, `select_model`, `settings_store.*`, `agent.llm_status`
- Produces: endpoint HTTP descritti sotto

- [ ] **Step 1: Write the failing test**

```python
from fastapi.testclient import TestClient

from app import settings_store
from app.main import app


def test_models_and_settings_hide_secrets(isolated_db, monkeypatch):
    from app import model_catalog

    monkeypatch.setattr(model_catalog, "_probe_ollama_models", lambda: ["qwen3.5:4b"])
    monkeypatch.setattr(model_catalog, "_probe_compat_models", lambda: [])
    settings_store.set_secret("openai", "sk-live-secret-9999")
    client = TestClient(app)

    models = client.get("/api/models")
    assert models.status_code == 200
    ids = [item["id"] for item in models.json()["models"]]
    assert "parser" in ids
    assert "ollama:qwen3.5:4b" in ids

    settings = client.get("/api/settings")
    assert settings.status_code == 200
    body = settings.json()
    dumped = str(body)
    assert "sk-live-secret-9999" not in dumped
    openai = next(item for item in body["providers"] if item["id"] == "openai")
    assert openai["configured"] is True
    assert openai["hint"] == "9999"

    saved = client.put("/api/settings/providers/xai", json={"api_key": "xai-key-abcd"})
    assert saved.status_code == 200
    assert "xai-key-abcd" not in str(saved.json())

    selected = client.put("/api/models/selected", json={"id": "parser"})
    assert selected.status_code == 200
    assert selected.json()["selected"] == "parser"

    health = client.get("/api/health")
    assert health.json()["model"] == "parser"
    assert "available" in health.json()
    assert "supports_tools" in health.json()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_models_api.py -v`

Expected: FAIL with 404 on `/api/models`

- [ ] **Step 3: Write minimal implementation**

In `app/main.py` lifespan chiama `settings_store.ensure_ready()` e `settings_store.migrate_selected_model()`.

Aggiungi:
- `GET /api/models` → `model_catalog.list_models()`
- `PUT /api/models/selected` body `{id}` → `select_model`; `ValueError` → 400
- `GET /api/settings` → selected, ollama_host, local_llm_base_url, providers[] con id, label, kind, configured, hint, source. Per `compat` includi anche hint della chiave locale.
- `PUT /api/settings/providers/{provider}`:
  - cloud: `{api_key}` obbligatorio
  - ollama: `{host}`
  - compat: `{base_url, api_key?}`
- `DELETE /api/settings/providers/{provider}` cancella secret UI e, per ollama/compat, l’override host/url
- `GET /api/health` aggiunge `model` (id selezionato), `supports_tools`, `available` da `llm_status`

`ChatOut` aggiunge `model: str | None = None`.

- [ ] **Step 4: Run test to verify it passes**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_models_api.py tests/test_chat_history_api.py -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/main.py tests/test_models_api.py
git commit -m "feat: expose model catalog and masked provider settings"
```

---

### Task 8: Chat SSE

**Files:**
- Modify: `app/main.py`
- Test: `tests/test_chat_stream.py`

**Interfaces:**
- Consumes: `agent.handle_stream`
- Produces: `POST /api/chat/stream` `text/event-stream`

Formato SSE:

```
event: delta
data: {"text":"Ciao"}

```

- [ ] **Step 1: Write the failing test**

```python
from fastapi.testclient import TestClient

from app.main import app


def test_chat_stream_concatenates_deltas(isolated_db, monkeypatch):
    from app import agent

    def fake_stream(message):
        yield {"event": "status", "data": {"phase": "streaming", "tool": None}}
        yield {"event": "delta", "data": {"text": "Ciao"}}
        yield {"event": "delta", "data": {"text": " Jarvis"}}
        yield {"event": "done", "data": {"mode": "llm", "model": "parser", "tool": None, "supports_tools": True}}

    monkeypatch.setattr(agent, "handle_stream", fake_stream)
    client = TestClient(app)
    response = client.post("/api/chat/stream", json={"message": "Ciao"})
    assert response.status_code == 200
    assert "text/event-stream" in response.headers["content-type"]
    body = response.text
    assert "event: delta" in body
    assert "Ciao" in body
    assert " Jarvis" in body
    assert "event: done" in body
```

- [ ] **Step 2: Run test to verify it fails**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_chat_stream.py -v`

Expected: FAIL 404

- [ ] **Step 3: Write minimal implementation**

```python
from fastapi.responses import StreamingResponse
import json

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
```

- [ ] **Step 4: Run test to verify it passes**

Run: `.\venv\Scripts\python.exe -m pytest tests/test_chat_stream.py tests/test_agent_models.py -v`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add app/main.py tests/test_chat_stream.py
git commit -m "feat: stream chat replies over server-sent events"
```

---

### Task 9: UI selettore, Impostazioni e stream

**Files:**
- Modify: `static/index.html`

**Interfaces:**
- Consumes: `GET /api/models`, `PUT /api/models/selected`, `GET /api/settings`, `PUT/DELETE /api/settings/providers/{id}`, `POST /api/chat/stream`, `GET /api/health`
- Produces: UI usabile senza Aether

- [ ] **Step 1: Update the header and settings panel**

Nell’header, dopo il badge `#mode`, aggiungi:

```html
      <div class="header-actions">
        <select id="modelSelect" aria-label="Modello"></select>
        <button type="button" id="settingsBtn">Impostazioni</button>
      </div>
```

Prima di `</body>` aggiungi un dialog:

```html
  <dialog id="settingsDialog">
    <form method="dialog" id="settingsForm">
      <h2>Impostazioni modelli</h2>
      <div id="settingsProviders"></div>
      <label>Host Ollama <input id="ollamaHost" type="text"></label>
      <label>URL locale OpenAI-compatible <input id="localBaseUrl" type="text"></label>
      <div class="actions">
        <button type="submit" value="save">Salva host locali</button>
        <button type="submit" value="close">Chiudi</button>
      </div>
    </form>
  </dialog>
```

CSS minimo: `select` e `#settingsBtn` allineati al tema scuro/oro già presente. Il dialog usa `--bg-raise` e `--line`.

- [ ] **Step 2: Replace chat submit with SSE**

Sostituisci `loadHealth` e il submit:

```javascript
    const modelSelect = document.getElementById("modelSelect");
    const settingsBtn = document.getElementById("settingsBtn");
    const settingsDialog = document.getElementById("settingsDialog");

    function badgeText(model) {
      if (!model) return "Parser locale";
      if (model.id === "parser") return "Parser locale";
      const tools = model.supports_tools === false ? "solo chat" : (model.supports_tools === "unknown" ? "tool da verificare" : "tool");
      const availability = model.available === false ? " · non disponibile" : "";
      return model.label + " · " + tools + availability;
    }

    async function loadModels() {
      const response = await fetch("/api/models");
      const data = await response.json();
      modelSelect.innerHTML = "";
      (data.models || []).forEach((item) => {
        const option = document.createElement("option");
        option.value = item.id;
        option.textContent = item.label + (item.available === false ? " (non disponibile)" : "");
        modelSelect.appendChild(option);
      });
      modelSelect.value = data.selected;
      const current = (data.models || []).find((item) => item.id === data.selected);
      modeEl.textContent = badgeText(current);
    }

    modelSelect.addEventListener("change", async () => {
      await fetch("/api/models/selected", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ id: modelSelect.value })
      });
      await loadModels();
    });
```

Submit: `fetch("/api/chat/stream")`, leggi `response.body.getReader()`, split su `\n\n`, parse `event:` e `data:`. Crea una bolla assistant vuota al primo `delta` e appendi il testo. Su `pending_action` chiama `addCard`. Su `error` appendi il messaggio. Non chiamare più `/api/chat` dalla UI.

- [ ] **Step 3: Settings save/delete**

`GET /api/settings` riempie una riga per provider cloud: label, stato `configurata · hint` oppure `mancante`, input password, Salva (`PUT` con `api_key`), Rimuovi (`DELETE`). Host Ollama e URL locale si salvano con `PUT /api/settings/providers/ollama` e `/compat`. Dopo ogni salvataggio: `loadModels()`.

- [ ] **Step 4: Manual check**

Run: `.\venv\Scripts\python.exe -m uvicorn app.main:app --reload`

Apri `http://127.0.0.1:8000`. Verifica:
- parser selezionabile
- con Ollama acceso, `Ollama · qwen3.5:4b` compare
- Impostazioni non mostrano chiavi intere
- un messaggio parser (`Mostra le note`) funziona
- Conferma/Annulla restano sulle azioni sensibili

- [ ] **Step 5: Commit**

```bash
git add static/index.html
git commit -m "feat: add model picker, settings, and streaming chat UI"
```

---

### Task 10: Documentazione, env e prova live Ollama

**Files:**
- Modify: `.env.example`
- Modify: `README.md`
- Modify: `pytest.ini`
- Modify: `tests/conftest.py`
- Create: `tests/test_live_ollama.py`

**Interfaces:**
- Consumes: catalogo e adapter Ollama
- Produces: docs allineate e marker live

- [ ] **Step 1: Write the live test and default exclusion**

`pytest.ini`:

```ini
[pytest]
testpaths = tests
pythonpath = .
markers =
    live_ollama: optional live completion against a running Ollama
addopts = -m "not live_ollama"
```

`tests/test_live_ollama.py`:

```python
import os
import urllib.request

import pytest

from app.llm.base import LLMRequest
from app.llm import openai_compat


def _ollama_models() -> list[str]:
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=1.5) as response:
            payload = response.read().decode("utf-8")
    except Exception:
        return []
    import json
    data = json.loads(payload)
    return [item.get("name") for item in data.get("models") or [] if item.get("name")]


@pytest.mark.live_ollama
def test_live_ollama_short_completion():
    if os.getenv("OLLAMA_LIVE") != "1":
        pytest.skip("OLLAMA_LIVE non attivo")
    names = _ollama_models()
    if not names:
        pytest.skip("Ollama non raggiungibile")
    model = "qwen3.5:4b" if "qwen3.5:4b" in names else names[0]
    result = openai_compat.complete(
        LLMRequest(
            model=model,
            messages=[{"role": "user", "content": "Rispondi solo con la parola pong."}],
            tools=None,
            timeout=120,
            api_key="ollama",
            base_url="http://127.0.0.1:11434/v1",
        )
    )
    assert result.text.strip()
```

- [ ] **Step 2: Run default suite and optional live test**

Run: `.\venv\Scripts\python.exe -m pytest -q`

Expected: PASS, live test deselezionato

Run: `$env:OLLAMA_LIVE=1; .\venv\Scripts\python.exe -m pytest tests/test_live_ollama.py -m live_ollama -v`

Expected: PASS se Ollama è acceso, altrimenti SKIP

- [ ] **Step 3: Update `.env.example` and README**

`.env.example` deve elencare:

```
LLM_PROVIDER=
GEMINI_API_KEY=
GEMINI_MODEL=
OPENAI_API_KEY=
OPENAI_MODEL=
OPENAI_BASE_URL=
ANTHROPIC_API_KEY=
ANTHROPIC_MODEL=
XAI_API_KEY=
XAI_MODEL=
MISTRAL_API_KEY=
MISTRAL_MODEL=
DEEPSEEK_API_KEY=
DEEPSEEK_MODEL=
OPENROUTER_API_KEY=
OPENROUTER_MODEL=
OLLAMA_HOST=
LOCAL_LLM_BASE_URL=
LOCAL_LLM_API_KEY=
```

Nota: `LLM_PROVIDER` non seleziona più il modello; la UI sì. La migrazione usa una sola chiave cloud presente.

README: descrivere selettore, Impostazioni, Ollama, endpoint locale, streaming, assenza di fallback automatico, probe live opzionale.

- [ ] **Step 4: Run full regression**

Run: `.\venv\Scripts\python.exe -m pytest -q`

Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add .env.example README.md pytest.ini tests/test_live_ollama.py tests/conftest.py
git commit -m "docs: document local and cloud model setup"
```

---

## Self-review notes for the implementer

Copertura specifica:
- Registro provider, chiavi UI/.env, catalogo, adattatori ibridi, selettore Jarvis, streaming, errori senza fallback, tool sì/no, prova live Ollama: Task 1–10
- Aether e coding agent: fuori da questo piano
- `test_llm_error_falls_back_to_local_parser` va sostituito nel Task 6

Ordine obbligatorio: 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9 → 10
