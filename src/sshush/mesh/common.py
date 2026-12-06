"""Shared helpers for the 0.6 mesh features."""

from __future__ import annotations

import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sshush.canon import canonical, sha256_text
from sshush.errors import SSHushError, ValidationError
from sshush.fsutil import assert_private_dir, atomic_write, read_nofollow

# Second Brain owns these. SSHush refuses to sync, copy or schedule anything
# that touches them (hard rule: never touch sb-sync, sb-backup or their keys).
SECOND_BRAIN_MARKERS = (
    "secondbrain",
    "second-brain",
    "second brain",
    "sb-sync",
    "sb-backup",
    "sb-para",
    "sb-bot-view",
    "restic",
)
SECOND_BRAIN_PREFIXES = ("/Volumes/Work/SecondBrain", "/Volumes/Work/Files")

# Components that are never a write or sync target.
SECRET_COMPONENTS = {".ssh", ".gnupg", "keychains", ".password-store", ".aws", ".kube", ".docker"}


def now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def stamp() -> str:
    """Compact UTC stamp for ids and backup names (never a leading date in a file name)."""
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")


def digest(obj: Any) -> str:
    return sha256_text(canonical(obj))


def state_dir(root: Path, name: str) -> Path:
    path = root / name
    assert_private_dir(path)
    return path


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(read_nofollow(path).decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise SSHushError("state_corrupt", f"{path.name} is not valid JSON; it was left untouched") from exc


def write_json(path: Path, value: Any) -> None:
    atomic_write(path, (json.dumps(value, indent=2, sort_keys=True) + "\n").encode("utf-8"), 0o600)


def real_home() -> Path:
    return Path(os.path.expanduser("~"))


def is_second_brain_path(value: str) -> bool:
    lowered = value.lower()
    if any(value == p or value.startswith(p + "/") for p in SECOND_BRAIN_PREFIXES):
        return True
    return any(marker in lowered for marker in SECOND_BRAIN_MARKERS)


def refuse_protected(path: str | Path, *, what: str) -> None:
    """Refuse ~/.ssh, secret stores, ~/Desktop and Second Brain paths."""
    text = str(path)
    if "\x00" in text or "\n" in text:
        raise ValidationError(f"{what}: path contains control characters")
    parts = [part.lower() for part in Path(text).parts]
    if any(part in SECRET_COMPONENTS for part in parts) or any(p.endswith(".keychain-db") for p in parts):
        raise ValidationError(f"{what}: {text} is a secret location (~/.ssh, Keychains, ...) and is refused")
    if ".." in Path(text).parts:
        raise ValidationError(f"{what}: path traversal is refused")
    home = real_home()
    try:
        resolved = Path(text).expanduser()
        resolved = resolved.parent.resolve() / resolved.name if resolved.parent.exists() else resolved
    except OSError:
        resolved = Path(text)
    for banned in (home / ".ssh", home / "Desktop"):
        if resolved == banned or banned in resolved.parents:
            raise ValidationError(f"{what}: {text} is under {banned} and SSHush never writes there")
    if is_second_brain_path(text):
        raise ValidationError(f"{what}: {text} belongs to Second Brain (sb-sync / sb-backup); SSHush leaves it alone")


def ask_confirmation(expected: str, typed: str | None) -> str:
    """Return the typed confirmation, prompting on a TTY. No TTY and no --confirm: preview only."""
    if typed is not None:
        return typed
    if sys.stdin.isatty():
        print(f"Type exactly to approve, or press Enter to cancel:\n  {expected}")
        try:
            return input("> ").strip()
        except EOFError:
            return ""
    raise SSHushError("preview_only", f"preview only. To apply, rerun with --confirm \"{expected}\"")
