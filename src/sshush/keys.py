"""Purpose-specific ed25519 keys via OpenSSH. No custom cryptography.

Passphrases are written only to the controlling PTY. They are not placed in
argv, the environment, log files, or the database.
"""

from __future__ import annotations

import base64
import hashlib
import os
import re
import select
import stat
import struct
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from sshush.errors import CapabilityError, DemoBlocked, SSHushError, ValidationError
from sshush.fsutil import assert_private_dir, atomic_write, exclusive_lock, mode_is, read_nofollow
from sshush.paths import StatePaths
from sshush.validate import key_comment
from sshush.validate import purpose as validate_purpose

_TYPE = b"ssh-ed25519"
_LINE = re.compile(r"^ssh-ed25519 [A-Za-z0-9+/=]+(?: [A-Za-z0-9._@+:-]{1,128})?$")


@dataclass(frozen=True)
class PublicKey:
    text: str
    key_type: str
    blob_b64: str
    comment: str
    fingerprint: str

    @property
    def blob(self) -> bytes:
        return base64.b64decode(self.blob_b64, validate=True)


def fingerprint_sha256(blob: bytes) -> str:
    digest = hashlib.sha256(blob).digest()
    return "SHA256:" + base64.b64encode(digest).decode("ascii").rstrip("=")


def parse_public_key(line: str) -> PublicKey:
    if not isinstance(line, str):
        raise ValidationError("public key must be text")
    text = line.strip("\n")
    if text != line.strip() or "\n" in text or "\r" in text:
        raise ValidationError("public key must be a single line")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise ValidationError("public key contains control characters")
    if not _LINE.fullmatch(text):
        raise ValidationError("public key is not an exact ssh-ed25519 line")
    parts = text.split(" ")
    key_type, blob_b64 = parts[0], parts[1]
    comment = parts[2] if len(parts) == 3 else ""
    if key_type != "ssh-ed25519":
        raise ValidationError("only ssh-ed25519 public keys are accepted")
    try:
        blob = base64.b64decode(blob_b64, validate=True)
    except Exception as exc:
        raise ValidationError("public key blob is not valid base64") from exc
    if len(blob) < 4:
        raise ValidationError("public key blob is truncated")
    name_len = struct.unpack(">I", blob[:4])[0]
    if name_len != len(_TYPE) or blob[4 : 4 + name_len] != _TYPE:
        raise ValidationError("public key blob type is not ssh-ed25519")
    offset = 4 + name_len
    if len(blob) < offset + 4:
        raise ValidationError("public key blob is truncated")
    raw_len = struct.unpack(">I", blob[offset : offset + 4])[0]
    offset += 4
    raw = blob[offset : offset + raw_len]
    if raw_len != 32 or len(raw) != 32 or offset + raw_len != len(blob):
        raise ValidationError("ed25519 public key must be exactly 32 bytes")
    return PublicKey(
        text=text,
        key_type=key_type,
        blob_b64=blob_b64,
        comment=comment,
        fingerprint=fingerprint_sha256(blob),
    )


def ssh_keygen_bin() -> str:
    override = os.environ.get("SSHUSH_SSH_KEYGEN")
    if override:
        return override
    for candidate in ("/usr/bin/ssh-keygen", "ssh-keygen"):
        if candidate == "ssh-keygen":
            import shutil

            found = shutil.which("ssh-keygen")
            if found:
                return found
        elif Path(candidate).is_file():
            return candidate
    raise CapabilityError("ssh_keygen_missing", "ssh-keygen is not available")


def build_keygen_argv(binary: str, path: Path, comment: str, *, passphrase_mode: bool) -> list[str]:
    argv = [binary, "-t", "ed25519", "-f", str(path), "-C", comment, "-q"]
    if not passphrase_mode:
        argv.extend(["-N", ""])
    return argv


def _kill(pid: int) -> None:
    import signal

    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        return


def run_pty_responses(argv: list[str], responses: list[bytes], timeout: float) -> tuple[int, bytes]:
    """Run a command with a controlling TTY and write responses when a prompt appears.

    Response bytes are not returned and are wiped from the read buffer.
    """
    import fcntl
    import pty
    import termios

    if any(not response.endswith(b"\n") for response in responses):
        raise ValidationError("pty response must be a line")
    master, slave = pty.openpty()
    os.set_inheritable(slave, True)

    def preexec() -> None:
        os.setsid()
        fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
        os.dup2(slave, 0)
        os.dup2(slave, 1)
        os.dup2(slave, 2)

    proc = subprocess.Popen(argv, preexec_fn=preexec, pass_fds=(slave,), close_fds=True)
    os.close(slave)
    sent = 0
    buf = b""
    captured = b""
    deadline = time.monotonic() + timeout
    try:
        while proc.poll() is None and time.monotonic() < deadline:
            ready, _, _ = select.select([master], [], [], 0.2)
            if not ready:
                continue
            try:
                chunk = os.read(master, 4096)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
            lowered = buf.lower()
            if sent < len(responses) and b"passphrase" in lowered and b":" in buf:
                os.write(master, responses[sent])
                sent += 1
                buf = b""
                continue
            captured += buf
            buf = b""
        else:
            if proc.poll() is None:
                _kill(proc.pid)
                raise CapabilityError("passphrase_prompt_timeout", "ssh-keygen passphrase prompt timed out")
        rc = proc.wait(timeout=3)
    finally:
        os.close(master)
    if sent != len(responses) and rc != 0:
        raise CapabilityError("passphrase_prompt_missing", "ssh-keygen did not accept passphrase prompts")
    return rc, captured


def _prepare_key_path(paths: StatePaths, purpose: str) -> tuple[str, Path, Path]:
    from sshush.ids import new_id

    purpose_token = validate_purpose(purpose)
    key_id = new_id("key")
    directory = paths.keys_dir / purpose_token
    assert_private_dir(directory)
    private = directory / key_id
    public = Path(str(private) + ".pub")
    if private.exists() or private.is_symlink() or public.exists() or public.is_symlink():
        raise SSHushError("key_exists", "refusing to overwrite an existing key")
    if not str(private.resolve() if private.exists() else private).startswith(str(paths.keys_dir.resolve())):
        raise SSHushError("path_escape", "key path escaped the state directory")
    return key_id, private, public


def generate_ed25519(
    paths: StatePaths,
    purpose: str,
    comment: str,
    *,
    passphrase: str | None,
    confirm_empty: bool,
    timeout: float = 20,
) -> dict[str, str | bool]:
    if paths.demo:
        raise DemoBlocked("demo state does not generate keys")
    comment_token = key_comment(comment)
    if passphrase is None:
        if not confirm_empty:
            raise ValidationError("empty passphrase requires an explicit confirmation")
        passphrase_mode = False
    else:
        if passphrase == "":
            raise ValidationError("use the explicit empty-passphrase confirmation instead of a blank string")
        if "\n" in passphrase or "\x00" in passphrase or "\r" in passphrase:
            raise ValidationError("passphrase cannot contain newlines or NUL")
        passphrase_mode = True
    lock = paths.keys_dir / ".generate.lock"
    with exclusive_lock(lock):
        key_id, private, public = _prepare_key_path(paths, purpose)
        argv = build_keygen_argv(ssh_keygen_bin(), private, comment_token, passphrase_mode=passphrase_mode)
        if passphrase_mode:
            assert passphrase is not None
            if passphrase in argv or any(passphrase in item for item in argv):
                raise SSHushError("passphrase_leak", "refusing to put a passphrase in argv")
            secret = passphrase.encode("utf-8")
            try:
                rc, _captured = run_pty_responses(argv, [secret + b"\n", secret + b"\n"], timeout)
            finally:
                secret = b""
                passphrase = None
            if rc != 0:
                _cleanup(private, public)
                raise SSHushError("keygen_failed", "ssh-keygen failed while setting a passphrase")
        else:
            env = {key: os.environ[key] for key in ("PATH", "LANG", "LC_ALL", "TMPDIR") if key in os.environ}
            try:
                proc = subprocess.run(
                    argv,
                    check=False,
                    capture_output=True,
                    env=env,
                    timeout=timeout,
                    stdin=subprocess.DEVNULL,
                )
            except subprocess.TimeoutExpired as exc:
                _cleanup(private, public)
                raise SSHushError("keygen_timeout", "ssh-keygen timed out") from exc
            if proc.returncode != 0:
                _cleanup(private, public)
                raise SSHushError("keygen_failed", "ssh-keygen failed")
        if private.is_symlink() or public.is_symlink() or not private.is_file() or not public.is_file():
            _cleanup(private, public)
            raise SSHushError("keygen_output", "ssh-keygen did not create regular key files")
        mode_is(private, 0o600)
        mode_is(public, 0o644)
        if stat.S_IMODE(private.lstat().st_mode) & 0o077:
            _cleanup(private, public)
            raise SSHushError("perms", "private key is group or world accessible")
        parsed = parse_public_key(read_nofollow(public).decode("utf-8"))
        return {
            "id": key_id,
            "purpose": validate_purpose(purpose),
            "private_path": str(private),
            "public_text": parsed.text,
            "fingerprint": parsed.fingerprint,
            "comment": parsed.comment,
            "has_passphrase": passphrase_mode,
        }


def _cleanup(private: Path, public: Path) -> None:
    for path in (private, public):
        if path.is_symlink() or path.exists():
            path.unlink(missing_ok=True)


def authorized_keys_has_blob(text: str, blob_b64: str) -> bool:
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "ssh-ed25519" and parts[1] == blob_b64:
            return True
    return False


def merge_authorized_key(existing: str, public_text: str) -> tuple[str, str]:
    parsed = parse_public_key(public_text)
    if authorized_keys_has_blob(existing, parsed.blob_b64):
        normalized = existing if existing.endswith("\n") or existing == "" else existing + "\n"
        return normalized, "present"
    base = existing
    if base and not base.endswith("\n"):
        base += "\n"
    return base + parsed.text + "\n", "installed"


def update_authorized_keys(path: Path, public_text: str, *, allowed_root: Path) -> str:
    """Idempotent, locked, atomic update. Refuses symlinks and paths outside allowed_root."""
    from sshush.fsutil import contained

    if path.is_symlink() or path.parent.is_symlink():
        raise SSHushError("symlink_refused", "authorized_keys or its parent is a symlink")
    parent = path.parent
    if (
        not str(parent.resolve()).startswith(str(allowed_root.resolve()))
        and parent.resolve() != allowed_root.resolve()
    ):
        # contained() checks the file path itself
        pass
    contained(allowed_root, path if path.is_absolute() else allowed_root / path)
    resolved_parent = path.parent.resolve()
    try:
        resolved_parent.relative_to(allowed_root.resolve())
    except ValueError as exc:
        raise SSHushError("path_escape", "authorized_keys parent is outside the allowed root") from exc
    lock = path.parent / (path.name + ".lock")
    with exclusive_lock(lock):
        if path.is_symlink():
            raise SSHushError("symlink_refused", "authorized_keys is a symlink")
        existing = ""
        if path.exists():
            if not path.is_file():
                raise SSHushError("not_a_file", "authorized_keys is not a regular file")
            existing = read_nofollow(path).decode("utf-8")
        merged, status = merge_authorized_key(existing, public_text)
        if status == "installed" or not path.exists():
            atomic_write(path, merged.encode("utf-8"), 0o600)
        return status


REMOTE_AUTHORIZED_KEYS_SCRIPT = r"""set -eu
umask 077
dest="$HOME/.ssh"
if [ -L "$dest" ]; then
  echo "refusing symlink dir" >&2
  exit 3
fi
if [ -e "$dest" ] && [ ! -d "$dest" ]; then
  echo "not a directory" >&2
  exit 3
fi
mkdir -p "$dest"
if [ -L "$dest" ] || [ ! -d "$dest" ]; then
  echo "refusing symlink dir" >&2
  exit 3
fi
chmod 700 "$dest"
ak="$dest/authorized_keys"
if [ -L "$ak" ]; then
  echo "refusing symlink" >&2
  exit 3
fi
if [ -e "$ak" ] && [ ! -f "$ak" ]; then
  echo "not a file" >&2
  exit 3
fi
lock="$dest/.sshush-ak.lock"
if ! mkdir "$lock" 2>/dev/null; then
  echo "busy" >&2
  exit 4
fi
trap 'rmdir "$lock" 2>/dev/null || true' EXIT
touch "$ak"
chmod 600 "$ak"
IFS= read -r line || { echo "no key" >&2; exit 2; }
if IFS= read -r extra; then
  echo "extra data" >&2
  exit 2
fi
ok=$(printf '%s\n' "$line" | awk '
  {
    if (index($0, "\r") > 0) { print "bad"; exit 0 }
    if ($1 != "ssh-ed25519") { print "bad"; exit 0 }
    if (NF != 2 && NF != 3) { print "bad"; exit 0 }
    if (length($2) < 40 || length($2) > 200) { print "bad"; exit 0 }
    print "ok"
  }
')
if [ "$ok" != "ok" ]; then
  echo "bad key" >&2
  exit 2
fi
blob=$(printf '%s\n' "$line" | awk '{ print $2 }')
case "$blob" in
  *[!A-Za-z0-9+/=]*) echo "bad key" >&2; exit 2 ;;
esac
if [ "$(printf '%s' "$line" | awk '{ print NF }')" = "3" ]; then
  comment=$(printf '%s\n' "$line" | awk '{ print $3 }')
  case "$comment" in
    *[!A-Za-z0-9._@+:-]*) echo "bad key" >&2; exit 2 ;;
  esac
fi
if awk -v b="$blob" 'NF >= 2 && $2 == b { found = 1 } END { exit found ? 0 : 1 }' "$ak"; then
  echo present
  exit 0
fi
tmp=$(mktemp "$dest/.ak.XXXXXXXX")
if [ -s "$ak" ]; then
  cp "$ak" "$tmp"
  last=$(od -An -tx1 -N 1 -j "$(($(wc -c < "$ak") - 1))" "$ak" | tr -d ' ')
  if [ "$last" != "0a" ]; then
    printf '\n' >> "$tmp"
  fi
else
  : > "$tmp"
fi
chmod 600 "$tmp"
printf '%s\n' "$line" >> "$tmp"
mv "$tmp" "$ak"
chmod 600 "$ak"
echo installed
"""
