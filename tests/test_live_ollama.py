import os
import urllib.request

import pytest

from app.llm.base import LLMRequest
from app.llm import openai_compat


def _ollama_models() -> list[str]:
    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=1.5) as response:
            payload = response.read().decode("utf-8")
    except Exception:
        return []
    import json

    data = json.loads(payload)
    return [item.get("name") for item in data.get("models") or [] if item.get("name")]


@pytest.mark.live_ollama
def test_live_ollama_short_completion():
    if os.getenv("OLLAMA_LIVE") != "1":
        pytest.skip("OLLAMA_LIVE non attivo")
    names = _ollama_models()
    if not names:
        pytest.skip("Ollama non raggiungibile")
    model = "qwen3.5:4b" if "qwen3.5:4b" in names else names[0]
    result = openai_compat.complete(
        LLMRequest(
            model=model,
            messages=[{"role": "user", "content": "Rispondi solo con la parola pong."}],
            tools=None,
            timeout=120,
            api_key="ollama",
            base_url="http://127.0.0.1:11434/v1",
        )
    )
    assert result.text.strip()