from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from app.http_client import iter_sse_json as _iter_sse_json
from app.http_client import post_json as _post_json

from .base import LLMRequest, LLMResult, ToolsUnsupportedError
from .prompt import SYSTEM_PROMPT

post_json = _post_json
iter_sse_json = _iter_sse_json

DEFAULT_TIMEOUT = 60.0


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


def _messages_url(base_url: str) -> str:
    base = base_url.strip().rstrip("/")
    if base.endswith("/v1/messages"):
        return base
    return f"{base}/v1/messages"


def _headers(api_key: str) -> dict[str, str]:
    return {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }


def _raise_tools_unsupported(exc: BaseException) -> None:
    message = str(exc).lower()
    if "tool" in message and any(marker in message for marker in ("support", "unsupported", "function")):
        raise ToolsUnsupportedError() from exc


def _anthropic_messages(transcript: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = []
    pending_tool_results: list[dict[str, Any]] = []

    def flush_tools() -> None:
        nonlocal pending_tool_results
        if pending_tool_results:
            messages.append({"role": "user", "content": pending_tool_results})
            pending_tool_results = []

    for item in transcript:
        role = item.get("role")
        if role == "tool":
            pending_tool_results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": item.get("call_id") or item.get("name") or "call",
                    "content": item.get("content") or "",
                }
            )
            continue
        flush_tools()
        if role == "user":
            messages.append({"role": "user", "content": item.get("content") or ""})
        elif role == "assistant" and item.get("tool_calls"):
            content: list[dict[str, Any]] = []
            if item.get("content"):
                content.append({"type": "text", "text": item["content"]})
            for call in item.get("tool_calls") or []:
                content.append(
                    {
                        "type": "tool_use",
                        "id": call.get("id") or call.get("name") or "call",
                        "name": call.get("name") or "",
                        "input": call.get("arguments") or {},
                    }
                )
            messages.append({"role": "assistant", "content": content})
        elif role == "assistant":
            messages.append({"role": "assistant", "content": item.get("content") or ""})
    flush_tools()
    return messages


def _build_body(request: LLMRequest, *, stream: bool = False) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": request.model,
        "max_tokens": 800,
        "temperature": 0.2,
        "system": SYSTEM_PROMPT,
        "messages": _anthropic_messages(request.messages),
    }
    if stream:
        body["stream"] = True
    if request.tools is not None:
        body["tools"] = [
            {
                "name": spec["name"],
                "description": spec.get("description", ""),
                "input_schema": spec.get("parameters") or {"type": "object", "properties": {}},
            }
            for spec in request.tools
        ]
    return body


def complete(request: LLMRequest) -> LLMResult:
    url = _messages_url(request.base_url or "https://api.anthropic.com")
    body = _build_body(request)
    timeout = request.timeout or DEFAULT_TIMEOUT
    try:
        payload = post_json(url, body, _headers(request.api_key), timeout)
    except RuntimeError as exc:
        _raise_tools_unsupported(exc)
        raise
    calls: list[dict[str, Any]] = []
    texts: list[str] = []
    for block in payload.get("content") or []:
        if block.get("type") == "tool_use":
            calls.append(
                {
                    "id": block.get("id") or "",
                    "name": block.get("name", ""),
                    "arguments": block.get("input") or {},
                }
            )
        elif block.get("type") == "text" and block.get("text"):
            texts.append(block["text"])
    return LLMResult(text="\n".join(texts).strip(), tool_calls=calls)


def stream(request: LLMRequest) -> Iterator[dict[str, Any]]:
    url = _messages_url(request.base_url or "https://api.anthropic.com")
    body = _build_body(request, stream=True)
    timeout = request.timeout or DEFAULT_TIMEOUT
    accumulated: dict[int, dict[str, str]] = {}
    try:
        events = iter_sse_json(url, body, _headers(request.api_key), timeout)
        for event in events:
            event_type = event.get("type")
            if event_type == "content_block_delta":
                delta = event.get("delta") or {}
                if delta.get("type") == "text_delta" and delta.get("text"):
                    yield {"type": "delta", "text": delta["text"]}
                elif delta.get("type") == "input_json_delta":
                    index = int(event.get("index", 0))
                    slot = accumulated.setdefault(index, {"id": "", "name": "", "arguments": ""})
                    slot["arguments"] += delta.get("partial_json") or ""
            elif event_type == "content_block_start":
                block = event.get("content_block") or {}
                if block.get("type") == "tool_use":
                    index = int(event.get("index", 0))
                    slot = accumulated.setdefault(index, {"id": "", "name": "", "arguments": ""})
                    if block.get("id"):
                        slot["id"] = block["id"]
                    if block.get("name"):
                        slot["name"] = block["name"]
                    if isinstance(block.get("input"), dict) and block["input"]:
                        slot["arguments"] = json.dumps(block["input"])
    except RuntimeError as exc:
        _raise_tools_unsupported(exc)
        raise
    if accumulated:
        calls = [
            {
                "id": accumulated[index]["id"],
                "name": accumulated[index]["name"],
                "arguments": _load_args(accumulated[index]["arguments"]),
            }
            for index in sorted(accumulated)
        ]
        yield {"type": "tool_calls", "calls": calls}