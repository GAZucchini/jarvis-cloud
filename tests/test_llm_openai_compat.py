import io
import urllib.error
import urllib.request

from app.llm import openai_compat
from app.llm.base import LLMRequest, TOOLS_UNSUPPORTED_MESSAGE, ToolsUnsupportedError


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
    except openai_compat.ToolsUnsupportedError as exc:
        assert str(exc) == TOOLS_UNSUPPORTED_MESSAGE
        return
    raise AssertionError("doveva segnalare tool non supportati")


def test_tools_unsupported_from_http_400_body(monkeypatch):
    body = b'{"error":{"message":"this model does not support tools"}}'

    def fake_urlopen(request, timeout=None):
        raise urllib.error.HTTPError(
            request.full_url,
            400,
            "Bad Request",
            {},
            io.BytesIO(body),
        )

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    try:
        openai_compat.complete(
            LLMRequest(
                "tiny",
                [{"role": "user", "content": "Ciao"}],
                [{"name": "list_notes", "description": "", "parameters": {}}],
                60,
                "k",
                "http://127.0.0.1:11434/v1",
            )
        )
    except ToolsUnsupportedError as exc:
        assert str(exc) == TOOLS_UNSUPPORTED_MESSAGE
        return
    raise AssertionError("doveva segnalare tool non supportati dal corpo HTTP 400")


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


def test_stream_tools_unsupported_on_iteration(monkeypatch):
    def fake_stream(url, body, headers, timeout):
        raise RuntimeError("HTTP 400 does not support tools")
        yield  # pragma: no cover

    monkeypatch.setattr(openai_compat, "iter_sse_json", fake_stream)
    try:
        list(
            openai_compat.stream(
                LLMRequest(
                    "tiny",
                    [{"role": "user", "content": "Ciao"}],
                    [{"name": "list_notes", "description": "", "parameters": {}}],
                    60,
                    "k",
                    "http://127.0.0.1:11434/v1",
                )
            )
        )
    except ToolsUnsupportedError as exc:
        assert str(exc) == TOOLS_UNSUPPORTED_MESSAGE
        return
    raise AssertionError("doveva segnalare tool non supportati durante lo stream")