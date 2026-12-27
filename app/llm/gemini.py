from __future__ import annotations

import json
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FuturesTimeout
from typing import Any

from .base import LLMRequest, LLMResult, ToolsUnsupportedError
from .prompt import SYSTEM_PROMPT

GEMINI_CALL_TIMEOUT = 60.0

_gemini_client_cache: tuple[str, Any] | None = None

_TRANSIENT_GEMINI_MARKERS = (
    "503",
    "service unavailable",
)


def _load_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    if isinstance(raw, str):
        try:
            loaded = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return loaded if isinstance(loaded, dict) else {}
    return {}


def _raise_tools_unsupported(exc: BaseException) -> None:
    message = str(exc).lower()
    if "tool" in message and any(marker in message for marker in ("support", "unsupported", "function")):
        raise ToolsUnsupportedError() from exc


def _is_transient_gemini_error(exc: Exception) -> bool:
    if isinstance(exc, TimeoutError):
        return True
    detail = f"{type(exc).__name__} {exc}".lower()
    return any(marker in detail for marker in _TRANSIENT_GEMINI_MARKERS)


def _get_gemini_client(api_key: str) -> Any:
    global _gemini_client_cache
    if _gemini_client_cache is not None and _gemini_client_cache[0] == api_key:
        return _gemini_client_cache[1]
    from google import genai
    from google.genai import types

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=60_000,
            retry_options=types.HttpRetryOptions(
                attempts=2,
                initial_delay=1.0,
                max_delay=3.0,
                http_status_codes=[408, 429, 500, 502, 503, 504],
            ),
        ),
    )
    _gemini_client_cache = (api_key, client)
    return client


def _gemini_input(transcript: list[dict[str, Any]]) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for item in transcript:
        role = item.get("role")
        if role == "user":
            steps.append(
                {
                    "type": "user_input",
                    "content": [{"type": "text", "text": item.get("content") or ""}],
                }
            )
        elif role == "assistant" and item.get("tool_calls"):
            for call in item.get("tool_calls") or []:
                steps.append(
                    {
                        "type": "function_call",
                        "id": call.get("id") or call.get("name") or "call",
                        "name": call.get("name") or "",
                        "arguments": call.get("arguments") or {},
                    }
                )
        elif role == "assistant":
            steps.append(
                {
                    "type": "model_output",
                    "content": [{"type": "text", "text": item.get("content") or ""}],
                }
            )
        elif role == "tool":
            steps.append(
                {
                    "type": "function_result",
                    "name": item.get("name") or "",
                    "call_id": item.get("call_id") or item.get("name") or "call",
                    "result": [{"type": "text", "text": item.get("content") or ""}],
                }
            )
    return steps


def _gemini_tools(specs: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    if specs is None:
        return None
    return [
        {
            "type": "function",
            "name": spec["name"],
            "description": spec.get("description", ""),
            "parameters": spec.get("parameters") or {"type": "object", "properties": {}},
        }
        for spec in specs
    ]


def _create_gemini_interaction(
    client: Any,
    *,
    model: str,
    gemini_input: list[dict[str, Any]],
    gemini_tools: list[dict[str, Any]] | None,
) -> Any:
    pool = ThreadPoolExecutor(max_workers=1)
    kwargs: dict[str, Any] = {
        "model": model,
        "input": gemini_input,
        "system_instruction": SYSTEM_PROMPT,
        "store": False,
        "timeout": GEMINI_CALL_TIMEOUT,
    }
    if gemini_tools is not None:
        kwargs["tools"] = gemini_tools
    future = pool.submit(client.interactions.create, **kwargs)
    try:
        return future.result(timeout=GEMINI_CALL_TIMEOUT)
    except FuturesTimeout as exc:
        raise RuntimeError("timeout Gemini") from exc
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def complete(request: LLMRequest) -> LLMResult:
    client = _get_gemini_client(request.api_key)
    gemini_tools = _gemini_tools(request.tools)
    delays = (1.5, 3.0)
    interaction = None
    gemini_input = _gemini_input(request.messages)
    for attempt in range(len(delays) + 1):
        try:
            interaction = _create_gemini_interaction(
                client,
                model=request.model,
                gemini_input=gemini_input,
                gemini_tools=gemini_tools,
            )
            break
        except Exception as exc:
            _raise_tools_unsupported(exc)
            detail = f"{type(exc).__name__} {exc}".lower()
            if "timeout gemini" in detail or "429" in detail or "too_many_requests" in detail:
                raise
            if attempt >= len(delays) or not _is_transient_gemini_error(exc):
                raise
            time.sleep(delays[attempt])
    calls: list[dict[str, Any]] = []
    for step in getattr(interaction, "steps", None) or []:
        if getattr(step, "type", None) == "function_call":
            raw_args = getattr(step, "arguments", None)
            calls.append(
                {
                    "id": getattr(step, "id", "") or "",
                    "name": getattr(step, "name", "") or "",
                    "arguments": dict(raw_args) if isinstance(raw_args, dict) else _load_args(raw_args),
                }
            )
    prose = (getattr(interaction, "output_text", None) or "").strip()
    return LLMResult(text=prose, tool_calls=calls)


def stream(request: LLMRequest) -> Iterator[dict[str, Any]]:
    result = complete(request)
    if result.text:
        yield {"type": "delta", "text": result.text}
    if result.tool_calls:
        yield {"type": "tool_calls", "calls": result.tool_calls}