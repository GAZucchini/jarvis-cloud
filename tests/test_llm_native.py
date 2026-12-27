import pytest

from app.llm import anthropic, gemini
from app.llm.base import LLMRequest, LLMResult, ToolsUnsupportedError


def test_anthropic_complete_reads_tool_use(monkeypatch):
    def fake_post(url, body, headers, timeout):
        assert url.endswith("/v1/messages")
        assert headers["x-api-key"] == "ak"
        return {"content": [{"type": "tool_use", "id": "t1", "name": "list_notes", "input": {}}]}

    monkeypatch.setattr(anthropic, "post_json", fake_post)
    result = anthropic.complete(
        LLMRequest(
            "claude-3-5-haiku-latest",
            [{"role": "user", "content": "Note"}],
            [{"name": "list_notes", "description": "", "parameters": {"type": "object", "properties": {}}}],
            60,
            "ak",
            "https://api.anthropic.com",
        )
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
        LLMRequest(
            "gemini-helium",
            [{"role": "user", "content": "Promemoria"}],
            [{"name": "list_reminders", "description": "", "parameters": {"type": "object", "properties": {}}}],
            60,
            "gk",
            "",
        )
    )
    assert result.tool_calls[0]["name"] == "list_reminders"


def test_gemini_stream_falls_back_to_complete(monkeypatch):
    monkeypatch.setattr(gemini, "complete", lambda request: LLMResult("Ciao", []))
    events = list(
        gemini.stream(
            LLMRequest("gemini-helium", [{"role": "user", "content": "Ciao"}], None, 60, "gk", "")
        )
    )
    assert events == [{"type": "delta", "text": "Ciao"}]


def test_gemini_tools_rejection_raises_tools_unsupported(monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("tools are not supported for this model")

    monkeypatch.setattr(gemini, "_create_gemini_interaction", boom)
    monkeypatch.setattr(gemini, "_get_gemini_client", lambda api_key: object())
    with pytest.raises(ToolsUnsupportedError):
        gemini.complete(
            LLMRequest(
                "gemini-helium",
                [{"role": "user", "content": "Ciao"}],
                [{"name": "list_notes", "description": "", "parameters": {"type": "object", "properties": {}}}],
                60,
                "gk",
                "",
            )
        )