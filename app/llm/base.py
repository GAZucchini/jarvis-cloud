from __future__ import annotations

from dataclasses import dataclass
from typing import Any


TOOLS_UNSUPPORTED_MESSAGE = "Questo modello non supporta gli strumenti."


class ToolsUnsupportedError(RuntimeError):
    """Il modello o il runtime ha rifiutato il function calling."""

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message or TOOLS_UNSUPPORTED_MESSAGE)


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