from __future__ import annotations


def get_adapter(provider: str):
    if provider == "gemini":
        from . import gemini

        return gemini
    if provider == "anthropic":
        from . import anthropic

        return anthropic
    from . import openai_compat

    return openai_compat