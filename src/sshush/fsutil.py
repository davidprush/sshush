"""Atomic writes, symlink refusal, and directory locking."""

from __future__ import annotations

import os
import stat
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from sshush.errors import SSHushError, ValidationError


def _reject_symlink(path: Path) -> None:
    if path.is_symlink():
        raise SSHushError("symlink_refused", f"refusing to follow symlink {path.name}")


def assert_private_dir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    _reject_symlink(path)
    st = path.lstat()
    if not stat.S_ISDIR(st.st_mode):
        raise SSHushError("not_a_directory", "state path is not a directory")
    if st.st_uid != os.getuid():
        raise SSHushError("dir_owner", "state directory is not owned by this user")
    if st.st_mode & 0o077:
        os.chmod(path, 0o700)
        st = path.lstat()
        if st.st_mode & 0o077:
            raise SSHushError("dir_perms", "could not make directory private")


def assert_regular_nofollow(path: Path) -> None:
    if path.is_symlink():
        raise SSHushError("symlink_refused", f"refusing to follow symlink {path.name}")
    if path.exists() and not path.is_file():
        raise SSHushError("not_a_file", f"{path.name} is not a regular file")


def contained(root: Path, candidate: Path) -> Path:
    """Require a lexical path to stay inside root. Every existing component must not be a symlink."""
    root_real = root.resolve()
    if root.is_symlink() or not root_real.is_dir():
        raise ValidationError("root is not a real directory")
    target = candidate if candidate.is_absolute() else root_real / candidate
    lexical = Path(os.path.normpath(str(target)))
    try:
        relative = lexical.relative_to(root_real)
    except ValueError as exc:
        raise ValidationError("path escapes state directory") from exc
    current = root_real
    for part in relative.parts:
        if part in {"", ".", ".."}:
            raise ValidationError("path component is not allowed")
        current = current / part
        if current.is_symlink():
            raise SSHushError("symlink_refused", "refusing to follow symlink inside state")
    return current


def atomic_write(path: Path, data: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    assert_private_dir(path.parent)
    if path.is_symlink():
        raise SSHushError("symlink_refused", "refusing to replace a symlink")
    if path.exists() and not path.is_file():
        raise SSHushError("not_a_file", "refusing to replace a non-file")
    fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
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
        if tmp.exists() or tmp.is_symlink():
            tmp.unlink(missing_ok=True)
        raise
    else:
        if tmp.exists():
            tmp.unlink(missing_ok=True)


def read_nofollow(path: Path, limit: int = 1_048_576) -> bytes:
    assert_regular_nofollow(path)
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise SSHushError("not_a_file", "expected a regular file")
        if st.st_size > limit:
            raise SSHushError("too_large", "file exceeds read limit")
        return os.read(fd, limit)
    finally:
        os.close(fd)


@contextmanager
def exclusive_lock(lock_path: Path) -> Iterator[None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    assert_private_dir(lock_path.parent)
    if lock_path.is_symlink():
        raise SSHushError("symlink_refused", "refusing to lock through a symlink")
    import fcntl

    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


class PrivateConnection:
    """SQLite connection opened without following a symlink."""

    def __init__(self, path: Path) -> None:
        import sqlite3

        if path.is_symlink():
            raise SSHushError("symlink_refused", f"{path.name} is a symlink")
        flags = os.O_RDWR | os.O_CREAT
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        fd = os.open(path, flags, 0o600)
        self._fd: int | None = None
        try:
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                raise SSHushError("not_a_file", f"{path.name} is not a regular file")
            if st.st_uid != os.getuid():
                raise SSHushError("dir_owner", f"{path.name} is not owned by this user")
            if stat.S_IMODE(st.st_mode) & 0o077:
                os.fchmod(fd, 0o600)
            os.close(fd)
            fd = -1
            again = path.lstat()
            if stat.S_ISLNK(again.st_mode) or (again.st_dev, again.st_ino) != (st.st_dev, st.st_ino):
                raise SSHushError("symlink_refused", "database path changed during open")
            # /dev/fd SQLite is Linux-specific and was not verified on macOS.
            # Open the checked regular path instead.
            self._conn = sqlite3.connect(path, isolation_level=None)
            self._conn.row_factory = sqlite3.Row
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.execute("PRAGMA busy_timeout=5000")
            self._conn.execute("PRAGMA journal_mode=WAL")
        except Exception:
            if fd >= 0:
                os.close(fd)
            self._fd = None
            raise

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)

    def __enter__(self) -> PrivateConnection:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def close(self) -> None:
        self._conn.close()


def mode_is(path: Path, expected: int) -> None:
    st = path.lstat()
    if stat.S_ISLNK(st.st_mode):
        raise SSHushError("symlink_refused", "symlink where a file was required")
    actual = stat.S_IMODE(st.st_mode)
    if actual != expected:
        os.chmod(path, expected)
        actual = stat.S_IMODE(path.lstat().st_mode)
        if actual & 0o077:
            raise SSHushError("perms", "file remained group or world accessible")
