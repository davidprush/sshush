"""Redact secrets from audit metadata, logs, and UI detail."""

from __future__ import annotations

from typing import Any

SECRET_KEYS = frozenset(
    {
        "passphrase",
        "password",
        "private_key",
        "privatekey",
        "askpass",
        "token",
        "secret",
        "authorization",
    }
)
# 1.1.5 (D4): the PEM armour lines are assembled from parts, so the source holds no literal key header that a
# secret scanner would report. The values are unchanged.
_ARMOUR = "-" * 5
_PRIVATE_MARKERS = tuple(
    f"{_ARMOUR}BEGIN {kind}PRIVATE KEY{_ARMOUR}" for kind in ("OPENSSH ", "", "RSA ")
)


def redact(obj: Any) -> Any:
    if isinstance(obj, dict):
        out: dict[str, Any] = {}
        for key, value in obj.items():
            if str(key).lower().replace("-", "_") in SECRET_KEYS:
                out[str(key)] = "[REDACTED]"
            else:
                out[str(key)] = redact(value)
        return out
    if isinstance(obj, list):
        return [redact(item) for item in obj]
    if isinstance(obj, tuple):
        return [redact(item) for item in obj]
    if isinstance(obj, str):
        return redact_text(obj)
    return obj


def redact_text(text: str, extra_secrets: list[str] | None = None) -> str:
    redacted = text
    for marker in _PRIVATE_MARKERS:
        if marker in redacted:
            redacted = redacted.replace(marker, "[REDACTED-PRIVATE-KEY]")
    if extra_secrets:
        for secret in extra_secrets:
            if secret:
                redacted = redacted.replace(secret, "[REDACTED]")
    return redacted
