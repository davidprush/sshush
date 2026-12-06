"""Phase 7: SSH keys for terminal git access to GitHub (decision S-7).

Key files stay in SSHush's state directory. Git reaches GitHub through the
same hand-added Include fragment as the mesh, with GitHub's published host
keys pinned in a private known_hosts. Registering or revoking a key on GitHub
goes through the `gh` CLI after a preview and a typed approval; nothing is sent
to GitHub except the public key.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from sshush.errors import SSHushError, ValidationError
from sshush.keys import parse_public_key
from sshush.mesh.changeset import FileChange
from sshush.mesh.common import read_json, write_json
from sshush.ssh import quote_config_token

# From https://api.github.com/meta (ssh_keys), checked Nov 13, 2026.
# Fingerprint SHA256:+DiY3wvvV6TuJJhbpZisF/zLDA0zPMSvHdkr4UvCOqU (ed25519).
GITHUB_HOST_KEYS = (
    "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl",
    "github.com ecdsa-sha2-nistp256 AAAAE2VjZHNhLXNoYTItbmlzdHAyNTYAAAAIbmlzdHAyNTYAAABBBEmKSENjQEezOmxkZMy7opKgwFB9nkt5YRrYMjNuG5N87uRgg6CLrbo5wAdT/y6v0mKV0U2w0WZ2YB/++Tpockg=",
    "github.com ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQCj7ndNxQowgcQnjshcLrqPEiiphnt+VTTvDP6mHBL9j1aNUkY4Ue1gvwnGLVlOhGeYrnZaMgRK6+PKCUXaDbC7qtbW8gIkhL7aGCsOr/C56SJMy/BCZfxd1nWzAOxSDPgVsmerOBYfNqltV9/hWCqBywINIR+5dIg6JTJ72pcEpEjcYgXkE2YEFXV1JHnsKgbLWNlhScqb2UmyRkQyytRLtL+38TGxkxCflmO+5Z8CSSNY7GidjMIZ7Q4zMjA2n1nGrlTDkzwDCsw+wqFPGQA179cnfGWOWRVruj16z6XyvxvjJwbz0wQZ75XK5tKSb7FNyeIEs4TT4jk+S4dhPeAUC5y+bDYirYgM4GC7uEnztnZyaVWQ7B381AK4Qdrwt51ZqExKbQpTUNn+EjqoTwvqNj4kqx5QUCI0ThS/YkOxJCXmPUWZbhjpCg56i+2aB6CmK2JGhn57K5mj0MNdBXA4/WnwH6XoPWJzK5Nyu2zB3nAZp+S5hpQs+p1vN1/wsjk=",
)
_LABEL = re.compile(r"^[a-z][a-z0-9]{0,15}$")
PRIMARY = "main"


def label_ok(label: str) -> str:
    if not _LABEL.fullmatch(label):
        raise ValidationError("label must be 1-16 lowercase letters or digits, starting with a letter (e.g. main, work)")
    return label


def _purposes(label: str) -> list[str]:
    return [f"gh-{label}"] + [f"gh-{label}-r{n}" for n in range(2, 10)]


def known_hosts_path(backend: Any) -> Path:
    return Path(backend.paths.root) / "github_known_hosts"


def registry_path(backend: Any) -> Path:
    return Path(backend.paths.root) / "github.json"


def keys_for(backend: Any, label: str) -> list[dict[str, Any]]:
    wanted = _purposes(label)
    rows = [k for k in backend.inventory.list_user_keys() if k["purpose"] in wanted]
    rows.sort(key=lambda k: wanted.index(k["purpose"]))
    return rows


def active(backend: Any, label: str) -> dict[str, Any] | None:
    from sshush.mesh.meshplan import retired_keys

    retired = retired_keys(backend.paths.root)
    rows = [k for k in keys_for(backend, label) if k["id"] not in retired]
    return rows[-1] if rows else None


def labels(backend: Any) -> list[str]:
    found = []
    for key in backend.inventory.list_user_keys():
        purpose = str(key["purpose"])
        if purpose.startswith("gh-"):
            label = purpose[3:].split("-r")[0]
            if label not in found:
                found.append(label)
    return found


def next_purpose(backend: Any, label: str) -> str:
    label_ok(label)
    used = {k["purpose"] for k in keys_for(backend, label)}
    for purpose in _purposes(label):
        if purpose not in used:
            return purpose
    raise ValidationError("too many rotations for this label; retire the label and start a new one")


def fragment_lines(backend: Any) -> list[str]:
    out: list[str] = []
    for label in labels(backend):
        key = active(backend, label)
        if key is None:
            continue
        alias = "github.com" if label == PRIMARY else f"github-{label}"
        out += [
            f"# GitHub ({label}): git@{alias}:OWNER/REPO.git",
            f"Host {alias}",
            "  HostName github.com",
            "  User git",
            f"  IdentityFile {quote_config_token(str(key['private_path']))}",
            "  IdentitiesOnly yes",
            f"  UserKnownHostsFile {quote_config_token(str(known_hosts_path(backend)))}",
            "  StrictHostKeyChecking yes",
            "  UpdateHostKeys no",
            "  ForwardAgent no",
            "",
        ]
    return out


def known_hosts_change(backend: Any) -> FileChange | None:
    if not labels(backend):
        return None
    text = "# GitHub's published SSH host keys (api.github.com/meta), pinned by SSHush\n"
    text += "".join(line + "\n" for line in GITHUB_HOST_KEYS)
    return FileChange(known_hosts_path(backend), text.encode("utf-8"), 0o600, note="pinned GitHub host keys")


# ------------------------------------------------------------------ gh -----
def gh_bin() -> str:
    found = os.environ.get("SSHUSH_GH") or shutil.which("gh") or ("/opt/homebrew/bin/gh" if Path("/opt/homebrew/bin/gh").exists() else "")
    if not found:
        raise SSHushError("gh_missing", "GitHub CLI not found: brew install gh && gh auth login")
    return found


def _gh(argv: list[str], timeout: int = 30) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("SSH_") and k != "GIT_SSH_COMMAND"}
    return subprocess.run([gh_bin(), *argv], capture_output=True, text=True, timeout=timeout, env=env, check=False)


def remote_keys() -> list[dict[str, Any]]:
    proc = _gh(["api", "user/keys"])
    if proc.returncode != 0:
        raise SSHushError("gh_failed", "gh api user/keys failed; run `gh auth refresh -h github.com -s admin:public_key`")
    try:
        rows = json.loads(proc.stdout)
    except ValueError as exc:
        raise SSHushError("gh_failed", "gh returned something that is not JSON") from exc
    return [r for r in rows if isinstance(r, dict)]


def remote_id_for(key: dict[str, Any], rows: list[dict[str, Any]]) -> int | None:
    blob = parse_public_key(str(key["public_text"])).blob_b64
    for row in rows:
        parts = str(row.get("key", "")).split()
        if len(parts) >= 2 and parts[1] == blob:
            return int(row["id"])
    return None


def add_preview(backend: Any, label: str, title: str) -> tuple[dict[str, Any], str]:
    key = active(backend, label_ok(label))
    if key is None:
        raise ValidationError(f"no GitHub key for {label}: run `sshush github create --label {label}`")
    if not re.fullmatch(r"[A-Za-z0-9 ._@:-]{1,80}", title):
        raise ValidationError("title: letters, digits, space and ._@:- only, up to 80 characters")
    fp = parse_public_key(str(key["public_text"])).fingerprint
    payload = {"action": "github.add", "label": label, "key_id": key["id"], "fingerprint": fp, "title": title}
    text = (
        f"Register the public key {fp} with your GitHub account as an authentication key\n"
        f"  title: {title}\n  file:  {key['private_path']}.pub (public part only)\n"
        f"  runs:  gh ssh-key add <that file> --title '{title}' --type authentication\n"
        "Undo: `sshush github revoke --label " + label + "` (deletes it from GitHub after a typed approval).\n"
    )
    return payload, text


def run_add(backend: Any, payload: dict[str, Any]) -> str:
    key = backend.inventory.get_user_key(payload["key_id"])
    pub = Path(str(key["private_path"]) + ".pub")
    proc = _gh(["ssh-key", "add", str(pub), "--title", payload["title"], "--type", "authentication"])
    if proc.returncode != 0:
        raise SSHushError("gh_failed", (proc.stderr.strip().splitlines() or ["gh ssh-key add failed"])[-1][:200])
    reg = read_json(registry_path(backend), {})
    reg[payload["fingerprint"]] = {"label": payload["label"], "title": payload["title"], "key_id": payload["key_id"]}
    write_json(registry_path(backend), reg)
    return "registered"


def delete_preview(backend: Any, label: str, fingerprint: str = "") -> tuple[dict[str, Any], str]:
    rows = keys_for(backend, label_ok(label))
    if fingerprint:
        rows = [k for k in rows if parse_public_key(str(k["public_text"])).fingerprint == fingerprint]
    else:
        current = active(backend, label)
        rows = [current] if current else []
    if not rows:
        raise ValidationError("no matching GitHub key")
    key = rows[0]
    fp = parse_public_key(str(key["public_text"])).fingerprint
    remote = remote_id_for(key, remote_keys())
    payload = {"action": "github.delete", "label": label, "key_id": key["id"], "fingerprint": fp,
               "github_key_id": remote}
    text = f"Revoke {fp} ({label})\n"
    text += (f"  deletes GitHub key id {remote} (gh api -X DELETE user/keys/{remote})\n" if remote
             else "  GitHub does not list this key; only the local key is retired\n")
    text += "  retires the local key: the fragment stops using it; the key file is kept, not deleted.\n"
    text += "Undo: create or rotate a key and `sshush github register` it again.\n"
    return payload, text


def run_delete(backend: Any, payload: dict[str, Any]) -> str:
    from sshush.mesh.meshplan import key_status_path

    if payload.get("github_key_id"):
        proc = _gh(["api", "-X", "DELETE", f"user/keys/{int(payload['github_key_id'])}"])
        if proc.returncode != 0:
            raise SSHushError("gh_failed", "GitHub refused the delete; nothing was retired locally")
    status = read_json(key_status_path(backend.paths.root), {"retired": []})
    if payload["key_id"] not in status["retired"]:
        status["retired"].append(payload["key_id"])
    write_json(key_status_path(backend.paths.root), status)
    return "revoked" if payload.get("github_key_id") else "retired locally"


def test_login(backend: Any, label: str) -> tuple[bool, str]:
    """Run ssh -T against GitHub through the SSHush fragment (what git will use)."""
    from sshush.mesh.meshplan import fragment_path

    alias = "github.com" if label == PRIMARY else f"github-{label_ok(label)}"
    frag = fragment_path(backend)
    if not frag.exists():
        raise ValidationError("write the fragment first: sshush mesh config")
    ssh = os.environ.get("SSHUSH_SSH_BIN") or shutil.which("ssh") or "/usr/bin/ssh"
    proc = subprocess.run([ssh, "-F", str(frag), "-T", alias],
                          capture_output=True, text=True, timeout=30, check=False)
    text = (proc.stderr + proc.stdout).strip()
    return ("successfully authenticated" in text), text.splitlines()[-1] if text else "no output"
