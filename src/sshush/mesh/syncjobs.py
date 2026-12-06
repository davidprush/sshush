"""Phase 4: sync assignments (decision S-2: rsync is the engine).

An assignment says: this folder, whose source of truth is <source>, is pushed
to <members>, over Thunderbolt first and the LAN second, on a schedule, with
these excludes. Rules enforced here, not just documented:
  * Second Brain paths and secret names are refused (sb-sync / sb-backup own them).
  * A receive-only member (S-4) is never a source. An inventory-only member (S-3) is never a member.
  * No --delete unless the assignment says so and that was approved.
  * Every run keeps overwritten files in <dest>/.sshush-versions/run-<id>/ (rsync
    --backup-dir), and records the files it created, so `sshush sync revert` can undo it.
"""

from __future__ import annotations

import re
import shlex
import threading
from pathlib import Path
from typing import Any

from sshush.errors import SSHushError, ValidationError
from sshush.mesh.changeset import ChangePlan, FileChange
from sshush.mesh.common import (
    SECOND_BRAIN_PREFIXES,
    digest,
    now_iso,
    read_json,
    refuse_protected,
    state_dir,
    write_json,
)
from sshush.mesh.fleet import FULL, INVENTORY_ONLY, RECEIVE_ONLY, fleet_entry, load_mesh, member, require_this
from sshush.ops import sync as syncop

_ID = re.compile(r"^[a-z][a-z0-9-]{0,31}$")


def table_path(root: Path) -> Path:
    return root / "sync-assignments.json"


def load_table(root: Path) -> dict[str, Any]:
    table: dict[str, Any] = read_json(table_path(root), {"version": 1, "assignments": {}})
    return table


def validate_assignment(backend: Any, item: dict[str, Any]) -> dict[str, Any]:
    if not _ID.fullmatch(str(item.get("id", ""))):
        raise ValidationError("assignment id: lowercase letters, digits and dashes, starting with a letter")
    source = fleet_entry(backend, str(item["source"]))
    if source["role"] != FULL:
        raise ValidationError(f"{source['display']} is {source['role']}: it can never be a sync source")
    members = []
    for name in item.get("members", []):
        entry = fleet_entry(backend, name)
        if entry["role"] == INVENTORY_ONLY:
            raise ValidationError(f"{entry['display']} is inventory only (S-3) and cannot be a sync member")
        if entry["name"] == source["name"]:
            raise ValidationError("the source cannot also be a member")
        members.append(entry["name"])
    if not members:
        raise ValidationError("name at least one member")
    paths = {}
    for key in ("local_path", "remote_path"):
        value = str(item.get(key) or "")
        syncop.validate_path(value)
        refuse_protected(value, what="sync path")
        if any(p.startswith(value.rstrip("/") + "/") or p == value.rstrip("/") for p in SECOND_BRAIN_PREFIXES):
            raise ValidationError(f"{value} contains a Second Brain folder; sync a narrower folder")
        paths[key] = value.rstrip("/") or "/"
    if paths["local_path"] == "/" or paths["remote_path"] == "/":
        raise ValidationError("refusing to sync the whole disk")
    excludes = syncop.validate_patterns(list(item.get("excludes") or []))
    schedule = item.get("schedule") or {}
    if schedule and not (
        (set(schedule) == {"every_minutes"} and 15 <= int(schedule["every_minutes"]) <= 1440)
        or (set(schedule) == {"hour", "minute"} and 0 <= int(schedule["hour"]) < 24 and 0 <= int(schedule["minute"]) < 60)
    ):
        raise ValidationError("schedule is every_minutes (15-1440) or hour+minute")
    return {
        "id": item["id"], "label": str(item.get("label") or item["id"])[:80], "source": source["name"],
        "members": members, "local_path": paths["local_path"], "remote_path": paths["remote_path"],
        "excludes": excludes, "delete": bool(item.get("delete", False)), "schedule": schedule,
        "paths": ["tb", "lan"],
    }


def assign_plan(backend: Any, item: dict[str, Any] | None, *, remove: str = "") -> ChangePlan:
    table = load_table(backend.paths.root)
    notes = []
    if remove:
        if remove not in table["assignments"]:
            raise ValidationError(f"no assignment {remove}")
        table["assignments"].pop(remove)
        title = f"Remove sync assignment {remove} (files already copied stay where they are)"
    else:
        assert item is not None
        clean = validate_assignment(backend, item)
        title = f"Sync assignment {clean['id']}: {clean['source']} -> {', '.join(clean['members'])}"
        if clean["delete"]:
            notes.append("DELETION IS ON for this assignment: files missing on the source are removed on members"
                         " (they are kept in .sshush-versions first).")
        shared = [m for m in clean["members"] if fleet_entry(backend, m)["role"] == RECEIVE_ONLY]
        if shared:
            notes.append(f"{', '.join(shared)} is receive-only and may be shared with other accounts or bots:"
                         " assign only folders that are not private.")
        notes.append("Secret names (.ssh, keys, .env, tokens, Keychains) are always excluded.")
        table["assignments"][clean["id"]] = clean
    text = __import__("json").dumps(table, indent=2, sort_keys=True) + "\n"
    return ChangePlan(kind="sync.assign", title=title,
                      changes=[FileChange(table_path(backend.paths.root), text.encode(), 0o600)],
                      notes=notes, allow_state_root=backend.paths.root)


def get_assignment(backend: Any, assignment_id: str) -> dict[str, Any]:
    table = load_table(backend.paths.root)
    if assignment_id not in table["assignments"]:
        raise ValidationError(f"no assignment {assignment_id}; see `sshush sync list`")
    return validate_assignment(backend, table["assignments"][assignment_id])


def run_preview(backend: Any, assignment_id: str, to: str, *, passphrase: str | None = None, **net: Any) -> Any:
    """Dry-run itemize for one member, Thunderbolt first. Returns a Preview (or raises)."""
    from sshush.mesh.meshplan import active_key

    item = get_assignment(backend, assignment_id)
    mesh = load_mesh(backend.paths.root)
    this = require_this(mesh)
    if item["source"] != this:
        raise ValidationError(f"{assignment_id} is pushed from {item['source']}; run it there, not on {this}")
    if to not in item["members"]:
        raise ValidationError(f"{to} is not a member of {assignment_id}")
    key = active_key(backend, "mesh-sync")
    if key is None:
        raise ValidationError("no mesh-sync key yet: run `sshush mesh keys`")
    entry = member(mesh, to)
    reasons = []
    for path in item["paths"]:
        ep_id = entry.get("tb_endpoint_id") if path == "tb" else entry.get("lan_endpoint_id")
        if not ep_id:
            continue
        preview = backend.preview_sync(
            src_device_id=mesh["devices"][this]["device_id"], device_id=entry["device_id"], endpoint_id=ep_id,
            identity_key_id=key["id"], local_path=item["local_path"] + "/", remote_path=item["remote_path"],
            direction="push", excludes=item["excludes"] + [syncop.VERSIONS_DIR + "/"], delete=item["delete"],
            passphrase=passphrase,
        )
        if preview.executable:
            run_id = "run-" + digest([assignment_id, to, preview.payload["itemize_sha256"],
                                      preview.payload["content_sha256"]])[:12]
            preview.payload["backup_dir"] = f"{syncop.VERSIONS_DIR}/{run_id}"
            preview.text = (f"Assignment {assignment_id} ({item['label']}) to {to} over {path.upper()}\n"
                            + preview.text + f"Overwritten or deleted files are kept in {item['remote_path']}/"
                            f"{preview.payload['backup_dir']}. Undo: sshush sync revert {run_id}\n")
            return preview
        reasons.append(f"{path}: {preview.block_reason}")
    raise SSHushError("no_path", f"no usable path to {to}: " + "; ".join(reasons))


def record_run(backend: Any, assignment_id: str, to: str, preview: Any, job: dict[str, Any]) -> dict[str, Any]:
    created, updated, deleted = [], [], []
    for line in (preview.text or "").splitlines():
        parts = line.split(" ", 1)
        if len(parts) != 2:
            continue
        flags, rel = parts
        if flags.startswith("<f+++++++") or flags.startswith(">f+++++++"):
            created.append(rel)
        elif flags.startswith("<f") or flags.startswith(">f"):
            updated.append(rel)
        elif flags == "*deleting":
            deleted.append(rel.strip())
    run_id = preview.payload["backup_dir"].split("/")[-1]
    record = {
        "run_id": run_id, "assignment": assignment_id, "to": to, "job_id": job["id"], "status": job["status"],
        "remote_path": preview.payload["remote_path"].rstrip("/"), "backup_dir": preview.payload["backup_dir"],
        "device_id": preview.payload["device_id"], "endpoint_id": preview.payload["endpoint_id"],
        "created": created, "updated": updated, "deleted": deleted, "at": now_iso(), "reverted": False,
    }
    write_json(state_dir(backend.paths.root, "sync-runs") / f"{run_id}.json", record)
    return record


def load_run(backend: Any, run_id: str) -> dict[str, Any]:
    if not re.fullmatch(r"run-[0-9a-f]{12}", run_id):
        raise ValidationError("run id looks like run-0123456789ab")
    path = state_dir(backend.paths.root, "sync-runs") / f"{run_id}.json"
    if not path.exists():
        raise ValidationError(f"no run {run_id}; see `sshush sync runs`")
    run: dict[str, Any] = read_json(path, {})
    return run


REVERT_SCRIPT = r"""set -eu
IFS= read -r root; IFS= read -r bdir
case "$root" in /*) ;; *) echo "bad root" >&2; exit 2;; esac
case "$bdir" in .sshush-versions/run-*) ;; *) echo "bad backup dir" >&2; exit 2;; esac
cd "$root"
removed=0
while IFS= read -r rel; do
  [ "$rel" = END ] && break
  case "$rel" in ""|/*|..|../*|*/../*|*/..) echo "bad path" >&2; exit 2;; esac
  if [ -f "$rel" ] && [ ! -L "$rel" ]; then rm -f -- "$rel"; removed=$((removed+1)); fi
done
restored=0
if [ -d "$bdir" ]; then
  restored=$(cd "$bdir" && find . -type f | wc -l | tr -d ' ')
  cp -Rp "$bdir"/. ./
fi
echo "reverted removed=$removed restored=$restored kept=$bdir"
"""


def revert_preview(backend: Any, run_id: str) -> tuple[dict[str, Any], str]:
    run = load_run(backend, run_id)
    if run.get("reverted"):
        raise ValidationError(f"{run_id} was already reverted")
    mesh = load_mesh(backend.paths.root)
    this = require_this(mesh)
    from sshush.mesh.meshplan import active_key

    key = active_key(backend, "mesh-sync")
    if key is None:
        raise ValidationError("no mesh-sync key")
    payload = backend._read_payload(mesh["devices"][this]["device_id"], run["device_id"], run["endpoint_id"], "sync.revert")
    payload.update({"identity_key_id": key["id"], "run_id": run_id, "remote_path": run["remote_path"],
                    "backup_dir": run["backup_dir"], "created": run["created"]})
    lines = [f"Revert {run_id} ({run['assignment']} -> {run['to']}, {run['at']})",
             f"  remove {len(run['created'])} file(s) the run created:"]
    lines += [f"    {p}" for p in run["created"][:50]]
    lines.append(f"  restore {len(run['updated']) + len(run['deleted'])} file(s) from {run['backup_dir']}")
    lines.append("  The version folder is kept. Empty folders the run created are left in place.")
    return payload, "\n".join(lines) + "\n"


def run_revert(backend: Any, payload: dict[str, Any]) -> dict[str, Any]:
    from sshush.executors import ExecContext, _bind_address, _run_ssh
    from sshush.ssh import allocate_client_config, build_ssh_argv, release_client_config
    from sshush.stage2exec import _remote

    for rel in payload["created"]:
        if rel.startswith("/") or ".." in Path(rel).parts or "\n" in rel:
            raise SSHushError("unsafe_path", "a recorded path is not relative")
    job = backend.jobs.create_job(action="sync.revert", status="running",
                                  payload={k: v for k, v in payload.items() if k != "created"}, approval_id=None)
    ctx = ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), str(job["id"]))
    try:
        _d, _e, resolution, decision, discovery, identity, encrypted = _remote(ctx, payload)
        cfg_dir, config = allocate_client_config(backend.paths.known_hosts, identity, batch_mode=not encrypted)
        try:
            argv = build_ssh_argv(
                address=resolution.pinned, port=int(payload["port"]), user=str(payload["username"]),
                config_path=config, host_alias_value=str(payload["host_alias"]),
                bind_address=_bind_address(discovery, decision.interface, resolution.pinned),
                remote_command="/bin/sh -c " + shlex.quote(REVERT_SCRIPT), batch_mode=not encrypted,
            )
            data = payload["remote_path"] + "\n" + payload["backup_dir"] + "\n" + "".join(r + "\n" for r in payload["created"]) + "END\n"
            done = _run_ssh(ctx, argv, encrypted=encrypted, identity_file=identity, timeout=60, stdin=data.encode())
        finally:
            release_client_config(cfg_dir)
    except SSHushError as exc:
        failed: dict[str, Any] = backend.jobs.finish(str(job["id"]), "failed", error_code=exc.code, error_message=exc.message)
        return failed
    out = done.stdout.decode("utf-8", "replace").strip()
    if done.returncode != 0 or not out.startswith("reverted"):
        err = (done.stderr.decode("utf-8", "replace").strip().splitlines() or ["revert failed"])[-1]
        refused: dict[str, Any] = backend.jobs.finish(str(job["id"]), "failed", error_code="revert_failed", error_message=err[:200])
        return refused
    path = state_dir(backend.paths.root, "sync-runs") / f"{payload['run_id']}.json"
    run = read_json(path, {})
    run["reverted"] = True
    write_json(path, run)
    finished: dict[str, Any] = backend.jobs.finish(str(job["id"]), "succeeded", error_message=out)
    return finished
