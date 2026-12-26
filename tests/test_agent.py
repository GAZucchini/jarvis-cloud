from __future__ import annotations

from app import agent


def test_provider_prefers_gemini_when_multiple_keys(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-key")
    status = agent.llm_status()
    assert status["mode"] == "llm"
    assert status["provider"] == "gemini"


def test_forced_provider_without_key_stays_local(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    status = agent.llm_status()
    assert status["mode"] == "local"
    assert status["selected"] == "local:parser"


def test_placeholder_keys_are_ignored(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "changeme")
    status = agent.llm_status()
    assert status["mode"] == "local"


def test_local_help_and_note_roundtrip():
    help_reply = agent.handle("aiuto")
    assert help_reply["mode"] == "local"
    assert "Riassumi le email" in help_reply["reply"]

    saved = agent.handle("Crea una nota titolo: Spesa contenuto: Comprare il latte")
    assert saved["tool"] == "save_note"
    listed = agent.handle("Mostra le note")
    assert "Spesa" in listed["reply"]
    assert "Comprare il latte" in listed["reply"]


def test_sensitive_email_is_queued_not_sent():
    result = agent.handle(
        "Invia una email a mario@example.com oggetto: Ciao corpo: Ci sentiamo domani"
    )
    assert result["pending_action"] is not None
    assert result["pending_action"]["action_type"] == "send_email"
    assert "Non è stata eseguita" in result["reply"]


def test_llm_failure_falls_back_without_leaking_exception(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")

    def boom(_message: str):
        raise RuntimeError("secret-token-should-not-leak")

    monkeypatch.setattr(agent, "cloud_decide", boom)
    result = agent.handle("Raccontami una barzelletta")
    assert result["mode"] == "local"
    assert "secret-token-should-not-leak" not in result["reply"]
    assert "RuntimeError" in result["reply"]


def test_model_catalog_includes_parser_and_cloud_when_keyed(monkeypatch):
    catalog = agent.list_models()
    ids = [item["id"] for item in catalog["models"]]
    assert catalog["selected"] == "local:parser"
    assert "local:parser" in ids
    cloud = [item for item in catalog["models"] if item["id"].startswith("cloud:")]
    assert cloud
    assert all(item["available"] is False for item in cloud)

    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    agent._invalidate_catalog()
    keyed = agent.list_models(refresh=True)
    keyed_ids = [item["id"] for item in keyed["models"]]
    assert keyed["selected"] == "cloud:gemini:gemini-helium"
    assert "cloud:gemini:gemini-helium" in keyed_ids
    assert "cloud:gemini:gemini-4-neon" in keyed_ids


def test_select_parser_skips_cloud_even_with_key(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "gemini-key")
    agent._invalidate_catalog()
    agent.select_model("local:parser")

    def boom(_message: str):
        raise AssertionError("il parser selezionato non deve chiamare il cloud")

    monkeypatch.setattr(agent, "cloud_decide", boom)
    result = agent.handle("Raccontami una barzelletta")
    assert result["mode"] == "local"
    assert "Non ho riconosciuto il comando" in result["reply"]


def test_select_unknown_model_is_rejected():
    try:
        agent.select_model("cloud:gemini:modello-inesistente")
        raise AssertionError("un modello sconosciuto doveva essere rifiutato")
    except ValueError as exc:
        assert "non disponibile" in str(exc)


def test_local_ollama_models_are_listed(monkeypatch):
    monkeypatch.setattr(agent, "_probe_ollama_models", lambda: ["gemma4:31b"])
    agent._invalidate_catalog()
    catalog = agent.list_models(refresh=True)
    ids = [item["id"] for item in catalog["models"]]
    assert "local:ollama:gemma4:31b" in ids
    selected = agent.select_model("local:ollama:gemma4:31b")
    assert selected["selected"] == "local:ollama:gemma4:31b"
    status = agent.llm_status()
    assert status["mode"] == "llm"
    assert status["provider"] == "ollama"
    assert status["model"] == "gemma4:31b"


def test_non_local_ollama_host_is_ignored(monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "http://example.com:11434")
    assert agent._ollama_base() == ""


def test_post_json_rejects_non_http_url():
    try:
        agent._post_json("file:///etc/passwd", {}, {})
        raise AssertionError("URL non HTTP doveva essere rifiutato")
    except RuntimeError as exc:
        assert "non valido" in str(exc)
