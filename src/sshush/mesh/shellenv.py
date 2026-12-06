"""Phase 3: restore-path 1.3.0 folded in as the shell-env panel.

restore-path.sh ships inside SSHush unchanged (bash 3.2, reads old configs,
never runs them). SSHush adds: --check and --dry-run on any mesh Mac over SSH
(read-only, typed approval because it contacts a host), and a local apply
that snapshots every file restore-path may touch so `sshush undo` restores
them byte for byte. restore-path also keeps its own backups.
"""

from __future__ import annotations

import os
import shlex
import subprocess
import threading
from importlib import resources
from pathlib import Path
from typing import Any

from sshush.errors import SSHushError, ValidationError
from sshush.mesh.changeset import current_bytes, new_change_id, sha_bytes, undo_root
from sshush.mesh.common import digest, now_iso, write_json
from sshush.mesh.fleet import INVENTORY_ONLY, load_mesh, member, require_this

VERSION = "1.3.0"
TOUCHED = (".zshenv", ".zprofile", ".zshrc", ".config/terminal-setup/path.zsh", ".config/terminal-setup/env.zsh")


def script_bytes() -> bytes:
    return resources.files("sshush.data").joinpath("restore-path.sh").read_bytes()


def script_path() -> Path:
    path = Path(str(resources.files("sshush.data").joinpath("restore-path.sh")))
    return path


def _run_local(args: list[str], timeout: int = 120) -> tuple[int, str]:
    env = dict(os.environ)
    env["RP_DISPLAY_NAME"] = "sshush shellenv"
    env.pop("NO_COLOR", None)
    proc = subprocess.run(["/bin/bash", str(script_path()), *args, "--no-color"], capture_output=True, text=True,
                          timeout=timeout, env=env, stdin=subprocess.DEVNULL, check=False)
    return proc.returncode, (proc.stdout + proc.stderr)


def check_local() -> tuple[int, str]:
    return _run_local(["--check"])


def dry_run_local(all_env: bool = False) -> tuple[int, str]:
    return _run_local(["--dry-run"] + (["--all-env"] if all_env else []))


def _touched(home: Path) -> list[Path]:
    return [home / rel for rel in TOUCHED]


def apply_preview(all_env: bool = False) -> tuple[dict[str, Any], str]:
    home = Path(os.path.expanduser("~"))
    code, text = dry_run_local(all_env)
    if code not in (0, 1):
        raise SSHushError("restore_path_failed", "restore-path --dry-run failed:\n" + text[-2000:])
    state = {str(p): sha_bytes(current_bytes(p)) for p in _touched(home)}
    body = {"dry_run": text, "files": state, "all_env": all_env}
    payload = {"action": "change.apply", "kind": "shellenv.apply", "files": [], "plan_sha256": digest(body),
               "all_env": all_env}
    notes = ("\nSSHush snapshots " + ", ".join("~/" + t for t in TOUCHED)
             + " first; `sshush undo apply <id>` restores them exactly.\n")
    return payload, "restore-path " + VERSION + " dry run (nothing changed yet)\n" + text + notes


def apply_local(state_root: Path, payload: dict[str, Any]) -> dict[str, Any]:
    live, _ = apply_preview(bool(payload.get("all_env")))
    if live["plan_sha256"] != payload["plan_sha256"]:
        raise SSHushError("plan_drift", "your shell files changed after the preview; preview again")
    home = Path(os.path.expanduser("~"))
    before = {p: current_bytes(p) for p in _touched(home)}
    modes = {p: (p.stat().st_mode & 0o777 if p.exists() else None) for p in before}
    code, out = _run_local(["--yes"] + (["--all-env"] if payload.get("all_env") else []), timeout=300)
    change_id = new_change_id()
    folder = undo_root(state_root) / change_id
    folder.mkdir(mode=0o700)
    entries = []
    for index, (path, old) in enumerate(before.items()):
        new = current_bytes(path)
        if new == old:
            continue
        backup = None
        if old is not None:
            backup = f"{index:03d}.bak"
            from sshush.fsutil import atomic_write

            atomic_write(folder / backup, old, 0o600)
        entries.append({"path": str(path), "backup": backup, "before_sha256": sha_bytes(old),
                        "after_sha256": sha_bytes(new), "old_mode": modes[path]})
    write_json(folder / "manifest.json", {
        "id": change_id, "kind": "shellenv.apply", "title": "restore-path apply", "created_at": now_iso(),
        "entries": entries, "created_dirs": [], "undone": False, "complete": True, "exit_code": code,
    })
    return {"id": change_id, "changed": len(entries), "exit_code": code, "output": out}


# ----------------------------------------------------------- over SSH -----
def remote_preview(backend: Any, dst: str, mode: str) -> tuple[dict[str, Any], str]:
    if mode not in {"check", "dry-run"}:
        raise ValidationError("remote mode is check or dry-run; apply runs on that Mac itself")
    mesh = load_mesh(backend.paths.root)
    this = require_this(mesh)
    entry = member(mesh, dst)
    if entry["role"] == INVENTORY_ONLY:
        raise ValidationError(f"{dst} is inventory only (S-3)")
    from sshush.mesh.meshplan import active_key

    key = active_key(backend, "mesh-tasks") or active_key(backend, "mesh-admin")
    if key is None:
        raise ValidationError("no mesh key yet: run `sshush mesh keys`")
    payload = backend._read_payload(mesh["devices"][this]["device_id"], entry["device_id"], entry["lan_endpoint_id"],
                                    "shellenv.read")
    payload.update({"identity_key_id": key["id"], "dst_name": dst, "mode": mode,
                    "script_sha256": digest(script_bytes().decode("utf-8"))})
    text = (f"Run restore-path {VERSION} --{mode} on {dst} ({payload['address']}) over SSH.\n"
            "Read-only: --check and --dry-run change nothing. The script travels on stdin.\n")
    return payload, text


def run_remote(backend: Any, payload: dict[str, Any], *, passphrase: str | None = None) -> tuple[int, str]:
    from sshush.executors import ExecContext, _bind_address, _run_ssh
    from sshush.ssh import allocate_client_config, build_ssh_argv, release_client_config
    from sshush.stage2exec import _remote

    if payload["script_sha256"] != digest(script_bytes().decode("utf-8")):
        raise SSHushError("plan_drift", "the bundled script changed")
    job = backend.jobs.create_job(action="shellenv.read", status="running", payload=payload, approval_id=None)
    ctx = ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), str(job["id"]),
                      passphrase=passphrase)
    try:
        _d, _e, resolution, decision, discovery, identity, encrypted = _remote(ctx, payload)
        cfg_dir, config = allocate_client_config(backend.paths.known_hosts, identity, batch_mode=not encrypted)
        try:
            flag = "--check" if payload["mode"] == "check" else "--dry-run"
            argv = build_ssh_argv(
                address=resolution.pinned, port=int(payload["port"]), user=str(payload["username"]),
                config_path=config, host_alias_value=str(payload["host_alias"]),
                bind_address=_bind_address(discovery, decision.interface, resolution.pinned),
                remote_command="RP_DISPLAY_NAME=restore-path /bin/bash -s -- " + shlex.quote(flag) + " --no-color",
                batch_mode=not encrypted,
            )
            done = _run_ssh(ctx, argv, encrypted=encrypted, identity_file=identity, timeout=60, stdin=script_bytes())
        finally:
            release_client_config(cfg_dir)
    except SSHushError as exc:
        backend.jobs.finish(str(job["id"]), "failed", error_code=exc.code, error_message=exc.message)
        raise
    text = done.stdout.decode("utf-8", "replace") + done.stderr.decode("utf-8", "replace")
    status = "succeeded" if done.returncode == 0 else "failed"
    backend.jobs.finish(str(job["id"]), status, error_code=None if done.returncode == 0 else "check_reported",
                        error_message=f"exit {done.returncode}")
    return done.returncode, text
