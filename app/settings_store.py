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