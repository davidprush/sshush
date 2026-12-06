"""SSHush 1.1.1: ``mesh ops-act`` — switch the ops-act forced command between act-gate and act.

The allowed commands stay ``act-gate`` and ``act``. Option strings use the destination home's
absolute ``.local/bin/ops-agent`` (1.1.2). Persisted per destination in
``ops-act.json`` (mode 0600, no key text) so a later ``mesh authkeys install`` regenerates the same command.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from sshush.errors import SSHushError, ValidationError
from sshush.keys import parse_public_key
from sshush.mesh.changeset import (
    ChangePlan,
    FileChange,
    apply_plan,
    apply_undo,
    record_empty_change,
    undo_root,
)
from sshush.mesh.common import digest, write_json
from sshush.mesh.gate import approve, confirmation_for
from sshush.mesh.meshplan import (
    OPS_ACT_COMMANDS,
    _marked_lines,
    active_key,
    begin_mark,
    block_plan,
    end_mark,
    load_ops_act_commands,
    ops_act_command,
    ops_act_state_path,
    probe_destination,
    run_block,
)
from sshush.mesh.opsagent import (
    inspect_ops_agent,
    is_bare_ops_option,
    ops_agent_option,
    parse_ops_option,
    validate_dest_home,
)

SCHEMA = "sshush-ops-act/1"


def _commands_bytes(root: Path, dst: str, command: str) -> bytes:
    commands = load_ops_act_commands(root)
    if command == "act-gate":
        commands.pop(dst, None)  # default: omit so a missing file also means act-gate
    else:
        commands[dst] = command
    body = {"commands": dict(sorted(commands.items()))}
    return (json.dumps(body, indent=2, sort_keys=True) + "\n").encode("utf-8")


def _dest_context(
    backend: Any,
    dst: str,
    *,
    via: str = "lan",
    bootstrap_key: str = "",
    dest_home: str = "",
    passphrase: str | None = None,
    runner: Any = None,
) -> tuple[str, bool, str, str | None]:
    """Return (dest_home, agent_present, warning, existing authorized_keys text).

    The text is what the destination probe really saw (``""`` for an empty or missing file). It is ``None``
    only when the caller supplied ``dest_home`` and no remote probe was made.
    """
    if dest_home:
        home = validate_dest_home(dest_home)
        present, warning = inspect_ops_agent(home)
        return home, present, warning, None
    probe: dict[str, Any] = {}
    payload, _ = block_plan(
        backend, dst, mode="install", bootstrap_key=bootstrap_key, endpoint=via, probe_out=probe,
    )
    home = str(payload.get("dest_home") or "")
    if not home:
        home, present, warning, old = probe_destination(
            backend, payload, passphrase=passphrase, runner=runner,
        )
        return home, present, warning, old
    warning = str(probe.get("warning") or "")
    if not warning and not payload.get("agent_present"):
        warning = (
            f"ops-agent is not present (or not a usable executable) at {home}/.local/bin/ops-agent; "
            "the forced-command line will still be written"
        )
    return home, bool(payload.get("agent_present")), warning, str(probe.get("old_block") or "")


def _remote_ops_act_options(old_ak: str, source: str) -> list[str]:
    """The option strings of the ops-act lines inside this source's marked block of the remote file."""
    options: list[str] = []
    for raw in _marked_lines(old_ak, source):
        if raw.endswith(":ops-act") and " ssh-ed25519 " in raw:
            options.append(raw.split(" ssh-ed25519 ", 1)[0])
    return options


def preview(
    backend: Any,
    dst: str,
    command: str,
    *,
    via: str = "lan",
    bootstrap_key: str = "",
    dest_home: str = "",
) -> tuple[dict[str, Any], str, ChangePlan, str, bool]:
    dst = dst.strip()
    if command not in OPS_ACT_COMMANDS:
        raise ValidationError(
            f"--command must be exactly one of: {', '.join(OPS_ACT_COMMANDS)} (nothing was changed)"
        )
    key = active_key(backend, "ops-act")
    if key is None:
        raise ValidationError("no ops-act key yet: run `sshush mesh ops-keys` first; nothing was changed")
    parsed = parse_public_key(str(key["public_text"]))
    fingerprint = parsed.fingerprint
    current = ops_act_command(backend.paths.root, dst)
    home, agent_present, warning, old_ak = _dest_context(
        backend, dst, via=via, bootstrap_key=bootstrap_key, dest_home=dest_home,
    )
    current_opt = ops_agent_option(home, current)
    new_opt = ops_agent_option(home, command)
    already = current == command
    # Reuse the existing install planner so policy, pin, and mesh-admin checks stay the same.
    # Persist is planned locally first; block_plan below uses current state for its digest. The apply
    # path persists, then installs with the new command.
    source_payload, _install_text = block_plan(
        backend, dst, mode="install", bootstrap_key=bootstrap_key, endpoint=via,
        dest_home=home, agent_present=agent_present,
    )
    this = source_payload["source"]
    migrating = False
    if old_ak is not None:
        # The remote file was really read: an already-set command is a no-op only when every ops-act line in
        # SSHush's marked block is already in the exact absolute form. A bare 1.1.1 name (or a missing or
        # different line) is a change: preview, typed approval, recorded change, undo.
        remote = _remote_ops_act_options(old_ak, this)
        if remote and (is_bare_ops_option(remote[0]) or parse_ops_option(remote[0]) is not None):
            current_opt = remote[0]
        migrating = bool(remote) and any(is_bare_ops_option(opt) for opt in remote)
        if already and not (remote and all(opt == new_opt for opt in remote)):
            already = False
    body = {
        "dst_name": dst,
        "current": current_opt,
        "new": new_opt,
        "command": command,
        "fingerprint": fingerprint,
        "via": via,
        "dest_home": home,
    }
    payload = {
        "action": "ops.act",
        "dst_name": dst,
        "plan_sha256": digest(body),
        "command": command,
        "via": via,
        "bootstrap_key": bootstrap_key,
        "fingerprint": fingerprint,
        "dest_home": home,
        "agent_present": agent_present,
    }
    phrase = confirmation_for(payload)
    text = (
        f"Set the ops-act forced command on {dst}\n"
        f"  key fingerprint: {fingerprint}\n"
        f"  current option: {current_opt}\n"
        f"  new option:     {new_opt}\n"
        f"  only the ops-act line inside {begin_mark(this)} … {end_mark(this)} changes.\n"
        "  every other line in the file is kept byte for byte (merge_block).\n"
        "  a backup of the previous block is taken on the destination first.\n"
        "  later `sshush mesh authkeys install` will regenerate this same command.\n"
    )
    if warning:
        text += f"  warning: {warning}\n"
    if already:
        text += "  already set; an approved run changes nothing.\n"
    else:
        if migrating:
            text += (
                "  the destination still has the 1.1.1 bare name; the approved run rewrites it to the "
                "absolute path.\n"
            )
        text += "  Undo: sshush undo apply <change_id> restores the previous line.\n"
        text += f"Type exactly: {phrase}\n"
    plan = ChangePlan(
        kind="ops.act",
        title=f"ops-act {command} on {dst}",
        changes=[FileChange(
            ops_act_state_path(backend.paths.root),
            _commands_bytes(backend.paths.root, dst, command),
            0o600,
            note="ops-act.json; no key text",
        )],
        allow_state_root=backend.paths.root,
    )
    return payload, text, plan, phrase, already


def apply(
    backend: Any,
    payload: dict[str, Any],
    preview_text: str,
    plan: ChangePlan,
    typed: str,
    *,
    passphrase: str | None = None,
    runner: Any = None,
) -> str:
    dst = str(payload["dst_name"])
    command = str(payload["command"])
    approve(backend, payload, preview_text, typed)
    if plan.effective:
        result = apply_plan(backend.paths.root, plan, plan.payload())
    else:  # same persisted command, remote migration only: still a recorded, undoable change
        result = record_empty_change(backend.paths.root, plan, plan.payload())
    change_id = str(result["id"])
    try:
        install_payload, _ = block_plan(
            backend, dst, mode="install", bootstrap_key=str(payload.get("bootstrap_key") or ""),
            endpoint=str(payload.get("via") or "lan"),
            dest_home=str(payload.get("dest_home") or ""),
            agent_present=payload.get("agent_present"),
        )
        run_block(backend, install_payload, passphrase=passphrase, runner=runner)
    except Exception:
        # Local persist must not outlive a failed remote write.
        apply_undo(backend.paths.root, change_id)
        raise
    # Sidecar so undo can restore the remote line after ops-act.json is rolled back.
    write_json(
        undo_root(backend.paths.root) / change_id / "ops-act-remote.json",
        {"dst": dst, "via": payload.get("via") or "lan", "command": command},
    )
    return change_id


def restore_remote(state_root: Path, info: dict[str, Any]) -> None:
    """After local undo has restored ops-act.json, re-install the previous command on the destination."""
    from sshush.backend import Backend

    dst = str(info.get("dst") or "")
    via = str(info.get("via") or "lan")
    if not dst:
        return
    backend = Backend(state_root)
    payload, _ = block_plan(backend, dst, mode="install", endpoint=via)
    run_block(backend, payload)


def main(
    backend: Any,
    dst: str,
    command: str,
    *,
    confirm: str | None,
    as_json: bool,
    via: str = "lan",
    bootstrap_key: str = "",
    passphrase: str | None = None,
    runner: Any = None,
) -> int:
    try:
        payload, text, plan, phrase, already = preview(
            backend, dst, command, via=via, bootstrap_key=bootstrap_key,
        )
    except (ValidationError, SSHushError) as exc:
        return _refused(dst, command, exc, as_json)
    current_opt = _option_from_text(text, "current option: ")
    new_opt = _option_from_text(text, "new option: ")
    body_base = {
        "schema": SCHEMA,
        "target": dst,
        "current": current_opt,
        "new": new_opt,
        "agent_present": bool(payload.get("agent_present")),
    }
    if already:
        if as_json:
            sys.stdout.write(json.dumps({**body_base, "status": "done", "noop": True}, sort_keys=False) + "\n")
        else:
            sys.stdout.write(text)
        return 0
    if confirm is None:
        if as_json:
            sys.stdout.write(json.dumps({**body_base, "status": "preview", "phrase": phrase}, sort_keys=False) + "\n")
            return 0
        sys.stdout.write(text)
        print(f'Preview only. To apply: --confirm "{phrase}"', file=sys.stderr)
        return 3
    try:
        change_id = apply(
            backend, payload, text, plan, confirm, passphrase=passphrase, runner=runner,
        )
    except (ValidationError, SSHushError) as exc:
        return _refused(dst, command, exc, as_json, current=current_opt, new=new_opt)
    done = {**body_base, "status": "done", "change_id": change_id}
    if as_json:
        sys.stdout.write(json.dumps(done, sort_keys=False) + "\n")
    else:
        sys.stdout.write(text)
        sys.stdout.write(f"ops-act on {dst} is now {command}. Undo: sshush undo apply {change_id}\n")
    return 0


def _option_from_text(text: str, prefix: str) -> str:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(prefix):
            return stripped[len(prefix):].strip()
    return ""


def _refused(
    dst: str,
    command: str,
    exc: Exception,
    as_json: bool,
    current: str = "",
    new: str = "",
) -> int:
    message = getattr(exc, "message", str(exc))
    if as_json:
        body = {
            "schema": SCHEMA,
            "target": dst,
            "current": current,
            "new": new,
            "status": "refused",
        }
        sys.stdout.write(json.dumps(body, sort_keys=False) + "\n")
    print(f"sshush mesh ops-act: {message}", file=sys.stderr)
    return 1
