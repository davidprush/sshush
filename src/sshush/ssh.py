"""Bounded OpenSSH invocations isolated from the user's SSH configuration.

Every command uses a fixed argv, a private config file, StrictHostKeyChecking=yes,
and an environment that drops proxies and agent sockets. There is no accept-new
and no password prompt path.
"""

from __future__ import annotations

import os
import shutil
import signal
import socket
import stat
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from sshush.errors import SSHushError, ValidationError
from sshush.fsutil import atomic_write
from sshush.keys import REMOTE_AUTHORIZED_KEYS_SCRIPT
from sshush.validate import interface_name, normalize_ip, username
from sshush.validate import port as parse_port

CONNECT_MARK = b"sshush-ok\n"
FETCH_PUBKEY_COMMAND = 'cat "$HOME/.ssh/id_ed25519.pub"'


def ssh_bin() -> str:
    override = os.environ.get("SSHUSH_SSH_BIN")
    if override:
        return override
    found = shutil.which("ssh")
    if not found:
        raise SSHushError("ssh_missing", "ssh client is not available")
    return found


def keyscan_bin() -> str:
    override = os.environ.get("SSHUSH_SSH_KEYSCAN")
    if override:
        return override
    found = shutil.which("ssh-keyscan")
    if not found:
        raise SSHushError("ssh_keyscan_missing", "ssh-keyscan is not available")
    return found


def clean_ssh_env(state_home: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for key in ("PATH", "LANG", "LC_ALL", "LC_CTYPE", "USER", "LOGNAME", "TMPDIR"):
        if key in os.environ and os.environ[key]:
            env[key] = os.environ[key]
    env["HOME"] = str(state_home)
    # Belt: even if a caller copied a proxy into PATH-like names, drop the known ones.
    for banned in list(env):
        if banned.upper().endswith("PROXY") or banned.startswith("SSH_") or banned.startswith("GIT_"):
            del env[banned]
    return env


def quote_config_token(value: str) -> str:
    """Quote an ssh_config token so spaces and quotes cannot split the argument."""
    if any(ch in value for ch in " \t\"'\\#") or value.startswith("-"):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def allocate_client_config(
    known_hosts: Path,
    identity_file: Path | None,
    *,
    batch_mode: bool,
) -> tuple[Path, Path]:
    """A private 0700 directory and 0600 client config for one SSH process."""
    directory = Path(tempfile.mkdtemp(prefix="sshush-cfg-", dir="/tmp"))
    os.chmod(directory, 0o700)
    config = directory / "client.conf"
    write_isolated_config(
        config,
        known_hosts=known_hosts,
        identity_file=identity_file,
        extra=[],
        batch_mode=batch_mode,
    )
    return directory, config


def release_client_config(directory: Path) -> None:
    if directory.name.startswith("sshush-cfg-") and directory.is_dir() and not directory.is_symlink():
        shutil.rmtree(directory, ignore_errors=True)


def write_isolated_config(
    path: Path,
    *,
    known_hosts: Path,
    identity_file: Path | None,
    extra: list[str],
    batch_mode: bool = True,
) -> None:
    identity = "none" if identity_file is None else quote_config_token(str(identity_file))
    lines = [
        "# SSHush private client fragment. Do not install over ~/.ssh/config.",
        "Host *",
        "  StrictHostKeyChecking yes",
        f"  UserKnownHostsFile {quote_config_token(str(known_hosts))}",
        "  GlobalKnownHostsFile /dev/null",
        "  UpdateHostKeys no",
        "  HashKnownHosts no",
        "  IdentitiesOnly yes",
        "  IdentityAgent none",
        "  ForwardAgent no",
        "  ForwardX11 no",
        "  ForwardX11Trusted no",
        "  ClearAllForwardings yes",
        "  GatewayPorts no",
        "  PermitLocalCommand no",
        "  ProxyJump none",
        "  ProxyCommand none",
        "  CanonicalizeHostname no",
        "  CheckHostIP no",
        "  BatchMode yes" if batch_mode else "  BatchMode no",
        "  PreferredAuthentications publickey",
        "  PasswordAuthentication no",
        "  KbdInteractiveAuthentication no",
        # 0 blocks OpenSSH from asking for a key passphrase. Password auth stays off.
        "  NumberOfPasswordPrompts 0" if batch_mode else "  NumberOfPasswordPrompts 1",
        "  ConnectTimeout 5",
        "  ServerAliveInterval 2",
        "  ServerAliveCountMax 2",
        f"  IdentityFile {identity}",
    ]
    lines.extend(f"  {item}" for item in extra)
    lines.append("")
    atomic_write(path, ("\n".join(lines)).encode("utf-8"), 0o600)


_ASKPASS_SCRIPT = """#!/usr/bin/env python3
import os
import socket
import sys

prompt = sys.argv[1] if len(sys.argv) > 1 else ""
key = os.environ.get("SSHUSH_KEY_PATH", "")
# OpenSSH's prompt is exactly: Enter passphrase for key '<path>':
# A server password, a keyboard-interactive prompt, or a different key does not match.
expected = "Enter passphrase for key '" + key + "':"
if not key or (prompt != expected and prompt != expected + " "):
    sys.exit(1)
path = os.environ.get("SSHUSH_ASKPASS_SOCK", "")
if not path:
    sys.exit(1)
client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
client.settimeout(5)
try:
    client.connect(path)
    data = client.recv(1024)
except OSError:
    sys.exit(1)
finally:
    client.close()
if not data:
    sys.exit(1)
sys.stdout.buffer.write(data)
"""


def _bridge_parent() -> str:
    """Return a short sticky directory for a mode 0700 askpass bridge.

    OpenSSH puts only the first 100 characters of IdentityFile into the
    passphrase prompt, and an AF_UNIX path must fit in sun_path. The state
    directory can be longer than either limit, so the bridge lives here.
    """
    candidates = [Path("/tmp"), Path(tempfile.gettempdir())]
    seen: set[str] = set()
    for path in candidates:
        try:
            resolved = path.resolve(strict=True)
        except OSError:
            continue
        text = str(resolved)
        if text in seen or not resolved.is_dir():
            continue
        seen.add(text)
        info = resolved.stat()
        sticky = bool(info.st_mode & stat.S_ISVTX)
        if not sticky and info.st_uid != os.getuid():
            continue
        if len(text) > 60:
            continue
        return text
    raise SSHushError("askpass_path", "no short private directory is available for the askpass bridge")


class PassphraseAskpass:
    """One-shot Unix-socket bridge for an OpenSSH key passphrase.

    OpenSSH closes inherited descriptors above stderr before exec of
    SSH_ASKPASS, so a passed file descriptor never reaches the helper. The
    helper instead connects to a mode 0600 socket in a fresh mode 0700
    directory. The socket path and the short identity symlink are not the
    secret. A process running as the same user can connect; other users
    cannot traverse the directory. The passphrase is held in this process
    only until the one matching prompt is served, then wiped. It is not
    placed in argv, the environment, the helper script, or a database.
    """

    def __init__(self, passphrase: str, identity_path: Path) -> None:
        if not passphrase or any(ch in passphrase for ch in "\n\r\x00"):
            raise ValidationError("passphrase cannot be empty or contain newlines")
        identity = Path(identity_path)
        if not identity.is_absolute() or "'" in str(identity) or "\n" in str(identity):
            raise ValidationError("identity path must be an absolute path without quotes")
        if identity.is_symlink() or not identity.is_file():
            raise SSHushError("identity_path", "identity file is missing or a symlink")
        info = identity.lstat()
        if info.st_uid != os.getuid():
            raise SSHushError("identity_path", "identity file is not owned by this user")
        if stat.S_IMODE(info.st_mode) & 0o077:
            raise SSHushError("identity_path", "identity file is group or world accessible")
        self._secret = passphrase.encode("utf-8") + b"\n"
        self.bridge = Path(tempfile.mkdtemp(prefix="sshush-ask-", dir=_bridge_parent()))
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        try:
            os.chmod(self.bridge, 0o700)
            self.presented = self.bridge / "key"
            self.presented.symlink_to(identity)
            self.sock_path = self.bridge / "sock"
            if max(len(str(self.sock_path)), len(str(self.presented))) > 100:
                raise SSHushError("askpass_path", "askpass bridge path is too long for the OpenSSH prompt")
            self.script = self.bridge / "askpass"
            self.script.write_text(_ASKPASS_SCRIPT, encoding="utf-8")
            os.chmod(self.script, 0o700)
            self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self._sock.bind(str(self.sock_path))
            os.chmod(self.sock_path, 0o600)
            self._sock.listen(1)
            self._sock.settimeout(0.2)
        except Exception:
            self._secret = b""
            if self._sock is not None:
                self._sock.close()
            shutil.rmtree(self.bridge, ignore_errors=True)
            raise
        self._stop = threading.Event()
        self._sent = False
        self._thread = threading.Thread(target=self._serve, name="sshush-askpass", daemon=True)
        self._thread.start()

    def _serve(self) -> None:
        assert self._sock is not None
        while not self._stop.is_set() and not self._sent:
            try:
                conn, _addr = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            try:
                if self._sent or self._stop.is_set() or not self._secret:
                    return
                conn.sendall(self._secret)
                self._sent = True
                self._secret = b""
            finally:
                conn.close()
                try:
                    self._sock.close()
                except OSError:
                    pass

    def child_env(self) -> dict[str, str]:
        return {
            "SSH_ASKPASS": str(self.script),
            "SSH_ASKPASS_REQUIRE": "force",
            "SSHUSH_ASKPASS_SOCK": str(self.sock_path),
            "SSHUSH_KEY_PATH": str(self.presented),
            "DISPLAY": "sshush:0",
        }

    def close(self) -> None:
        self._stop.set()
        self._secret = b""
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=1)
        shutil.rmtree(self.bridge, ignore_errors=True)


def retarget_identity_file(config: Path, identity: Path) -> None:
    """Point a private ssh config at the short askpass identity symlink."""
    if config.is_symlink() or not config.is_file():
        raise SSHushError("ssh_config", "refusing to rewrite a missing or symlinked ssh config")
    if "'" in str(identity) or "\n" in str(identity):
        raise ValidationError("identity path must not contain quotes")
    lines = config.read_text(encoding="utf-8").splitlines()
    replacement = f"  IdentityFile {quote_config_token(str(identity))}"
    found = False
    rewritten: list[str] = []
    for line in lines:
        if line.startswith("  IdentityFile "):
            rewritten.append(replacement)
            found = True
        else:
            rewritten.append(line)
    if not found:
        raise SSHushError("ssh_config", "private ssh config has no IdentityFile")
    atomic_write(config, ("\n".join(rewritten) + "\n").encode("utf-8"), 0o600)


@dataclass(frozen=True)
class Completed:
    returncode: int
    stdout: bytes
    stderr: bytes
    timed_out: bool
    cancelled: bool


def _killpg(pid: int) -> None:
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        return


class StepClock:
    """A deadline that also trips a cancel event. Close it when the step returns."""

    def __init__(self, seconds: float, cancel: threading.Event) -> None:
        self.cancel = cancel
        self.fired = threading.Event()
        self.deadline = time.monotonic() + max(0.05, seconds)
        self._timer = threading.Timer(max(0.05, seconds), self._fire)
        self._timer.daemon = True
        self._timer.start()

    def _fire(self) -> None:
        self.fired.set()
        self.cancel.set()

    def remaining(self) -> float:
        return self.deadline - time.monotonic()

    def expired(self) -> bool:
        return self.fired.is_set() or self.remaining() <= 0

    def close(self) -> None:
        self._timer.cancel()


def run_group(
    argv: list[str],
    *,
    timeout: float,
    cancel: threading.Event | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run argv in its own process group. Return only after that group is gone."""
    if timeout <= 0:
        raise SSHushError("timeout", "the step exceeded its deadline")
    proc = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    deadline = time.monotonic() + timeout
    try:
        while proc.poll() is None:
            if (cancel is not None and cancel.is_set()) or time.monotonic() >= deadline:
                _killpg(proc.pid)
                proc.wait(timeout=2)
                raise SSHushError("timeout", "the step exceeded its deadline")
            time.sleep(0.05)
        out, err = proc.communicate(timeout=2)
        return subprocess.CompletedProcess(argv, proc.returncode, out, err)
    finally:
        if proc.poll() is None:
            _killpg(proc.pid)
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)


def run_bounded(
    argv: list[str],
    *,
    env: dict[str, str],
    timeout: float,
    stdin: bytes | None,
    cancel_event: threading.Event | None = None,
    pass_fds: tuple[int, ...] = (),
) -> Completed:
    if timeout <= 0 or timeout > 60:
        raise ValidationError("timeout must be between 0 and 60 seconds")
    if not argv or any(not isinstance(item, str) or "\x00" in item for item in argv):
        raise ValidationError("argv is not a list of safe strings")
    proc = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
        start_new_session=True,
        pass_fds=pass_fds,
        close_fds=True,
    )
    out_chunks: list[bytes] = []
    err_chunks: list[bytes] = []
    limit = 1_048_576

    def reader(stream: object, sink: list[bytes]) -> None:
        assert hasattr(stream, "read")
        while True:
            chunk = stream.read(4096)
            if not chunk:
                break
            sink.append(chunk)
            if sum(len(part) for part in sink) > limit:
                _killpg(proc.pid)
                break

    threads = [
        threading.Thread(target=reader, args=(proc.stdout, out_chunks), daemon=True),
        threading.Thread(target=reader, args=(proc.stderr, err_chunks), daemon=True),
    ]
    for thread in threads:
        thread.start()
    if stdin is not None and proc.stdin is not None:
        try:
            proc.stdin.write(stdin)
            proc.stdin.close()
        except BrokenPipeError:
            pass
    deadline = time.monotonic() + timeout
    timed_out = False
    cancelled = False
    while proc.poll() is None:
        if cancel_event is not None and cancel_event.is_set():
            cancelled = True
            _killpg(proc.pid)
            break
        if time.monotonic() >= deadline:
            timed_out = True
            _killpg(proc.pid)
            break
        time.sleep(0.05)
    for thread in threads:
        thread.join(timeout=1)
    rc = proc.wait(timeout=3)
    return Completed(rc, b"".join(out_chunks)[:limit], b"".join(err_chunks)[:limit], timed_out, cancelled)


def host_alias(device_id: str) -> str:
    from sshush.ids import require_id

    require_id("dev", device_id)
    return "sshush-" + device_id


def build_ssh_argv(
    *,
    address: str,
    port: int,
    user: str,
    config_path: Path,
    host_alias_value: str,
    bind_address: str | None,
    remote_command: str,
    batch_mode: bool = True,
) -> list[str]:
    normalized = normalize_ip(address)
    if normalized.startswith("-"):
        raise ValidationError("address looks like an option")
    number = parse_port(port)
    account = username(user)
    if not host_alias_value.startswith("sshush-dev_") or any(ch.isspace() for ch in host_alias_value):
        raise ValidationError("host alias is not a managed token")
    argv = [
        ssh_bin(),
        "-F",
        str(config_path),
        "-o",
        "BatchMode=yes" if batch_mode else "BatchMode=no",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "UpdateHostKeys=no",
        "-o",
        "IdentitiesOnly=yes",
        "-o",
        "IdentityAgent=none",
        "-o",
        "ForwardAgent=no",
        "-o",
        "ClearAllForwardings=yes",
        "-o",
        "ProxyJump=none",
        "-o",
        "ProxyCommand=none",
        "-o",
        "CanonicalizeHostname=no",
        "-o",
        "PermitLocalCommand=no",
        "-o",
        "PreferredAuthentications=publickey",
        "-o",
        "PasswordAuthentication=no",
        "-o",
        "KbdInteractiveAuthentication=no",
        "-o",
        "NumberOfPasswordPrompts=0" if batch_mode else "NumberOfPasswordPrompts=1",
        "-o",
        f"HostKeyAlias={host_alias_value}",
        "-o",
        f"Port={number}",
        "-l",
        account,
    ]
    if bind_address:
        bind = normalize_ip(bind_address)
        argv.extend(["-o", f"BindAddress={bind}"])
    # IPv6 zone ids stay in one argv element. OpenSSH accepts them without a local shell.
    argv.append(normalized)
    argv.append(remote_command)
    return argv


def build_connect_argv(**kwargs: object) -> list[str]:
    fields = dict(kwargs)
    fields["remote_command"] = "echo sshush-ok"
    return build_ssh_argv(**fields)  # type: ignore[arg-type]


def build_keyscan_argv(address: str, port: int) -> list[str]:
    normalized = normalize_ip(address)
    number = parse_port(port)
    target = normalized.split("%", 1)[0]
    if target.startswith("-"):
        raise ValidationError("refusing to scan an option-like address")
    return [keyscan_bin(), "-T", "5", "-t", "ed25519", "-p", str(number), target]


def build_fetch_argv(**kwargs: object) -> list[str]:
    fields = dict(kwargs)
    fields["remote_command"] = FETCH_PUBKEY_COMMAND
    return build_ssh_argv(**fields)  # type: ignore[arg-type]


def build_install_argv(**kwargs: object) -> list[str]:
    fields = dict(kwargs)
    fields["remote_command"] = REMOTE_AUTHORIZED_KEYS_SCRIPT
    return build_ssh_argv(**fields)  # type: ignore[arg-type]


def render_client_fragment(
    *,
    device_id: str,
    address: str,
    port: int,
    user: str,
    identity_file: Path,
    known_hosts: Path,
) -> str:
    alias = host_alias(device_id)
    normalized = normalize_ip(address)
    account = username(user)
    number = parse_port(port)
    iface_note = ""
    if "%" in normalized:
        iface_note = interface_name(normalized.split("%", 1)[1])
    lines = [
        "# Generated by SSHush into its private state directory.",
        "# This file is not written to ~/.ssh/config.",
        f"Host {alias}",
        f"  HostName {normalized}",
        f"  Port {number}",
        f"  User {account}",
        f"  IdentityFile {quote_config_token(str(identity_file))}",
        "  IdentitiesOnly yes",
        "  IdentityAgent none",
        "  ForwardAgent no",
        "  ProxyJump none",
        "  ProxyCommand none",
        f"  UserKnownHostsFile {quote_config_token(str(known_hosts))}",
        "  GlobalKnownHostsFile /dev/null",
        "  StrictHostKeyChecking yes",
        "  UpdateHostKeys no",
        "  CanonicalizeHostname no",
        "  ClearAllForwardings yes",
        "  BatchMode yes",
        "  ConnectTimeout 8",
    ]
    if iface_note:
        lines.append(f"  # zone {iface_note}")
    lines.append("")
    return "\n".join(lines)


def render_known_hosts(entries: list[tuple[str, str]]) -> str:
    """entries are (alias, public key line). One identity line per alias."""
    lines = ["# sshush managed known_hosts"]
    seen: set[str] = set()
    for alias, public_line in entries:
        if alias in seen:
            raise ValidationError("duplicate host alias")
        seen.add(alias)
        if not alias.startswith("sshush-dev_"):
            raise ValidationError("refusing to write an unmanaged known_hosts alias")
        from sshush.keys import parse_public_key

        parsed = parse_public_key(public_line)
        lines.append(f"{alias} {parsed.key_type} {parsed.blob_b64}")
    lines.append("")
    return "\n".join(lines)
