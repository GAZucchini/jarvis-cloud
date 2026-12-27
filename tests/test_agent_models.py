from app import agent, settings_store, storage
from app.llm.base import LLMResult, ToolsUnsupportedError


def test_selected_ollama_complete_is_used(isolated_db, monkeypatch):
    settings_store.set_selected_model("ollama:qwen3.5:4b")
    monkeypatch.setattr(
        agent,
        "resolve_selected",
        lambda: {
            "id": "ollama:qwen3.5:4b",
            "provider": "ollama",
            "model": "qwen3.5:4b",
            "available": True,
            "supports_tools": True,
            "base_url": "http://127.0.0.1:11434/v1",
            "kind": "local",
        },
    )

    class Fake:
        def complete(self, request):
            assert request.model == "qwen3.5:4b"
            return LLMResult("Ciao dal modello locale.", [])

        def stream(self, request):
            yield {"type": "delta", "text": "Ciao dal modello locale."}

    monkeypatch.setattr(agent, "get_adapter", lambda provider: Fake())
    result = agent.handle("Come stai?")
    assert result["mode"] == "llm"
    assert result["model"] == "ollama:qwen3.5:4b"
    assert result["reply"] == "Ciao dal modello locale."


def test_unavailable_model_returns_error(isolated_db, monkeypatch):
    settings_store.set_selected_model("ollama:qwen3.5:4b")
    monkeypatch.setattr(
        agent,
        "resolve_selected",
        lambda: {
            "id": "ollama:qwen3.5:4b",
            "provider": "ollama",
            "model": "qwen3.5:4b",
            "available": False,
            "supports_tools": "unknown",
            "base_url": "http://127.0.0.1:11434/v1",
            "kind": "local",
        },
    )
    result = agent.handle("Come stai?")
    assert result["mode"] == "llm"
    assert "non disponibile" in result["reply"].lower()
    assert settings_store.selected_model() == "ollama:qwen3.5:4b"


def test_ollama_unknown_catalog_still_receives_tools_on_first_request(isolated_db, monkeypatch):
    settings_store.set_selected_model("ollama:qwen3.5:4b")
    monkeypatch.setattr(
        agent,
        "resolve_selected",
        lambda: {
            "id": "ollama:qwen3.5:4b",
            "provider": "ollama",
            "model": "qwen3.5:4b",
            "available": True,
            "supports_tools": "unknown",
            "base_url": "http://127.0.0.1:11434/v1",
            "kind": "local",
        },
    )
    seen = {"tools": None}

    class Fake:
        def complete(self, request):
            seen["tools"] = request.tools
            return LLMResult("Con tool.", [])

        def stream(self, request):
            yield {"type": "delta", "text": "Con tool."}

    monkeypatch.setattr(agent, "get_adapter", lambda provider: Fake())
    result = agent.handle("Come stai?")
    assert result["reply"] == "Con tool."
    assert seen["tools"] is not None
    assert settings_store.get_setting("tools:ollama:qwen3.5:4b") == "true"


def test_tools_unsupported_retries_without_tools(isolated_db, monkeypatch):
    settings_store.set_selected_model("ollama:tiny")
    monkeypatch.setattr(
        agent,
        "resolve_selected",
        lambda: {
            "id": "ollama:tiny",
            "provider": "ollama",
            "model": "tiny",
            "available": True,
            "supports_tools": True,
            "base_url": "http://127.0.0.1:11434/v1",
            "kind": "local",
        },
    )
    calls = {"n": 0}

    class Fake:
        def complete(self, request):
            calls["n"] += 1
            if request.tools is not None:
                raise ToolsUnsupportedError("no tools")
            return LLMResult("Solo chat.", [])

        def stream(self, request):
            yield {"type": "delta", "text": "Solo chat."}

    monkeypatch.setattr(agent, "get_adapter", lambda provider: Fake())
    result = agent.handle("Come stai?")
    assert calls["n"] == 2
    assert result["reply"] == "Solo chat."
    assert settings_store.get_setting("tools:ollama:tiny") == "false"


def test_stream_emits_deltas(isolated_db, monkeypatch):
    settings_store.set_selected_model("openai:gpt-4o-mini")
    monkeypatch.setattr(
        agent,
        "resolve_selected",
        lambda: {
            "id": "openai:gpt-4o-mini",
            "provider": "openai",
            "model": "gpt-4o-mini",
            "available": True,
            "supports_tools": True,
            "base_url": "https://api.openai.com/v1",
            "kind": "cloud",
        },
    )
    monkeypatch.setattr(agent.settings_store, "get_secret", lambda provider: "k")

    class Fake:
        def complete(self, request):
            return LLMResult("Ciao", [])

        def stream(self, request):
            yield {"type": "delta", "text": "Ci"}
            yield {"type": "delta", "text": "ao"}

    monkeypatch.setattr(agent, "get_adapter", lambda provider: Fake())
    events = list(agent.handle_stream("Come stai?"))
    texts = [item["text"] for item in events if item["event"] == "delta"]
    assert "".join(texts) == "Ciao"
    assert any(item["event"] == "status" for item in events)
    assert events[-1]["event"] == "done"
    assert events[-1]["data"]["supports_tools"] is True


def test_parser_stream_emits_pending_action_for_send_email(isolated_db):
    msg = "Invia una email a mario@example.com oggetto: Ciao corpo: Ci sentiamo domani"
    events = list(agent.handle_stream(msg))
    assert any(event["event"] == "pending_action" for event in events)
    pending = next(event for event in events if event["event"] == "pending_action")
    assert pending["data"]["status"] == "pending"
    assert events[-1]["event"] == "done"
    assert events[-1]["data"]["pending_action"] is not None


def test_model_marked_without_tools_sends_no_tool_specs(isolated_db, monkeypatch):
    settings_store.set_selected_model("openai:gpt-4o-mini")
    settings_store.set_setting("tools:openai:gpt-4o-mini", "false")
    monkeypatch.setattr(
        agent,
        "resolve_selected",
        lambda: {
            "id": "openai:gpt-4o-mini",
            "provider": "openai",
            "model": "gpt-4o-mini",
            "available": True,
            "supports_tools": False,
            "base_url": "https://api.openai.com/v1",
            "kind": "cloud",
        },
    )
    seen = {"tools": "unset"}

    class Fake:
        def complete(self, request):
            seen["tools"] = request.tools
            return LLMResult("Solo chat.", [])

        def stream(self, request):
            yield {"type": "delta", "text": "Solo chat."}

    monkeypatch.setattr(agent, "get_adapter", lambda provider: Fake())
    monkeypatch.setattr(agent.settings_store, "get_secret", lambda provider: "k")
    agent.handle("Spiegami come organizzare la giornata")
    assert seen["tools"] is None


def test_llm_401_maps_to_invalid_key(isolated_db, monkeypatch):
    settings_store.set_selected_model("openai:gpt-4o-mini")
    monkeypatch.setattr(
        agent,
        "resolve_selected",
        lambda: {
            "id": "openai:gpt-4o-mini",
            "provider": "openai",
            "model": "gpt-4o-mini",
            "available": True,
            "supports_tools": True,
            "base_url": "https://api.openai.com/v1",
            "kind": "cloud",
        },
    )

    class Fake:
        def complete(self, request):
            raise RuntimeError("HTTP 401 invalid api key")

        def stream(self, request):
            yield from ()

    monkeypatch.setattr(agent, "get_adapter", lambda provider: Fake())
    monkeypatch.setattr(agent.settings_store, "get_secret", lambda provider: "k")
    result = agent.handle("Riassumi le email")
    assert "chiave non valida" in result["reply"].lower()
    assert settings_store.selected_model() == "openai:gpt-4o-mini"


def test_llm_timeout_does_not_fall_back_to_parser(isolated_db, monkeypatch):
    settings_store.set_selected_model("openai:gpt-4o-mini")
    monkeypatch.setattr(
        agent,
        "resolve_selected",
        lambda: {
            "id": "openai:gpt-4o-mini",
            "provider": "openai",
            "model": "gpt-4o-mini",
            "available": True,
            "supports_tools": True,
            "base_url": "https://api.openai.com/v1",
            "kind": "cloud",
        },
    )

    class Fake:
        def complete(self, request):
            raise RuntimeError("rete non disponibile")

        def stream(self, request):
            yield from ()

    monkeypatch.setattr(agent, "get_adapter", lambda provider: Fake())
    monkeypatch.setattr(agent.settings_store, "get_secret", lambda provider: "k")
    result = agent.handle("Riassumi le email")
    assert "non raggiungibile" in result["reply"].lower()
    assert result["mode"] == "llm"
    assert settings_store.selected_model() == "openai:gpt-4o-mini"


def test_interrupted_stream_saves_single_assistant_turn(isolated_db, monkeypatch):
    settings_store.set_selected_model("openai:gpt-4o-mini")
    monkeypatch.setattr(
        agent,
        "resolve_selected",
        lambda: {
            "id": "openai:gpt-4o-mini",
            "provider": "openai",
            "model": "gpt-4o-mini",
            "available": True,
            "supports_tools": True,
            "base_url": "https://api.openai.com/v1",
            "kind": "cloud",
        },
    )
    monkeypatch.setattr(agent.settings_store, "get_secret", lambda provider: "k")

    def broken_stream(selected, transcript):
        yield {"type": "delta", "text": "Parziale"}
        raise RuntimeError("rete non disponibile")

    monkeypatch.setattr(agent, "_adapter_stream", broken_stream)
    events = list(agent.handle_stream("Riassumi le email"))
    assert any(event["event"] == "error" for event in events)
    messages = storage.list_chat_messages()
    assert len([item for item in messages if item["role"] == "user"]) == 1
    assert len([item for item in messages if item["role"] == "assistant"]) == 1
    assistant = next(item for item in messages if item["role"] == "assistant")
    assert "Parziale" in assistant["content"]
    assert "non raggiungibile" in assistant["content"].lower()