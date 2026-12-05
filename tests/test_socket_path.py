"""Service socket path vs AF_UNIX limits (macOS sun_path is 104 bytes)."""

from __future__ import annotations

import os
import socket
import stat
from pathlib import Path

import pytest

from sshush.backend import Backend
from sshush.errors import SSHushError
from sshush.paths import SOCKET_PATH_MAX, StatePaths, short_socket_dir


def _long_root(tmp_path: Path) -> Path:
    root = tmp_path / ("x" * 60) / ("y" * 40) / "state"
    assert len(str(root / "service.sock")) > 104
    return root


def test_long_state_path_cannot_bind_directly_reproduces_mac_failure(tmp_path):
    # Reproduces the rc4 Mac failure class on Linux: a socket path past sun_path.
    path = tmp_path / ("z" * 120) / "service.sock"
    path.parent.mkdir()
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    with pytest.raises(OSError):
        sock.bind(str(path))
    sock.close()


def test_short_path_is_used_for_long_roots_and_is_private(tmp_path):
    paths = StatePaths(_long_root(tmp_path), demo=False)
    sock = paths.socket_path
    assert len(os.fsencode(str(sock))) <= SOCKET_PATH_MAX
    assert sock.parent == short_socket_dir()
    st = sock.parent.lstat()
    assert stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode)
    assert st.st_uid == os.getuid() and (st.st_mode & 0o077) == 0
    other = StatePaths(_long_root(tmp_path / "other"), demo=False)
    assert other.socket_path != sock


def test_short_root_keeps_socket_in_state(tmp_path):
    root = Path("/tmp") / f"s{os.getpid()}"
    assert StatePaths(root, demo=False).socket_path == root / "service.sock"


def test_symlinked_socket_dir_is_refused(tmp_path, monkeypatch):
    fake = tmp_path / "tmp"
    fake.mkdir()
    (fake / f"sshush-{os.getuid()}").symlink_to(tmp_path)
    real_path = Path

    def patched(arg, *rest):
        if arg == "/tmp":
            return real_path(fake)
        return real_path(arg, *rest)

    monkeypatch.setattr("sshush.paths.Path", patched)
    with pytest.raises(SSHushError):
        short_socket_dir()


def test_service_starts_and_stops_with_a_long_state_path(tmp_path):
    from sshush.service import rpc, start_service, stop_service

    backend = Backend(_long_root(tmp_path), demo=True)
    try:
        assert start_service(backend.paths)
        assert rpc(backend.paths, "ping", timeout=1)
        assert stat.S_IMODE(backend.paths.socket_path.lstat().st_mode) == 0o600
    finally:
        stop_service(backend.paths)
    assert not backend.paths.socket_path.exists()


def test_start_error_includes_log_tail(tmp_path, monkeypatch):
    from sshush import service

    backend = Backend(tmp_path / "state", demo=True)
    backend.paths.service_log.write_text("boot\nOSError: AF_UNIX path too long\n", encoding="utf-8")

    class Dead:
        pid = 999999
        returncode = 1

        def poll(self):
            return 1

    monkeypatch.setattr(service.subprocess, "Popen", lambda *a, **k: Dead())
    with pytest.raises(SSHushError) as info:
        service.start_service(backend.paths, wait=1)
    assert "AF_UNIX path too long" in info.value.message
