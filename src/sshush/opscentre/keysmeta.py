"""``sshush keys --json``: metadata for every key SSHush generated (envelope ``sshush-keys/1``, Spec 2.1 §6.7, §8).

Metadata only. Fields are built from an allowlist, so private key text, PEM / OpenSSH headers, passphrases,
``private_path``, ``public_text`` and key blobs are never copied in; the result is then scrubbed with ``ops_core``
and refused outright if anything secret-like is still found. Copying a public key stays a later Keys-card action.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sshush import __version__

SCHEMA = "sshush-keys/1"
ET = ZoneInfo("America/New_York")
FIELDS = ("id", "purpose", "type", "fingerprint", "comment", "created_at", "has_passphrase", "retired",
          "installed_on", "age_s", "rekey_pending")


class KeysRefused(Exception):
    """The output still held something secret-like after scrubbing; nothing is printed."""


def _when(text: Any) -> datetime:
    try:
        when = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return datetime.fromtimestamp(0, UTC)
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _type(public_text: Any) -> str:
    first = str(public_text or "").split(" ", 1)[0]
    return first[len("ssh-"):] if first.startswith("ssh-") else "unknown"


def _pending(backend: Any, key: dict[str, Any], rekeys: list[dict[str, Any]]) -> str | bool:
    """The rekey id whose new key (``key``) is not yet installed everywhere the old key was, else False."""
    from sshush.mesh.rekey import installed_hosts

    for row in rekeys:
        if row.get("new_key_id") != key["id"] or row.get("undone"):
            continue
        try:
            old = backend.inventory.get_user_key(str(row.get("old_key_id", "")))
        except Exception:
            continue
        if set(installed_hosts(backend, old)) - set(installed_hosts(backend, key)):
            return str(row.get("id", "")) or True
    return False


def keys_payload(backend: Any, now: datetime | None = None) -> dict[str, Any]:
    from ops_core import scan_obj, scrub_obj

    from sshush.mesh.meshplan import retired_keys
    from sshush.mesh.rekey import installed_hosts, list_rekeys

    moment = now or datetime.now(UTC)
    retired = retired_keys(backend.paths.root)
    rekeys = list_rekeys(backend)
    items = []
    for row in backend.inventory.list_user_keys():
        created = _when(row.get("created_at"))
        item = {
            "id": str(row["id"]),
            "purpose": str(row["purpose"]),
            "type": _type(row.get("public_text")),
            "fingerprint": str(row["fingerprint"]),
            "comment": str(row.get("comment") or ""),
            "created_at": created.astimezone(ET).isoformat(timespec="seconds"),
            "has_passphrase": bool(row.get("has_passphrase")),
            "retired": row["id"] in retired,
            "installed_on": installed_hosts(backend, row),
            "age_s": max(0, int((moment - created).total_seconds())),
            "rekey_pending": _pending(backend, row, rekeys),
        }
        items.append({k: item[k] for k in FIELDS})
    envelope = {"schema": SCHEMA, "app": "sshush", "version": __version__,
                "checked_at": moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "keys": items, "n_keys": len(items)}
    clean, _found = scrub_obj(envelope)
    if scan_obj(clean):
        raise KeysRefused("keys output refused: secret-like content remained after scrubbing")
    result: dict[str, Any] = clean
    return result


def main(backend: Any) -> int:
    try:
        payload = keys_payload(backend)
    except KeysRefused as exc:
        print(f"sshush keys: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps(payload, indent=2, sort_keys=False) + "\n")
    return 0
