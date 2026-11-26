from __future__ import annotations

import re
import uuid

_PREFIXES = frozenset(
    {"dev", "ep", "job", "appr", "key", "grant", "evt", "aud", "cli", "met", "wf", "wfr", "sch", "trg"}
)
_ID_RE = {
    "dev": re.compile(r"^dev_[0-9a-f]{32}$"),
    "ep": re.compile(r"^ep_[0-9a-f]{32}$"),
    "key": re.compile(r"^key_[0-9a-f]{32}$"),
    "job": re.compile(r"^job_[0-9a-f]{32}$"),
    "appr": re.compile(r"^appr_[0-9a-f]{32}$"),
}


def new_id(prefix: str) -> str:
    if prefix not in _PREFIXES:
        raise ValueError(f"unknown id prefix {prefix}")
    return f"{prefix}_{uuid.uuid4().hex}"


def require_id(prefix: str, value: str) -> str:
    pattern = _ID_RE.get(prefix)
    if pattern is None or not pattern.fullmatch(value):
        from sshush.errors import ValidationError

        raise ValidationError(f"invalid {prefix} id")
    return value
