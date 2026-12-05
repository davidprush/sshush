"""SSHush 1.1.1: ``keys retire`` and ``keys copy-public``. Preview, exact typed phrase, then act.

Retire marks a key in ``key-status.json`` (the file is kept, never deleted) and is recorded as a change so
``sshush undo apply`` un-retires it. Copy-public places the public key line on the clipboard after approval;
stdout, stderr and JSON never contain key text, and the private key file is never opened.
"""
from __future__ import annotations

import json
import sys
from typing import Any

from sshush.errors import SSHushError, ValidationError
from sshush.mesh.changeset import ChangePlan, FileChange, apply_plan
from sshush.mesh.common import read_json
from sshush.mesh.gate import approve, confirmation_for
from sshush.mesh.meshplan import active_key, key_status_path, retired_keys
from sshush.mesh.rekey import installed_hosts

RETIRE_SCHEMA = "sshush-keys-retire/1"
COPY_SCHEMA = "sshush-keys-copy/1"


def find_by_fingerprint(backend: Any, fingerprint: str) -> dict[str, Any]:
    wanted = fingerprint.strip()
    for row in backend.inventory.list_user_keys():
        if str(row.get("fingerprint", "")) == wanted:
            return dict(row)
    raise ValidationError(f"unknown key fingerprint {wanted}; nothing was changed")


def _status_new_bytes(root: Any, key_id: str) -> bytes:
    status = read_json(key_status_path(root), {"retired": []})
    if not isinstance(status, dict):
        status = {"retired": []}
    retired = [k for k in status.get("retired", []) if k != key_id]
    retired.append(key_id)
    status["retired"] = retired
    return (json.dumps(status, indent=2, sort_keys=True) + "\n").encode("utf-8")


def retire_preview(backend: Any, fingerprint: str) -> tuple[dict[str, Any], str, ChangePlan, str]:
    """Build the preview. Refuses (raises) for unknown, already retired, or the only active installed key."""
    row = find_by_fingerprint(backend, fingerprint)
    fp = str(row["fingerprint"])
    purpose = str(row["purpose"])
    retired = retired_keys(backend.paths.root)
    if row["id"] in retired:
        raise ValidationError(f"{fp} is already retired; nothing was changed")
    hosts = installed_hosts(backend, row)
    current_active = active_key(backend, purpose)
    is_active = current_active is not None and current_active["id"] == row["id"]
    others = [
        key for key in backend.inventory.list_user_keys()
        if key["purpose"] == purpose and key["id"] not in retired and key["id"] != row["id"]
    ]
    if not others and hosts:
        raise ValidationError(
            f"{fp} is the only active {purpose} key and is installed on {', '.join(hosts)}; "
            f"use `sshush mesh rekey --purpose {purpose}` instead. Nothing was changed."
        )
    payload = {"action": "key.retire", "fingerprint": fp, "key_id": row["id"], "purpose": purpose}
    phrase = confirmation_for(payload)
    where = ", ".join(hosts) if hosts else "none"
    text = (
        f"Retire key {fp}\n"
        f"  purpose: {purpose}\n"
        f"  active key for this purpose: {'yes' if is_active else 'no'}\n"
        f"  installed on (from SSHush records): {where}\n"
        "  the key file is kept and never deleted; it stops being used for new installs and the client fragment\n"
        "  after you re-run `sshush mesh authkeys install` / `sshush mesh config`.\n"
        "  Undo: sshush undo apply <change_id> (APPROVE UNDO <id>) un-retires it.\n"
        f"Type exactly: {phrase}\n"
    )
    plan = ChangePlan(
        kind="key.retire",
        title=f"Retire {fp}",
        changes=[FileChange(
            key_status_path(backend.paths.root),
            _status_new_bytes(backend.paths.root, row["id"]),
            0o600,
            note="key-status.json; key files are not touched",
        )],
        allow_state_root=backend.paths.root,
    )
    return payload, text, plan, phrase


def retire_apply(backend: Any, payload: dict[str, Any], preview: str, plan: ChangePlan, typed: str) -> str:
    approve(backend, payload, preview, typed)
    result = apply_plan(backend.paths.root, plan, plan.payload())
    return str(result["id"])


def retire_main(backend: Any, fingerprint: str, *, confirm: str | None, as_json: bool) -> int:
    try:
        payload, text, plan, phrase = retire_preview(backend, fingerprint)
    except (ValidationError, SSHushError) as exc:
        return _refused("retire", fingerprint, exc, as_json)
    if confirm is None:
        return _preview_out(text, {
            "schema": RETIRE_SCHEMA, "fingerprint": payload["fingerprint"], "purpose": payload["purpose"],
            "status": "preview", "phrase": phrase,
        }, as_json)
    try:
        change_id = retire_apply(backend, payload, text, plan, confirm)
    except (ValidationError, SSHushError) as exc:
        return _refused("retire", fingerprint, exc, as_json, purpose=payload["purpose"])
    done = {
        "schema": RETIRE_SCHEMA, "fingerprint": payload["fingerprint"], "purpose": payload["purpose"],
        "status": "done", "change_id": change_id,
    }
    if as_json:
        sys.stdout.write(json.dumps(done, sort_keys=False) + "\n")
    else:
        sys.stdout.write(text)
        sys.stdout.write(f"retired {payload['fingerprint']}. Undo: sshush undo apply {change_id}\n")
    return 0


def copy_preview(backend: Any, fingerprint: str) -> tuple[dict[str, Any], str, str]:
    row = find_by_fingerprint(backend, fingerprint)
    public = str(row.get("public_text") or "").strip()
    if not public or not public.startswith("ssh-"):
        raise ValidationError("no public key text is on file for this key; nothing was copied")
    payload = {"action": "key.copy_public", "fingerprint": str(row["fingerprint"]), "purpose": str(row["purpose"])}
    phrase = confirmation_for(payload)
    text = (
        f"Copy the public key for {row['fingerprint']} ({row['purpose']}) to the clipboard.\n"
        "  one line, public only; the private key is never read.\n"
        f"Type exactly: {phrase}\n"
    )
    return payload, text, public


def copy_apply(backend: Any, payload: dict[str, Any], preview: str, typed: str, public: str) -> None:
    approve(backend, payload, preview, typed)
    from sshush.ui.tools06 import copy_public_text

    if not copy_public_text(public):
        raise SSHushError(
            "clipboard",
            "could not copy to the clipboard (no pbcopy and no tty for OSC 52); nothing was printed",
        )


def copy_main(backend: Any, fingerprint: str, *, confirm: str | None, as_json: bool) -> int:
    try:
        payload, text, public = copy_preview(backend, fingerprint)
    except (ValidationError, SSHushError) as exc:
        return _refused("copy-public", fingerprint, exc, as_json)
    if confirm is None:
        return _preview_out(text, {
            "schema": COPY_SCHEMA, "fingerprint": payload["fingerprint"], "purpose": payload["purpose"],
            "copied": False, "status": "preview", "phrase": confirmation_for(payload),
        }, as_json)
    try:
        copy_apply(backend, payload, text, confirm, public)
    except (ValidationError, SSHushError) as exc:
        return _refused(
            "copy-public", fingerprint, exc, as_json, purpose=payload["purpose"], extra={"copied": False},
        )
    done = {"schema": COPY_SCHEMA, "fingerprint": payload["fingerprint"], "purpose": payload["purpose"],
            "copied": True}
    if as_json:
        sys.stdout.write(json.dumps(done, sort_keys=False) + "\n")
    else:
        sys.stdout.write(f"copied public key for {payload['fingerprint']} ({payload['purpose']})\n")
    return 0


def _refused(
    verb: str,
    fingerprint: str,
    exc: Exception,
    as_json: bool,
    purpose: str = "",
    extra: dict[str, Any] | None = None,
) -> int:
    message = getattr(exc, "message", str(exc))
    if as_json:
        body: dict[str, Any] = {
            "schema": RETIRE_SCHEMA if verb == "retire" else COPY_SCHEMA,
            "fingerprint": fingerprint,
            "purpose": purpose,
            "status": "refused",
        }
        if extra:
            body.update(extra)
        sys.stdout.write(json.dumps(body, sort_keys=False) + "\n")
    print(f"sshush keys {verb}: {message}", file=sys.stderr)
    return 1


def _preview_out(text: str, body: dict[str, Any], as_json: bool) -> int:
    if as_json:
        sys.stdout.write(json.dumps(body, sort_keys=False) + "\n")
        return 0
    sys.stdout.write(text)
    print(f'Preview only. To apply: --confirm "{body["phrase"]}"', file=sys.stderr)
    return 3
