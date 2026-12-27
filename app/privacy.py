"""Redazione PII prima di qualsiasi invio verso modelli cloud."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .paths import BASE_DIR, RESOURCE_DIR

EMAIL_RE = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b", re.IGNORECASE)
FISCAL_CODE_RE = re.compile(r"\b[A-Z]{6}\d{2}[A-Z]\d{2}[A-Z]\d{3}[A-Z]\b", re.IGNORECASE)
LABELED_CODE_RE = re.compile(
    r"(?i)\b(?:codice(?:\s+(?:fiscale|otp|pin|di\s+verifica))?|otp|pin|token)\s*[:#-]?\s*([A-Z0-9-]{4,16})\b"
)
STANDALONE_OTP_RE = re.compile(r"\b\d{6}\b")

DEFAULT_PLACEHOLDERS = {
    "email": "[EMAIL]",
    "code": "[CODE]",
    "iban": "[IBAN]",
}


def _config_placeholders() -> dict[str, str]:
    for root in (BASE_DIR, RESOURCE_DIR):
        path = Path(root) / "router_config.json"
        if path.is_file():
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                break
            redaction = payload.get("redaction") if isinstance(payload, dict) else None
            if isinstance(redaction, dict):
                merged = dict(DEFAULT_PLACEHOLDERS)
                for key in DEFAULT_PLACEHOLDERS:
                    value = redaction.get(key)
                    if isinstance(value, str) and value.strip():
                        merged[key] = value.strip()
                return merged
            break
    return dict(DEFAULT_PLACEHOLDERS)


def redact_pii(value: Any, placeholders: dict[str, str] | None = None) -> Any:
    """Sostituisce email, codici e IBAN. Accetta testo o strutture JSON-like."""
    marks = dict(DEFAULT_PLACEHOLDERS)
    marks.update(placeholders or _config_placeholders())
    return _redact(value, marks)


def _redact(value: Any, marks: dict[str, str]) -> Any:
    if isinstance(value, str):
        return _redact_text(value, marks)
    if isinstance(value, dict):
        return {key: _redact(item, marks) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact(item, marks) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact(item, marks) for item in value)
    return value


def _redact_text(text: str, marks: dict[str, str]) -> str:
    redacted = EMAIL_RE.sub(marks["email"], text)
    redacted = IBAN_RE.sub(marks["iban"], redacted)
    redacted = FISCAL_CODE_RE.sub(marks["code"], redacted)
    redacted = LABELED_CODE_RE.sub(lambda match: match.group(0).replace(match.group(1), marks["code"]), redacted)
    redacted = STANDALONE_OTP_RE.sub(marks["code"], redacted)
    return redacted
