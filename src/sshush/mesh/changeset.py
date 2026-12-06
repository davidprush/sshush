"""Local file change sets: preview (unified diff), typed approval, apply with
backup, and undo that restores byte-identical files.

A plan is recomputed from its inputs every time, so the same inputs give the
same digest and the confirmation typed in one command still matches when the
apply runs in the next. If any file changes between preview and apply, the
digest changes and the approval no longer matches (plan drift).
"""

from __future__ import annotations

import difflib
import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sshush.errors import SSHushError, ValidationError
from sshush.fsutil import atomic_write, read_nofollow
from sshush.mesh.common import digest, now_iso, read_json, refuse_protected, state_dir, write_json

ABSENT = "absent"
_PRIVATE_MARKERS = (b"-----BEGIN OPENSSH PRIVATE KEY-----", b"PRIVATE KEY-----", b"ghp_", b"github_pat_")


def new_change_id() -> str:
    import uuid

    return "chg_" + uuid.uuid4().hex[:12]


def sha_bytes(data: bytes | None) -> str:
    if data is None:
        return ABSENT
    return hashlib.sha256(data).hexdigest()


def plain_atomic_write(path: Path, data: bytes, mode: int) -> None:
    """Atomic replace that leaves the parent directory's permissions alone.

    fsutil.atomic_write makes its parent private, which is right for the state
    directory but would change ~/ or ~/Library/LaunchAgents. This one does not.
    """
    import tempfile

    if path.is_symlink():
        raise SSHushError("symlink_refused", "refusing to replace a symlink")
    if path.exists() and not path.is_file():
        raise SSHushError("not_a_file", "refusing to replace a non-file")
    fd, tmp_name = tempfile.mkstemp(prefix=".sshush-tmp-", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        os.write(fd, data)
        os.fchmod(fd, mode)
        os.fsync(fd)
        os.close(fd)
        fd = -1
        os.replace(tmp, path)
    except Exception:
        if fd >= 0:
            os.close(fd)
        tmp.unlink(missing_ok=True)
        raise


def current_bytes(path: Path) -> bytes | None:
    if path.is_symlink():
        raise SSHushError("symlink_refused", f"{path} is a symlink; SSHush does not write through symlinks")
    if not path.exists():
        return None
    if not path.is_file():
        raise ValidationError(f"{path} exists and is not a regular file")
    return read_nofollow(path, limit=4 * 1_048_576)


@dataclass
class FileChange:
    path: Path
    new: bytes | None  # None = remove the file
    mode: int = 0o600
    note: str = ""
    old: bytes | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        self.path = Path(self.path)
        if not self.path.is_absolute():
            raise ValidationError("change set paths must be absolute")
        if self.new is not None and any(marker in self.new for marker in _PRIVATE_MARKERS):
            raise ValidationError(f"{self.path.name}: content looks like a private key or token and is refused")
        self.old = current_bytes(self.path)

    @property
    def changed(self) -> bool:
        return self.old != self.new

    def as_payload(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "before_sha256": sha_bytes(self.old),
            "after_sha256": sha_bytes(self.new),
            "mode": self.mode,
        }


@dataclass
class ChangePlan:
    kind: str
    title: str
    changes: list[FileChange]
    notes: list[str] = field(default_factory=list)
    allow_state_root: Path | None = None

    def __post_init__(self) -> None:
        for change in self.changes:
            if self.allow_state_root is not None and _inside(change.path, self.allow_state_root):
                continue
            refuse_protected(change.path, what=self.kind)

    @property
    def effective(self) -> list[FileChange]:
        return [c for c in self.changes if c.changed]

    def payload(self) -> dict[str, Any]:
        files = [c.as_payload() for c in self.effective]
        body = {"kind": self.kind, "files": files}
        return {"action": "change.apply", "kind": self.kind, "files": files, "plan_sha256": digest(body)}

    def preview_text(self) -> str:
        lines = [self.title, "=" * len(self.title)]
        if not self.effective:
            lines.append("No changes: every file already matches. Nothing to approve.")
        for change in self.effective:
            lines.append(_describe(change))
        lines.extend(self.notes)
        if self.effective:
            lines.append("Every file that exists is backed up first. Undo restores the exact bytes.")
        return "\n".join(lines) + "\n"


def _inside(path: Path, root: Path) -> bool:
    try:
        Path(os.path.normpath(str(path))).relative_to(root.resolve())
        return True
    except ValueError:
        try:
            Path(os.path.normpath(str(path))).relative_to(root)
            return True
        except ValueError:
            return False


def _describe(change: FileChange) -> str:
    head = f"--- {change.path}" + (f"  ({change.note})" if change.note else "")
    if change.new is None:
        return head + "\n    remove file (backed up first)"
    if change.old is None:
        verb = "create"
    else:
        verb = "update"
    try:
        old_text = (change.old or b"").decode("utf-8").splitlines()
        new_text = change.new.decode("utf-8").splitlines()
    except UnicodeDecodeError:
        return head + f"\n    {verb} binary file ({len(change.new)} bytes)"
    diff = list(
        difflib.unified_diff(old_text, new_text, fromfile="current", tofile="proposed", lineterm="", n=2)
    )
    if len(diff) > 400:
        diff = diff[:400] + [f"... {len(diff) - 400} more diff lines"]
    return head + f"\n    {verb}\n" + "\n".join("    " + line for line in diff)


def undo_root(state_root: Path) -> Path:
    return state_dir(state_root, "undo")


def apply_plan(state_root: Path, plan: ChangePlan, approved_payload: dict[str, Any]) -> dict[str, Any]:
    """Apply exactly the approved plan. Re-checks every file before it writes."""
    live = plan.payload()
    if live["plan_sha256"] != approved_payload.get("plan_sha256"):
        raise SSHushError("plan_drift", "files changed after the preview; the approval no longer matches")
    change_id = new_change_id()
    folder = undo_root(state_root) / change_id
    folder.mkdir(mode=0o700)
    entries: list[dict[str, Any]] = []
    created_dirs: list[str] = []
    for index, change in enumerate(plan.effective):
        if sha_bytes(current_bytes(change.path)) != sha_bytes(change.old):
            raise SSHushError("plan_drift", f"{change.path} changed during apply; stopped before writing it")
        backup = None
        if change.old is not None:
            backup = folder / f"{index:03d}.bak"
            atomic_write(backup, change.old, 0o600)
        old_mode = None
        if change.path.exists():
            old_mode = change.path.stat().st_mode & 0o777
        if change.new is None:
            change.path.unlink()
        else:
            parent = change.path.parent
            missing = []
            while not parent.exists():
                missing.append(parent)
                parent = parent.parent
            for item in reversed(missing):
                item.mkdir(mode=0o700)
                created_dirs.append(str(item))
            plain_atomic_write(change.path, change.new, change.mode)
        entries.append(
            {
                "path": str(change.path),
                "backup": backup.name if backup else None,
                "before_sha256": sha_bytes(change.old),
                "after_sha256": sha_bytes(change.new),
                "old_mode": old_mode,
            }
        )
        write_json(
            folder / "manifest.json",
            {
                "id": change_id,
                "kind": plan.kind,
                "title": plan.title,
                "created_at": now_iso(),
                "entries": entries,
                "created_dirs": created_dirs,
                "undone": False,
                "complete": index == len(plan.effective) - 1,
            },
        )
    return {"id": change_id, "files": len(entries)}


def record_empty_change(state_root: Path, plan: ChangePlan, approved_payload: dict[str, Any]) -> dict[str, Any]:
    """Record an approved change that edits no local file (for example a remote-only migration), so it is
    listed by `undo list` and can be undone. ``apply_plan`` is unchanged and still refuses nothing new."""
    if plan.effective:
        raise ValidationError("this plan changes local files; use apply_plan")
    if plan.payload()["plan_sha256"] != approved_payload.get("plan_sha256"):
        raise SSHushError("plan_drift", "files changed after the preview; the approval no longer matches")
    change_id = new_change_id()
    folder = undo_root(state_root) / change_id
    folder.mkdir(mode=0o700)
    write_json(
        folder / "manifest.json",
        {
            "id": change_id,
            "kind": plan.kind,
            "title": plan.title,
            "created_at": now_iso(),
            "entries": [],
            "created_dirs": [],
            "undone": False,
            "complete": True,
        },
    )
    return {"id": change_id, "files": 0}


def list_changes(state_root: Path) -> list[dict[str, Any]]:
    root = undo_root(state_root)
    rows = []
    for item in sorted(root.iterdir()):
        manifest = item / "manifest.json"
        if manifest.exists():
            rows.append(read_json(manifest, {}))
    rows.sort(key=lambda r: str(r.get("created_at", "")))
    return rows


def load_change(state_root: Path, change_id: str) -> dict[str, Any]:
    if not change_id.startswith("chg_") or "/" in change_id or ".." in change_id:
        raise ValidationError("unknown change id")
    manifest = undo_root(state_root) / change_id / "manifest.json"
    if not manifest.exists():
        raise ValidationError(f"no change {change_id}; see `sshush undo list`")
    record = read_json(manifest, {})
    if not isinstance(record, dict):
        raise SSHushError("state_corrupt", f"{manifest.name} is not a change manifest")
    return record


def undo_preview(state_root: Path, change_id: str) -> tuple[dict[str, Any], str, list[str]]:
    record = load_change(state_root, change_id)
    conflicts: list[str] = []
    lines = [f"Undo {change_id}: {record.get('title', '')}"]
    if record.get("undone"):
        conflicts.append("this change was already undone")
    for entry in record.get("entries", []):
        path = Path(entry["path"])
        now = sha_bytes(current_bytes(path))
        if now != entry["after_sha256"]:
            conflicts.append(f"{path} was edited after SSHush wrote it; undo would lose those edits")
        if entry["before_sha256"] == ABSENT:
            lines.append(f"  remove {path} (SSHush created it)")
        else:
            lines.append(f"  restore {path} from backup ({entry['before_sha256'][:12]})")
    for conflict in conflicts:
        lines.append("  REFUSED: " + conflict)
    payload = {"action": "change.undo", "change_id": change_id, "entries": record.get("entries", [])}
    return payload, "\n".join(lines) + "\n", conflicts


def apply_undo(state_root: Path, change_id: str) -> dict[str, Any]:
    payload, _text, conflicts = undo_preview(state_root, change_id)
    if conflicts:
        raise SSHushError("undo_conflict", "; ".join(conflicts))
    folder = undo_root(state_root) / change_id
    record = load_change(state_root, change_id)
    for entry in reversed(record.get("entries", [])):
        path = Path(entry["path"])
        if entry["backup"] is None:
            if path.exists():
                path.unlink()
        else:
            data = read_nofollow(folder / entry["backup"], limit=4 * 1_048_576)
            plain_atomic_write(path, data, int(entry.get("old_mode") or 0o600))
    for name in reversed(record.get("created_dirs", [])):
        try:
            Path(name).rmdir()
        except OSError:
            pass
    record["undone"] = True
    record["undone_at"] = now_iso()
    write_json(folder / "manifest.json", record)
    remote = folder / "ops-act-remote.json"
    if remote.exists():
        from sshush.mesh.opsact import restore_remote

        restore_remote(state_root, read_json(remote, {}))
    return {"id": change_id, "restored": len(record.get("entries", [])), "payload": payload}
