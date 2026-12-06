"""Saved preferences for one state directory.

A missing or unreadable file means the defaults. Only the allowlist below is
written. Passphrases, approval strings, and other fields are dropped.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sshush.fsutil import atomic_write, read_nofollow
from sshush.themes import DEFAULT, resolve
from sshush.validate import color_mode

TABS = (
    "tab-inventory",
    "tab-topology",
    "tab-enroll",
    "tab-keys",
    "tab-jobs",
    "tab-settings",
)
TOPOLOGY_MODES = ("2d", "text")
ALLOWLIST = (
    "theme",
    "ascii",
    "color_mode",
    "topology_mode",
    "sidebar_hidden",
    "active_tab",
    "theme_migrated_101",
)
# 1.1.0: keys kept only when present and valid (not part of ALLOWLIST or the defaults).
OPTIONAL = ("ops_host",)
# 1.1.0: optional Ops Centre host id for `sshush health --json` (only when the fleet's `this` is not one). Stored only
# when it is a valid id; it is not part of the defaults, so earlier settings files load exactly as before.
OPS_HOSTS = ("airhub", "alphapro", "airclient", "botmachine", "mediaserver")


def defaults() -> dict[str, Any]:
    return {
        "theme": DEFAULT,
        "ascii": False,
        "color_mode": "auto",
        "topology_mode": "2d",
        "sidebar_hidden": None,
        "active_tab": "tab-inventory",
        # 1.0.1: a fresh install starts on HUDdy, so it has nothing to migrate.
        "theme_migrated_101": True,
    }


def _flag(value: Any, fallback: bool) -> bool:
    if isinstance(value, bool):
        return value
    return fallback


def validate(raw: Any) -> dict[str, Any]:
    """Return only allowlisted preferences. Bad values become defaults."""
    out = defaults()
    if not isinstance(raw, dict):
        return out
    # 1.0.1: "huddy" and the legacy "gods-eye-hud" both load as HUDdy.
    out["theme"] = resolve(raw.get("theme", DEFAULT)) or DEFAULT
    out["ascii"] = _flag(raw.get("ascii"), False)
    try:
        out["color_mode"] = color_mode(str(raw.get("color_mode", "auto")))
    except Exception:
        out["color_mode"] = "auto"
    mode = raw.get("topology_mode", "2d")
    out["topology_mode"] = mode if mode in TOPOLOGY_MODES else "2d"
    if "sidebar_hidden" not in raw:
        out["sidebar_hidden"] = None
    else:
        out["sidebar_hidden"] = raw["sidebar_hidden"] if isinstance(raw["sidebar_hidden"], bool) else None
    tab = raw.get("active_tab", "tab-inventory")
    out["active_tab"] = tab if tab in TABS else "tab-inventory"
    # 1.0.1: a settings file written before 1.0.1 has no flag, so it is migrated once (``Settings.migrate_theme``).
    out["theme_migrated_101"] = raw.get("theme_migrated_101") is True
    host = raw.get("ops_host")
    if isinstance(host, str) and host.strip().lower() in OPS_HOSTS:
        out["ops_host"] = host.strip().lower()
    return out


class Settings:
    def __init__(self, path: Path) -> None:
        self.path = path

    def exists(self) -> bool:
        return self.path.exists() and not self.path.is_symlink()

    def load(self) -> dict[str, Any]:
        if not self.path.exists():
            return defaults()
        if self.path.is_symlink():
            from sshush.errors import SSHushError

            raise SSHushError("symlink_refused", "settings file is a symlink")
        try:
            raw = json.loads(read_nofollow(self.path).decode("utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            return defaults()
        return validate(raw)

    def migrate_theme(self) -> bool:
        """1.0.1, once per settings file: a file saved by 1.0.0 or earlier (no ``theme_migrated_101``) is switched to
        HUDdy and flagged, so every later theme choice is kept. A missing file (fresh install) already defaults to
        HUDdy and is not created. Returns True only when the switch happened. Local file only, no network."""
        if not self.exists():
            return False
        if self.load()["theme_migrated_101"]:
            return False
        self.save({"theme": DEFAULT, "theme_migrated_101": True})
        return True

    def save(self, updates: dict[str, Any]) -> dict[str, Any]:
        if self.path.is_symlink():
            from sshush.errors import SSHushError

            raise SSHushError("symlink_refused", "settings file is a symlink")
        current = self.load() if self.path.exists() else defaults()
        merged = dict(current)
        for key, value in updates.items():
            if key in ALLOWLIST or key in OPTIONAL:
                merged[key] = value
        clean = validate(merged)
        stored = {key: value for key, value in clean.items() if value is not None or key != "sidebar_hidden"}
        payload = json.dumps(stored, indent=2, sort_keys=True) + "\n"
        atomic_write(self.path, payload.encode("utf-8"), 0o600)
        return clean
