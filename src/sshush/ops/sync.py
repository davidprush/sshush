"""Per-client rsync plans. Filenames never become a shell command.

Deletion is off unless the approved plan says otherwise. A dry-run itemize
hash is part of the approval. If the tree changes before apply, the approval
expires. rsync cannot roll back files it already wrote.
"""

from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

from sshush.errors import SSHushError, ValidationError

SECRET_EXCLUDES = (
    ".ssh/",
    ".gnupg/",
    "*.pem",
    "id_rsa",
    "id_ed25519",
    "*.key",
    ".env",
    ".env.*",
    "*secret*",
    "*password*",
    "*token*",
    "authorized_keys",
    "Keychains/",
    "*.keychain",
)

_UNSAFE = re.compile(r"[\x00-\x1f\x7f]")
# rsync --backup-dir, relative to the destination root: one folder per run.
VERSIONS_DIR = ".sshush-versions"
_BACKUP_DIR = re.compile(r"^\.sshush-versions/run-[0-9a-f]{12}$")


def parse_rsync_version(text: str) -> tuple[int, int, int] | None:
    match = re.search(r"rsync\s+version\s+(\d+)\.(\d+)\.(\d+)", text, re.IGNORECASE)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def rsync_capability(version_text: str) -> dict[str, object]:
    """Only rsync with --protect-args is accepted. There is no older-shell fallback."""
    version = parse_rsync_version(version_text)
    if version is None:
        return {"present": False, "version": "", "protect_args": False, "supported": False, "reason": "rsync was not found"}
    text = ".".join(str(part) for part in version)
    if version < (3, 2, 0):
        return {
            "present": True,
            "version": text,
            "protect_args": False,
            "supported": False,
            "reason": (
                f"rsync {text} cannot protect remote arguments. macOS stock rsync 2.6.9 and "
                "anything older than 3.2 are refused. Paths are not passed through a shell fallback."
            ),
        }
    return {"present": True, "version": text, "protect_args": True, "supported": True, "reason": ""}


def validate_path(value: str) -> str:
    if not isinstance(value, str) or not value.startswith("/"):
        raise ValidationError("paths must be absolute")
    if _UNSAFE.search(value) or ".." in Path(value).parts:
        raise ValidationError("path contains traversal or control characters")
    lowered = {part.lower() for part in Path(value).parts}
    if ".ssh" in lowered or "keychains" in lowered or ".gnupg" in lowered:
        raise ValidationError("that path is a secret location and is not a sync root")
    return value


def validate_patterns(patterns: list[str]) -> list[str]:
    clean: list[str] = []
    for item in patterns:
        if not isinstance(item, str) or not item.strip():
            continue
        if _UNSAFE.search(item) or item.startswith("-"):
            raise ValidationError("a filter contains control characters or looks like an option")
        if len(item) > 200:
            raise ValidationError("a filter is too long")
        clean.append(item.strip())
    return clean


def local_directory(path: str, *, must_exist: bool) -> Path:
    token = validate_path(path)
    candidate = Path(token)
    if candidate.is_symlink():
        raise SSHushError("symlink_refused", "the local sync path is a symlink")
    if must_exist:
        if not candidate.is_dir():
            raise ValidationError("the local sync path is not a directory")
    elif candidate.exists() and not candidate.is_dir():
        raise ValidationError("the local sync path exists and is not a directory")
    home_ssh = Path.home() / ".ssh"
    try:
        resolved = candidate.resolve()
    except OSError as exc:
        raise ValidationError("the local sync path cannot be resolved") from exc
    if resolved == home_ssh or home_ssh in resolved.parents:
        raise ValidationError("refusing to sync ~/.ssh")
    return candidate


def itemize_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_rsync_argv(
    *,
    binary: str,
    dry_run: bool,
    delete: bool,
    conflict: str = "update",
    includes: list[str],
    excludes: list[str],
    source: str,
    destination: str,
    rsh: str,
    protect_args: bool,
    allow_secrets: bool,
    backup_dir: str | None = None,
) -> list[str]:
    if any(ch.isspace() for ch in rsh) or not rsh.startswith("/"):
        raise ValidationError("the ssh wrapper path is not a single absolute token")
    if not protect_args:
        raise SSHushError("rsync_unsupported", "refusing rsync without --protect-args")
    argv = [binary, "-a", "--partial", "--itemize-changes", "--numeric-ids", "--protect-args", "--safe-links"]
    if conflict not in {"update", "skip"}:
        raise ValidationError("conflict must be update or skip. There is no bidirectional merge.")
    if dry_run:
        argv.append("--dry-run")
    if conflict == "skip":
        argv.append("--ignore-existing")
    if delete:
        argv.append("--delete")
    if backup_dir is not None:
        if not _BACKUP_DIR.fullmatch(backup_dir):
            raise ValidationError("backup directory is not an SSHush version folder")
        argv.extend(["--backup", f"--backup-dir={backup_dir}"])
    filters = list(excludes)
    if not allow_secrets:
        filters.extend(SECRET_EXCLUDES)
    for pattern in validate_patterns(filters):
        argv.extend(["--exclude", pattern])
    for pattern in validate_patterns(includes):
        argv.extend(["--include", pattern])
    if includes:
        argv.extend(["--exclude", "*"])
    argv.extend([source, destination, "-e", rsh])
    if any("\x00" in item or "\n" in item for item in argv):
        raise ValidationError("rsync argv contains a control character")
    return argv


def which_rsync() -> str | None:
    import os

    override = os.environ.get("SSHUSH_RSYNC")
    if override:
        return override if Path(override).is_file() else None
    return shutil.which("rsync")


def remote_spec(user: str, address: str, path: str) -> str:
    """rsync remote spec. IPv6 is bracketed so the port colon is not ambiguous."""
    if any(ch in address for ch in " \n'\"[]%") or any(ch in user for ch in " \n:@"):
        raise ValidationError("user or address cannot be placed in an rsync remote spec")
    if ":" in address:
        return f"{user}@[{address}]:{path}"
    return f"{user}@{address}:{path}"


def file_checksum(path: Path) -> str:
    import hashlib

    if path.is_symlink() or not path.is_file():
        raise ValidationError("the file is not a regular file")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def content_checksum(root: Path, *, limit: int = 2000) -> str:
    """Hash regular-file bytes. Same-size edits change the digest. Symlinks are named, not followed."""
    import hashlib

    digest = hashlib.sha256()
    count = 0
    if not root.exists():
        digest.update(b"missing")
        return digest.hexdigest()
    for path in sorted(root.rglob("*")):
        rel = str(path.relative_to(root)).encode("utf-8", errors="surrogateescape")
        if path.is_symlink():
            digest.update(b"link\0" + rel + b"\0")
            continue
        if not path.is_file():
            continue
        count += 1
        if count > limit:
            raise ValidationError(
                f"refusing a checksum for a tree with more than {limit} files. "
                "A partial hash would hide later changes."
            )
        digest.update(b"file\0" + rel + b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def write_ssh_wrapper(
    directory: Path,
    ssh: str,
    config: Path,
    *,
    batch_mode: bool,
    host_alias: str,
    port: int,
    bind_address: str | None,
) -> Path:
    """Exec ssh with the same alias, port, and bind as a Stage 1 session. No shell."""
    if directory.is_symlink() or not directory.is_dir():
        raise SSHushError("rsync_wrapper", "ssh wrapper directory is not a real directory")
    if not host_alias.startswith("sshush-dev_") or any(ch.isspace() for ch in host_alias):
        raise ValidationError("host alias is not a managed token")
    if not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValidationError("port is not usable")
    if bind_address and any(ch.isspace() or ch in "\"';|&$`" for ch in bind_address):
        raise ValidationError("bind address is not a single address token")
    script = directory / "rsh"
    prompts = "0" if batch_mode else "1"
    batch = "yes" if batch_mode else "no"
    argv = [
        ssh,
        "-F",
        str(config),
        "-o",
        f"BatchMode={batch}",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "IdentityAgent=none",
        "-o",
        "PreferredAuthentications=publickey",
        "-o",
        "PasswordAuthentication=no",
        "-o",
        "KbdInteractiveAuthentication=no",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        f"NumberOfPasswordPrompts={prompts}",
        "-o",
        f"HostKeyAlias={host_alias}",
        "-o",
        f"Port={port}",
    ]
    if bind_address:
        argv.extend(["-o", f"BindAddress={bind_address}"])
    body = (
        "#!/usr/bin/env python3\n"
        "import os, sys\n"
        f"base = {argv!r}\n"
        "os.execv(base[0], base + sys.argv[1:])\n"
    )
    script.write_text(body, encoding="utf-8")
    script.chmod(0o700)
    if " " in str(script):
        raise SSHushError("rsync_wrapper", "refusing an ssh wrapper path that contains a space")
    return script
