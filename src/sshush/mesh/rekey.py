"""Replace a mesh key (0.6.0rc4): retire the old one, create a new one, with undo.

Keys are never deleted. Retiring writes the key id into key-status.json; the
old file stays in the state directory. Undo un-retires the old key and retires
the new one. If a block with the old key was already installed on another Mac,
the preview says so: re-run `sshush mesh authkeys install` there afterwards.
"""

from __future__ import annotations

import getpass
import sys
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from sshush.errors import SSHushError, ValidationError
from sshush.mesh.common import now_iso, read_json, write_json
from sshush.mesh.fleet import load_mesh, require_this
from sshush.mesh.meshplan import PURPOSES, UNATTENDED, active_key, key_status_path

NO_PASSPHRASE = "NO PASSPHRASE"


def rekey_dir(root: Path) -> Path:
    return root / "rekeys"


def _set_retired(root: Path, add: list[str], remove: list[str]) -> None:
    status = read_json(key_status_path(root), {"retired": []})
    retired = [k for k in status.get("retired", []) if k not in remove]
    retired += [k for k in add if k not in retired]
    status["retired"] = retired
    write_json(key_status_path(root), status)


def installed_hosts(backend: Any, key: dict[str, Any]) -> list[str]:
    """Macs where a block from this Mac that may contain ``key`` was installed and not removed since."""
    state: dict[str, bool] = {}
    for job in backend.jobs.list_jobs():
        if job["action"] != "authkeys.block" or job["status"] != "succeeded":
            continue
        payload = job.get("payload") or {}
        dst = str(payload.get("dst_name", ""))
        if not dst:
            continue
        if payload.get("mode") == "remove":
            state[dst] = False
            continue
        ids = payload.get("key_ids")
        # Jobs from before rc4 carry no key ids: count them if they ran after the key existed.
        contains = key["id"] in ids if isinstance(ids, list) else str(job.get("created_at", "")) >= str(key["created_at"])
        state[dst] = contains
    return sorted(d for d, on in state.items() if on)


def _warn(backend: Any, key: dict[str, Any], what: str) -> str:
    hosts = installed_hosts(backend, key)
    if not hosts:
        return f"  {what} is not in any installed authorized_keys block (no install recorded from this Mac).\n"
    return (f"  WARNING: an authorized_keys block with {what} was installed on: {', '.join(hosts)}.\n"
            "  After this, re-run on each: sshush mesh authkeys install --to <mac>\n"
            "  (the old key keeps working there until that block is replaced).\n")


def rekey_preview(backend: Any, purpose: str, *, no_passphrase: bool) -> tuple[dict[str, Any], str]:
    if purpose not in PURPOSES:
        raise ValidationError("purpose must be one of: " + ", ".join(PURPOSES))
    this = require_this(load_mesh(backend.paths.root))
    old = active_key(backend, purpose)
    if old is None:
        raise ValidationError(f"no active {purpose} key: run `sshush mesh keys` to create it")
    payload = {"action": "key.rekey", "purpose": purpose, "this": this, "old_key_id": old["id"],
               "old_fingerprint": old["fingerprint"], "no_passphrase": bool(no_passphrase)}
    new_mode = ("passphrase-free" if no_passphrase else "protected by a passphrase")
    if purpose in UNATTENDED and not no_passphrase:
        new_mode += " (note: unattended tasks cannot use a protected key)"
    text = (f"Replace the {purpose} key on {this}\n"
            f"  retire  {old['fingerprint']} ({'has a passphrase' if old['has_passphrase'] else 'passphrase-free'});"
            " the file is kept, never deleted\n"
            f"  create  a new ed25519 {purpose} key in the state directory (0600), {new_mode}\n"
            + _warn(backend, old, "the old key")
            + "  Undo: sshush mesh rekey --undo <rekey id> (un-retires the old key, retires the new one).\n")
    return payload, text


def apply_rekey(backend: Any, payload: dict[str, Any], passphrase: str | None) -> dict[str, Any]:
    """Run an approved rekey. ``passphrase`` None means passphrase-free (only if the payload says so)."""
    live = active_key(backend, payload["purpose"])
    if live is None or live["id"] != payload["old_key_id"]:
        raise SSHushError("plan_drift", "the active key changed after the preview; preview again")
    if payload["no_passphrase"] != (passphrase is None):
        raise ValidationError("the passphrase choice does not match the preview; nothing changed")
    root = backend.paths.root
    _set_retired(root, [payload["old_key_id"]], [])
    try:
        record = backend.generate_key(payload["purpose"], f"sshush-{payload['this']}-{payload['purpose']}",
                                      passphrase=passphrase, confirm_empty=passphrase is None)
    except Exception:
        _set_retired(root, [], [payload["old_key_id"]])  # nothing half done: the old key is active again
        raise
    finally:
        passphrase = None
    rid = "rk_" + uuid.uuid4().hex[:12]
    row = {"id": rid, "purpose": payload["purpose"], "old_key_id": payload["old_key_id"], "new_key_id": record["id"],
           "new_fingerprint": record["fingerprint"], "new_has_passphrase": bool(record["has_passphrase"]),
           "at": now_iso(), "undone": False}
    rekey_dir(root).mkdir(mode=0o700, exist_ok=True)
    write_json(rekey_dir(root) / f"{rid}.json", row)
    backend.jobs.audit("key.rekey", {k: v for k, v in row.items() if k != "undone"})
    return row


def load_rekey(backend: Any, rid: str) -> dict[str, Any]:
    if not rid.startswith("rk_") or not rid[3:].isalnum():
        raise ValidationError("rekey id looks like rk_0123456789ab")
    path = rekey_dir(backend.paths.root) / f"{rid}.json"
    if not path.is_file():
        raise ValidationError(f"no rekey {rid}")
    return dict(read_json(path, {}))


def list_rekeys(backend: Any) -> list[dict[str, Any]]:
    folder = rekey_dir(backend.paths.root)
    return [dict(read_json(p, {})) for p in sorted(folder.glob("rk_*.json"))] if folder.exists() else []


def undo_preview(backend: Any, rid: str) -> tuple[dict[str, Any], str]:
    row = load_rekey(backend, rid)
    if row.get("undone"):
        raise ValidationError(f"{rid} was already undone")
    live = active_key(backend, row["purpose"])
    if live is None or live["id"] != row["new_key_id"]:
        raise ValidationError(f"the active {row['purpose']} key is no longer the one {rid} created; nothing to undo")
    new = backend.inventory.get_user_key(row["new_key_id"])
    old = backend.inventory.get_user_key(row["old_key_id"])
    payload = {"action": "key.rekey_undo", "rekey_id": rid, "purpose": row["purpose"],
               "old_key_id": row["old_key_id"], "new_key_id": row["new_key_id"]}
    text = (f"Undo {rid}: {row['purpose']}\n"
            f"  un-retire {old['fingerprint']} (the earlier key becomes active again)\n"
            f"  retire    {new['fingerprint']} (kept, never deleted)\n" + _warn(backend, new, "the new key"))
    return payload, text


def apply_undo(backend: Any, payload: dict[str, Any]) -> dict[str, Any]:
    row = load_rekey(backend, payload["rekey_id"])
    live = active_key(backend, row["purpose"])
    if row.get("undone") or live is None or live["id"] != row["new_key_id"]:
        raise SSHushError("plan_drift", "keys changed after the preview; preview again")
    _set_retired(backend.paths.root, [row["new_key_id"]], [row["old_key_id"]])
    row["undone"] = True
    write_json(rekey_dir(backend.paths.root) / f"{row['id']}.json", row)
    backend.jobs.audit("key.rekey_undo", {"id": row["id"], "purpose": row["purpose"]})
    return row


def ask_new_passphrase(label: str, *, tries: int = 3, ask: Callable[[str], str] | None = None,
                       confirm: Callable[[str], str] | None = None, say: Callable[[str], None] = print,
                       isatty: Callable[[], bool] | None = None) -> str | None:
    """Collect a new key's passphrase before anything is created.

    Returns the passphrase, or None when the user typed NO PASSPHRASE after an
    empty entry. Raises ValidationError (nothing created) after ``tries`` failed
    rounds or without a terminal. The passphrase never goes into argv or env.
    """
    ask = ask or getpass.getpass  # hidden input
    confirm = confirm or input  # the NO PASSPHRASE answer is not secret, so it is echoed
    if not (isatty or sys.stdin.isatty)():
        raise ValidationError(f"{label} asks for a passphrase: run in a terminal, or use the no-passphrase option")
    for _ in range(tries):
        first = ask(f"Passphrase for {label} (Enter for none): ")
        if first == "":
            say(f"An empty passphrase makes {label} passphrase-free: anyone who can read the key file can use it.")
            answer = confirm(f"Type {NO_PASSPHRASE} to confirm, or press Enter to type a passphrase: ").strip()
            if answer == NO_PASSPHRASE:
                return None
            continue
        if first != ask("Again: "):
            say("The two entries differ. Try again.")
            continue
        return first
    raise ValidationError(f"no passphrase decision for {label}; nothing was created")
