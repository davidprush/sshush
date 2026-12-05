"""Read-only host facts and one whitelisted file category.

System identity and timezone are reports. They are not written back.
`.editorconfig` is the only file this stage will copy, and only as that
basename. Keychains, SSH private keys, tokens, and home-directory copies
are not categories.
"""

from __future__ import annotations

import re
from pathlib import Path

from sshush.errors import ValidationError

READ_ONLY = ("host.identity", "host.timezone")
TRANSFERABLE = {"file.editorconfig": ".editorconfig"}
IDENTITY_ARGV = ("uname", "-srm")
DARWIN_ARGV = ("sw_vers",)
TIME_ARGV = ("date", "+%Z")
HOSTNAME_ARGV = ("hostname",)


def parse_identity(uname_text: str, sw_vers_text: str = "", hostname: str = "") -> dict[str, str]:
    uname = " ".join(uname_text.split())
    system = uname.split(" ", 1)[0] if uname else "unknown"
    product = ""
    version = ""
    for line in sw_vers_text.splitlines():
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        if key.strip() == "ProductName":
            product = value.strip()
        elif key.strip() == "ProductVersion":
            version = value.strip()
    darwin = system == "Darwin"
    return {
        "kernel": system or "unknown",
        "uname": uname or "unknown",
        "product": product if darwin else "",
        "product_version": version if darwin else "",
        "hostname": hostname.strip() or "unknown",
        "platform_state": "darwin" if darwin else ("linux" if system == "Linux" else "other"),
        "sw_vers": "present" if sw_vers_text.strip() else ("not_darwin" if system and system != "Darwin" else "unavailable"),
    }


def parse_timezone(text: str) -> str:
    token = text.strip().splitlines()[0] if text.strip() else ""
    if not token or len(token) > 64 or not re.match(r"^[A-Za-z0-9_+\-/]+$", token):
        return "unknown"
    return token


def category_policy(name: str) -> dict[str, str | bool]:
    if name in READ_ONLY:
        return {"name": name, "transfer": False, "reason": "this category is a report and is not written"}
    if name in TRANSFERABLE:
        return {
            "name": name,
            "transfer": True,
            "basename": TRANSFERABLE[name],
            "reason": "one whitelisted basename, with a backup of a regular target file",
        }
    raise ValidationError("unknown config category")


def editorconfig_path(directory: str) -> str:
    if not directory.startswith("/") or "\x00" in directory or "\n" in directory:
        raise ValidationError("directory must be an absolute path")
    parts = Path(directory).parts
    if ".." in parts:
        raise ValidationError("directory contains traversal")
    lowered = {part.lower() for part in parts}
    if ".ssh" in lowered or "keychains" in lowered or ".gnupg" in lowered:
        raise ValidationError("refusing a secret directory")
    return str(Path(directory) / ".editorconfig")


def reserve_backup_path(root: Path, device_id: str) -> Path:
    """Create a 0700 slot for one destination backup. The file itself is not created."""
    import os
    import secrets
    from datetime import UTC, datetime

    from sshush.errors import SSHushError

    if not device_id or "/" in device_id or "\\" in device_id or device_id.startswith("."):
        raise SSHushError("backup_path", "device id cannot be a path")
    base = root / "config-backups"
    if base.is_symlink():
        raise SSHushError("symlink_refused", "config-backups is a symlink")
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(base, 0o700)
    device_dir = base / device_id
    if device_dir.is_symlink():
        raise SSHushError("symlink_refused", "the device backup directory is a symlink")
    device_dir.mkdir(mode=0o700, exist_ok=True)
    os.chmod(device_dir, 0o700)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(4)
    slot = device_dir / stamp
    try:
        os.mkdir(slot, 0o700)
    except FileExistsError as exc:
        raise SSHushError("backup_exists", "refusing to clobber an existing backup directory") from exc
    return slot / ".editorconfig"


def backup_regular_file(source: Path, backup: Path) -> None:
    """Copy a regular file to a new backup path. Symlinks and existing backups are refused."""
    import os

    from sshush.errors import SSHushError

    if source.is_symlink() or not source.is_file():
        raise SSHushError("symlink_refused", "the config file is missing or a symlink")
    if backup.exists() or backup.is_symlink():
        raise SSHushError("backup_exists", "refusing to clobber an existing backup")
    if backup.parent.exists() and backup.parent.is_symlink():
        raise SSHushError("symlink_refused", "the backup directory is a symlink")
    backup.parent.mkdir(parents=True, exist_ok=True)
    data = source.read_bytes()
    temporary = backup.with_name(backup.name + ".tmp")
    if temporary.exists() or temporary.is_symlink():
        raise SSHushError("backup_exists", "refusing to clobber a partial backup")
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, data)
    finally:
        os.close(fd)
    os.replace(temporary, backup)


def backup_name(filename: str, stamp: str) -> str:
    if filename != ".editorconfig" or not re.match(r"^[0-9T:\-]+$", stamp):
        raise ValidationError("backup name is not for the whitelisted file")
    return f".editorconfig.bak-sshush-{stamp.replace(':', '')}"
