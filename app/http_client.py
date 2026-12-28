from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any
from urllib.parse import urljoin

_REDACT_PATTERNS = (
    re.compile(r"authorization\s*[:=]\s*\S+", re.I),
    re.compile(r"bearer\s+\S+", re.I),
    re.compile(r"sk-[a-zA-Z0-9_-]+"),
    re.compile(r"api[_-]?key\s*[:=]\s*\S+", re.I),
)


def _sanitize_http_detail(raw: str, *, max_len: int = 200) -> str:
    text = raw.strip()
    if not text:
        return ""
    if text.startswith("{"):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            err = parsed.get("error")
            if isinstance(err, dict) and err.get("message"):
                text = str(err["message"])
            elif isinstance(err, str):
                text = err
            elif parsed.get("message"):
                text = str(parsed["message"])
    for pattern in _REDACT_PATTERNS:
        text = pattern.sub("[redacted]", text)
    text = " ".join(text.split())
    if len(text) > max_len:
        text = text[: max_len - 3].rstrip() + "..."
    return text


def _runtime_http_error(exc: urllib.error.HTTPError) -> RuntimeError:
    try:
        raw = exc.read().decode("utf-8", errors="replace")
    except Exception:
        raw = ""
    detail = _sanitize_http_detail(raw)
    if detail:
        return RuntimeError(f"HTTP {exc.code} {detail}")
    return RuntimeError(f"HTTP {exc.code}")


class _LocalRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Sui provider locali ogni hop Location deve restare su loopback."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        absolute = urljoin(req.full_url, newurl)
        from .model_catalog import is_allowed_local_url

        if not is_allowed_local_url(absolute):
            raise RuntimeError("redirect verso host non locale bloccato")
        return super().redirect_request(req, fp, code, msg, headers, absolute)


_LOCAL_OPENER = urllib.request.build_opener(_LocalRedirectHandler)
_DEFAULT_URLOPEN = urllib.request.urlopen


def _urlopen(request: urllib.request.Request, timeout: float):
    from .model_catalog import is_allowed_local_url

    # I test esistenti sostituiscono urllib.request.urlopen: in quel caso non usare l'opener.
    if urllib.request.urlopen is _DEFAULT_URLOPEN and is_allowed_local_url(request.full_url):
        return _LOCAL_OPENER.open(request, timeout=timeout)
    return urllib.request.urlopen(request, timeout=timeout)


def get_json(url: str, headers: dict[str, str], timeout: float) -> Any:
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with _urlopen(request, timeout) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise _runtime_http_error(exc) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError("rete non disponibile") from exc
    return json.loads(raw) if raw else {}


def post_json(url: str, body: dict[str, Any], headers: dict[str, str], timeout: float) -> dict[str, Any]:
    data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with _urlopen(request, timeout) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise _runtime_http_error(exc) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError("rete non disponibile") from exc
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise RuntimeError("risposta LLM non valida")
    return parsed


def iter_sse_json(
    url: str,
    body: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
) -> Iterator[dict[str, Any]]:
    data = json.dumps(body).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        response = _urlopen(request, timeout)
    except urllib.error.HTTPError as exc:
        raise _runtime_http_error(exc) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError("rete non disponibile") from exc
    with response:
        for raw_line in response:
            line = raw_line.decode("utf-8").strip()
            if not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if not payload or payload == "[DONE]":
                continue
            parsed = json.loads(payload)
            if isinstance(parsed, dict):
                yield parsed