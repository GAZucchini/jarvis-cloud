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


def openai_tools(specs: list[dict] | None) -> list[dict[str, Any]]:
    if not specs:
        return []
    return [
        {
            "type": "function",
            "function": {
                "name": spec["name"],
                "description": spec.get("description", ""),
                "parameters": spec.get("parameters") or {"type": "object", "properties": {}},
            },
        }
        for spec in specs
    ]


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


def _messages_with_system(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if messages and messages[0].get("role") == "system":
        return list(messages)
    if any(item.get("role") == "tool" for item in messages) or any(
        item.get("role") == "assistant" and item.get("tool_calls") for item in messages
    ):
        return _jarvis_to_openai_messages(messages)
    return [{"role": "system", "content": SYSTEM_PROMPT}, *messages]


def _jarvis_to_openai_messages(transcript: list[dict[str, Any]]) -> list[dict[str, Any]]:
    messages: list[dict[str, Any]] = [{"role": "system", "content": SYSTEM_PROMPT}]
    for item in transcript:
        role = item.get("role")
        if role in {"user", "assistant"} and not item.get("tool_calls"):
            messages.append({"role": role, "content": item.get("content") or ""})
        elif role == "assistant" and item.get("tool_calls"):
            messages.append(
                {
                    "role": "assistant",
                    "content": item.get("content") or "",
                    "tool_calls": [
                        {
                            "id": call.get("id") or f"call_{index}",
                            "type": "function",
                            "function": {
                                "name": call.get("name") or "",
                                "arguments": json.dumps(call.get("arguments") or {}, ensure_ascii=False),
                            },
                        }
                        for index, call in enumerate(item.get("tool_calls") or [], start=1)
                    ],
                }
            )
        elif role == "tool":
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": item.get("call_id") or item.get("name") or "call",
                    "content": item.get("content") or "",
                }
            )
    return messages


def _headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _chat_url(base_url: str) -> str:
    return f"{base_url.strip().rstrip('/')}/chat/completions"


def _raise_tools_unsupported(exc: BaseException) -> None:
    message = str(exc).lower()
    if "tool" in message and any(marker in message for marker in ("support", "unsupported", "function")):
        raise ToolsUnsupportedError() from exc


def _build_body(request: LLMRequest, *, stream: bool = False) -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": request.model,
        "messages": _messages_with_system(request.messages),
    }
    if stream:
        body["stream"] = True
    if request.tools is not None:
        body["tools"] = openai_tools(request.tools)
        body["tool_choice"] = "auto"
    return body


def complete(request: LLMRequest) -> LLMResult:
    url = _chat_url(request.base_url)
    body = _build_body(request)
    try:
        payload = post_json(url, body, _headers(request.api_key), request.timeout)
    except RuntimeError as exc:
        _raise_tools_unsupported(exc)
        raise
    message_out = (payload.get("choices") or [{}])[0].get("message") or {}
    calls: list[dict[str, Any]] = []
    for tool_call in message_out.get("tool_calls") or []:
        function = tool_call.get("function") or {}
        calls.append(
            {
                "id": tool_call.get("id") or "",
                "name": function.get("name", ""),
                "arguments": _load_args(function.get("arguments")),
            }
        )
    return LLMResult(text=message_out.get("content") or "", tool_calls=calls)


def stream(request: LLMRequest) -> Iterator[dict[str, Any]]:
    url = _chat_url(request.base_url)
    body = _build_body(request, stream=True)
    accumulated: dict[int, dict[str, str]] = {}
    try:
        chunks = iter_sse_json(url, body, _headers(request.api_key), request.timeout)
        for chunk in chunks:
            delta = ((chunk.get("choices") or [{}])[0]).get("delta") or {}
            content = delta.get("content")
            if content:
                yield {"type": "delta", "text": content}
            for tool_call in delta.get("tool_calls") or []:
                index = int(tool_call.get("index", 0))
                slot = accumulated.setdefault(index, {"id": "", "name": "", "arguments": ""})
                if tool_call.get("id"):
                    slot["id"] = tool_call["id"]
                function = tool_call.get("function") or {}
                if function.get("name"):
                    slot["name"] = function["name"]
                if function.get("arguments"):
                    slot["arguments"] += function["arguments"]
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