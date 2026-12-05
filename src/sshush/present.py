"""Status labels. Color is never the only signal, and partial is never success."""

from __future__ import annotations

_PRESENT = {
    "succeeded": ("SUCCEEDED", "status-verified"),
    "verified": ("VERIFIED", "status-verified"),
    "failed": ("FAILED", "status-failed"),
    "rejected": ("REJECTED", "status-failed"),
    "offline": ("OFFLINE", "status-failed"),
    "partial": ("PARTIAL", "status-partial"),
    "blocked": ("BLOCKED", "status-partial"),
    "cancelled": ("CANCELLED", "status-muted"),
    "dry_run": ("DRY-RUN", "status-muted"),
    "interrupted": ("INTERRUPTED", "status-failed"),
    "queued": ("QUEUED", "status-muted"),
    "running": ("RUNNING", "status-muted"),
    "untested": ("UNTESTED", "status-muted"),
    "unpinned": ("UNPINNED", "status-muted"),
    "address_pinned": ("ADDRESS PINNED", "status-muted"),
    "hostkey_pinned": ("HOST KEY PINNED", "status-muted"),
    "untrusted": ("UNTRUSTED", "status-muted"),
}


def presentation(status: str) -> tuple[str, str]:
    return _PRESENT.get(status, (status.upper(), "status-failed"))


def is_green_status(status: str) -> bool:
    return presentation(status)[1] == "status-verified"
