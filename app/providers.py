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