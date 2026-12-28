from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from urllib.parse import urlparse

from . import providers, settings_store
from .http_client import get_json

PROBE_TIMEOUT = 1.5
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
LOCAL_URL_REJECTED = "URL locale non consentito. Usa http://127.0.0.1 o localhost."
OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"
OPENAI_HOSTS = {"api.openai.com"}
OPENAI_URL_REJECTED = "URL OpenAI non consentito. Usa https://api.openai.com oppure un endpoint locale."


def is_allowed_local_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in {"http", "https"} and (parsed.hostname or "") in LOCAL_HOSTS


def validate_local_provider_url(url: str) -> str:
    normalized = _with_scheme((url or "").strip())
    if not normalized or not is_allowed_local_url(normalized):
        raise ValueError(LOCAL_URL_REJECTED)
    return normalized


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


def openai_base_url() -> str:
    """OPENAI_BASE_URL: HTTPS verso api.openai.com, oppure loopback per un proxy locale."""
    raw = os.getenv("OPENAI_BASE_URL", "").strip().rstrip("/")
    if not raw:
        return OPENAI_DEFAULT_BASE_URL
    normalized = _with_scheme(raw)
    parsed = urlparse(normalized)
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and host in OPENAI_HOSTS:
        return normalized
    if is_allowed_local_url(normalized):
        return normalized
    raise ValueError(OPENAI_URL_REJECTED)


def _probe_ollama_models() -> list[str]:
    try:
        host = ollama_host()
    except ValueError:
        return []
    try:
        payload = get_json(host + "/api/tags", {}, PROBE_TIMEOUT)
    except Exception:
        return []
    names = []
    for item in (payload or {}).get("models") or []:
        name = str(item.get("name") or "").strip()
        if name:
            names.append(name)
    return names


def _probe_compat_models() -> list[str]:
    try:
        base = local_llm_base_url()
    except ValueError:
        return []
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
            def _list_gemini_models() -> list[str]:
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

            pool = ThreadPoolExecutor(max_workers=1)
            future = pool.submit(_list_gemini_models)
            try:
                return future.result(timeout=PROBE_TIMEOUT)
            except (FuturesTimeout, Exception):
                return fallback
            finally:
                pool.shutdown(wait=False, cancel_futures=True)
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
            try:
                base = openai_base_url()
            except ValueError:
                return fallback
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
        try:
            base_url = ollama_host().rstrip("/") + "/v1"
        except ValueError:
            base_url = ""
    elif provider == "compat":
        try:
            base_url = local_llm_base_url()
        except ValueError:
            base_url = ""
    elif provider == "openai":
        try:
            base_url = openai_base_url()
        except ValueError:
            base_url = spec.default_base_url
    return {
        "id": selected,
        "provider": provider,
        "model": name,
        "available": entry["available"],
        "supports_tools": entry["supports_tools"],
        "base_url": base_url,
        "kind": spec.kind,
    }


def probe_ollama_reachable() -> bool:
    try:
        host = ollama_host()
    except ValueError:
        return False
    try:
        get_json(host + "/api/tags", {}, PROBE_TIMEOUT)
        return True
    except Exception:
        return False


def probe_compat_reachable() -> bool:
    try:
        base = local_llm_base_url()
    except ValueError:
        return False
    if not base:
        return False
    headers = {}
    key = settings_store.get_secret("compat")
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        get_json(base.rstrip("/") + "/models", headers, PROBE_TIMEOUT)
        return True
    except Exception:
        return False