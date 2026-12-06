"""State directories. Real inventory and demo state never share a directory."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from sshush.errors import SSHushError, ValidationError
from sshush.fsutil import assert_private_dir

_DEMO_MARKER = "DEMO_STATE"
_REAL_MARKER = "REAL_STATE"
_DEMO_TEXT = (
    "ISOLATED DEMO STATE\n"
    "Network and credential mutations are disabled.\n"
    "Records in this directory are fictional and untested.\n"
)
_REAL_TEXT = (
    "SSHush real local state.\nThis is not ~/.ssh. User SSH config and default keys are not modified.\n"
)


@dataclass(frozen=True)
class StatePaths:
    root: Path
    demo: bool

    @property
    def inventory_db(self) -> Path:
        return self.root / "inventory.sqlite"

    @property
    def jobs_db(self) -> Path:
        return self.root / "jobs.sqlite"

    @property
    def settings_json(self) -> Path:
        return self.root / "settings.json"

    @property
    def policy_json(self) -> Path:
        return self.root / "policy.json"

    @property
    def known_hosts(self) -> Path:
        return self.root / "known_hosts"

    @property
    def ssh_config_dir(self) -> Path:
        return self.root / "ssh_config.d"

    @property
    def keys_dir(self) -> Path:
        return self.root / "keys"

    @property
    def authorized_dir(self) -> Path:
        return self.root / "authorized_keys"

    @property
    def socket_path(self) -> Path:
        """Service socket. Inside the state dir when the path fits AF_UNIX limits.

        macOS caps sun_path at 104 bytes (Linux 108), and per-user temp or
        Application Support paths can exceed that. A longer path is replaced by
        /tmp/sshush-<uid>/<hash-of-state-root>.sock in a 0700 directory owned by
        this user; the hash keeps separate states apart.
        """
        inside = self.root / "service.sock"
        if len(os.fsencode(str(inside))) <= SOCKET_PATH_MAX:
            return inside
        return short_socket_dir() / (_root_digest(self.root) + ".sock")

    @property
    def pid_path(self) -> Path:
        return self.root / "service.pid"

    @property
    def lock_path(self) -> Path:
        return self.root / "service.lock"

    @property
    def service_log(self) -> Path:
        return self.root / "service.log"

    @property
    def audit_log(self) -> Path:
        return self.root / "audit.log"


SOCKET_PATH_MAX = 100  # below macOS's 104-byte sun_path, leaving the NUL and slack


def _root_digest(root: Path) -> str:
    import hashlib

    return hashlib.sha256(os.fsencode(str(Path(root).absolute()))).hexdigest()[:24]


def short_socket_dir() -> Path:
    """Private short directory for service sockets: owned by us, 0700, not a symlink."""
    from sshush.fsutil import assert_private_dir

    base = Path("/tmp") / f"sshush-{os.getuid()}"
    if base.is_symlink():
        raise SSHushError("symlink_refused", "socket directory is a symlink")
    try:
        base.mkdir(mode=0o700)
    except FileExistsError:
        pass
    assert_private_dir(base)
    return base


def default_root(demo: bool) -> Path:
    override = os.environ.get("SSHUSH_DEMO_STATE_DIR" if demo else "SSHUSH_STATE_DIR")
    if override:
        return Path(override).expanduser()
    base = Path.home() / ".local" / "share"
    return base / ("sshush-demo" if demo else "sshush")


def _not_user_ssh(path: Path) -> None:
    ssh = (Path.home() / ".ssh").resolve()
    try:
        resolved = path.resolve()
    except FileNotFoundError:
        resolved = path
    if resolved == ssh:
        raise SSHushError("state_is_ssh_dir", "refusing to use ~/.ssh as the state directory")
    try:
        resolved.relative_to(ssh)
    except ValueError:
        return
    raise SSHushError("state_inside_ssh_dir", "refusing to place state inside ~/.ssh")


def open_state(root: Path | None, *, demo: bool) -> StatePaths:
    path = (root or default_root(demo)).expanduser()
    if path.is_symlink():
        raise SSHushError("symlink_refused", "state directory is a symlink")
    _not_user_ssh(path)
    assert_private_dir(path)
    demo_marker = path / _DEMO_MARKER
    real_marker = path / _REAL_MARKER
    if demo:
        if real_marker.exists() and not demo_marker.exists():
            raise SSHushError("state_mode", "refusing to open real state as demo")
        if not demo_marker.exists():
            demo_marker.write_text(_DEMO_TEXT, encoding="utf-8")
            os.chmod(demo_marker, 0o600)
    else:
        if demo_marker.exists():
            raise SSHushError("state_mode", "refusing to open demo state as real")
        if not real_marker.exists():
            real_marker.write_text(_REAL_TEXT, encoding="utf-8")
            os.chmod(real_marker, 0o600)
    for sub in ("keys", "ssh_config.d", "authorized_keys"):
        assert_private_dir(path / sub)
    return StatePaths(root=path, demo=demo)


def assert_state_token(value: str) -> str:
    if not value or value != value.strip() or "/" in value or "\\" in value:
        raise ValidationError("unsafe path token")
    return value
