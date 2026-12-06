"""Phase 6: app config sync for a short whitelist of settings files.

Export on the source Mac copies whitelisted files into the SSHush state
directory with a manifest; `config pull` fetches another Mac's export over
rsync with the mesh-sync key; `config diff` shows per-file differences; and
`config apply` writes chosen categories through a change set (backup, typed
approval, byte-identical undo). The Brewfile is a diff only: SSHush prints the
`brew bundle` command and never installs anything itself.

Never copied: Keychains, private keys, tokens, ~/.ssh, anything whose content
looks like a credential.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from sshush.errors import SSHushError, ValidationError
from sshush.mesh.changeset import ChangePlan, FileChange, current_bytes
from sshush.mesh.common import now_iso, read_json, refuse_protected, state_dir, write_json

CATEGORIES: dict[str, tuple[str, ...]] = {
    "ghostty": (".config/ghostty/config", "Library/Application Support/com.mitchellh.ghostty/config"),
    "zsh": (".zshrc", ".p10k.zsh"),
    "git": (".gitconfig", ".gitignore_global"),
    "editor": (
        ".editorconfig",
        "Library/Application Support/Code/User/settings.json",
        "Library/Application Support/Code/User/keybindings.json",
        ".config/zed/settings.json",
    ),
    "herdr": (".config/herdr/config.toml",),
}
MAX_BYTES = 512 * 1024
_CREDENTIAL = re.compile(
    rb"(-----BEGIN [A-Z ]*PRIVATE KEY-----|ghp_[A-Za-z0-9]{20,}|github_pat_|xox[abp]-|sk-[A-Za-z0-9]{20,}"
    rb"|AKIA[0-9A-Z]{16}|(?i:password|passwd|secret|token)\s*[=:]\s*\S{6,})"
)


def home() -> Path:
    return Path(os.path.expanduser("~"))


def export_dir(root: Path) -> Path:
    return state_dir(root, "config-export")


def inbox_dir(root: Path, source: str) -> Path:
    return state_dir(state_dir(root, "config-inbox"), source)


def _cats(only: list[str] | None) -> list[str]:
    names = only or list(CATEGORIES)
    for name in names:
        if name not in CATEGORIES:
            raise ValidationError("category must be one of: " + ", ".join(CATEGORIES) + " (brewfile is separate)")
    return names


def export(backend: Any, only: list[str] | None = None, *, this: str = "") -> dict[str, Any]:
    """Copy whitelisted files that exist into the state export folder. Changes nothing outside state."""
    out = export_dir(backend.paths.root)
    manifest: dict[str, Any] = {"source": this, "at": now_iso(), "files": [], "refused": []}
    for cat in _cats(only):
        for rel in CATEGORIES[cat]:
            src = home() / rel
            if src.is_symlink() or not src.is_file():
                continue
            data = current_bytes(src) or b""
            if len(data) > MAX_BYTES:
                manifest["refused"].append({"path": rel, "why": "larger than 512 KB"})
                continue
            if _CREDENTIAL.search(data):
                manifest["refused"].append({"path": rel, "why": "looks like it holds a credential"})
                continue
            dest = out / "files" / rel
            from sshush.fsutil import atomic_write

            dest.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            atomic_write(dest, data, 0o600)
            manifest["files"].append({"category": cat, "path": rel, "sha256": hashlib.sha256(data).hexdigest(),
                                      "mode": src.stat().st_mode & 0o777})
    brewfile = brew_dump()
    if brewfile is not None:
        from sshush.fsutil import atomic_write

        atomic_write(out / "Brewfile", brewfile, 0o600)
        manifest["brewfile"] = True
    write_json(out / "manifest.json", manifest)
    return manifest


def brew_dump() -> bytes | None:
    brew = "/opt/homebrew/bin/brew" if Path("/opt/homebrew/bin/brew").exists() else ""
    if not brew or os.environ.get("SSHUSH_NO_BREW"):
        return None
    env = dict(os.environ, HOMEBREW_NO_AUTO_UPDATE="1", HOMEBREW_NO_ANALYTICS="1")
    proc = subprocess.run([brew, "bundle", "dump", "--file=-", "--no-vscode"], capture_output=True, timeout=180,
                          env=env, check=False)
    return proc.stdout if proc.returncode == 0 else None


def load_snapshot(folder: Path) -> dict[str, Any]:
    manifest = folder / "manifest.json"
    if not manifest.exists():
        raise ValidationError(f"{folder} has no manifest.json; run `sshush config export` on the source Mac first")
    data = read_json(manifest, {})
    for item in data.get("files", []):
        rel = Path(item["path"])
        if rel.is_absolute() or ".." in rel.parts:
            raise SSHushError("unsafe_path", "snapshot manifest has a path outside home")
        if item["category"] not in CATEGORIES or item["path"] not in CATEGORIES[item["category"]]:
            raise SSHushError("unsafe_path", f"{item['path']} is not on the whitelist")
    checked: dict[str, Any] = data
    return checked


def _snapshot_bytes(folder: Path, item: dict[str, Any]) -> bytes:
    data = current_bytes(folder / "files" / item["path"]) or b""
    if hashlib.sha256(data).hexdigest() != item["sha256"]:
        raise SSHushError("snapshot_corrupt", f"{item['path']} does not match its manifest hash")
    if _CREDENTIAL.search(data):
        raise SSHushError("credential_refused", f"{item['path']} looks like it holds a credential")
    return data


def diff(folder: Path, only: list[str] | None = None) -> str:
    data = load_snapshot(folder)
    cats = _cats(only)
    lines = [f"Snapshot from {data.get('source') or '?'} at {data.get('at')}"]
    for item in data.get("files", []):
        if item["category"] not in cats:
            continue
        mine = current_bytes(home() / item["path"])
        theirs = _snapshot_bytes(folder, item)
        if mine == theirs:
            lines.append(f"  same     {item['path']}")
            continue
        lines.append(f"  differs  {item['path']}" + ("  (missing here)" if mine is None else ""))
        try:
            body = difflib.unified_diff((mine or b"").decode().splitlines(), theirs.decode().splitlines(),
                                        "this Mac", "snapshot", lineterm="", n=1)
            lines += ["      " + row for row in list(body)[:120]]
        except UnicodeDecodeError:
            lines.append("      (binary)")
    for item in data.get("refused", []):
        lines.append(f"  refused  {item['path']}: {item['why']}")
    brew = folder / "Brewfile"
    if brew.exists():
        local = brew_dump()
        lines.append("Brewfile: " + ("same as this Mac" if local == brew.read_bytes() else "differs"))
        lines.append(f"  Installs stay with you: brew bundle install --file {brew}  (SSHush never runs it)")
    return "\n".join(lines) + "\n"


def apply_plan_for(backend: Any, folder: Path, only: list[str] | None = None) -> ChangePlan:
    data = load_snapshot(folder)
    cats = _cats(only)
    changes = []
    for item in data.get("files", []):
        if item["category"] not in cats:
            continue
        target = home() / item["path"]
        refuse_protected(target, what="app config")
        changes.append(FileChange(target, _snapshot_bytes(folder, item), int(item.get("mode") or 0o644),
                                  note=item["category"]))
    return ChangePlan(kind="config.apply", title=f"Apply app config from {data.get('source') or folder}",
                      changes=changes, notes=["Keychains, keys and tokens are never part of a snapshot."])


def snapshot_folder(backend: Any, source: str) -> Path:
    """`--from host-a` means the pulled inbox; `--from /path` a folder."""
    if source.startswith("/"):
        return Path(source)
    if source == "export":
        return export_dir(backend.paths.root)
    return inbox_dir(backend.paths.root, source)


def pull_preview(backend: Any, source: str, remote_path: str) -> Any:
    from sshush.mesh.fleet import load_mesh, member, require_this
    from sshush.mesh.meshplan import active_key

    mesh = load_mesh(backend.paths.root)
    this = require_this(mesh)
    entry = member(mesh, source)
    key = active_key(backend, "mesh-sync")
    if key is None:
        raise ValidationError("no mesh-sync key: run `sshush mesh keys`")
    target = inbox_dir(backend.paths.root, source)
    return backend.preview_sync(
        src_device_id=mesh["devices"][this]["device_id"], device_id=entry["device_id"],
        endpoint_id=entry["lan_endpoint_id"], identity_key_id=key["id"],
        local_path=str(target), remote_path=remote_path.rstrip("/") + "/", direction="pull",
    )
