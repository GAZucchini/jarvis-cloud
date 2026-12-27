from app import providers


def test_registry_contains_required_providers():
    ids = set(providers.PROVIDERS)
    assert ids == {
        "parser",
        "ollama",
        "compat",
        "gemini",
        "openai",
        "anthropic",
        "xai",
        "mistral",
        "deepseek",
        "openrouter",
    }


def test_parse_and_format_model_ids():
    assert providers.parse_model_id("parser") == ("parser", "parser")
    assert providers.parse_model_id("ollama:qwen3.5:4b") == ("ollama", "qwen3.5:4b")
    assert providers.parse_model_id("compat:local-model") == ("compat", "local-model")
    assert providers.parse_model_id("gemini:gemini-helium") == ("gemini", "gemini-helium")
    assert providers.format_model_id("openai", "gpt-4o-mini") == "openai:gpt-4o-mini"


def test_unknown_provider_raises():
    try:
        providers.get_provider("acme")
    except KeyError as exc:
        assert "acme" in str(exc)
    else:
        raise AssertionError("provider sconosciuto accettato")