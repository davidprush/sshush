"""Keep tests off the operator's real home directory and off the network."""

from __future__ import annotations

import socket

import pytest


@pytest.fixture(autouse=True, scope="session")
def planted_pem_for_every_worker():
    """xdist workers that never run test_110 still import PLANTED; fill pem once per process."""
    from tests.test_110_ops_centre import ensure_planted_pem
    ensure_planted_pem()


@pytest.fixture(autouse=True)
def placeholder_fleet(monkeypatch):
    """SSHush has no built-in fleet; tests use the placeholder example (host-a ... host-m,
    192.0.2.x, 169.254.77.x) unless a test writes its own <state>/fleet.json."""
    import json

    from sshush.mesh import fleet

    monkeypatch.setattr(fleet, "_fallback", lambda: json.loads(fleet.example_text()))


@pytest.fixture(autouse=True)
def isolated_env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    state = tmp_path / "default-state"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("SSHUSH_STATE_DIR", str(state))
    monkeypatch.delenv("SSHUSH_ALLOW_USER_SSH", raising=False)
    monkeypatch.delenv("SSHUSH_DEMO_STATE_DIR", raising=False)
    # Tests that need NO_COLOR set it themselves.
    monkeypatch.delenv("NO_COLOR", raising=False)
    for name in (
        "ALL_PROXY",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "http_proxy",
        "https_proxy",
        "SSH_AUTH_SOCK",
        "GIT_SSH_COMMAND",
    ):
        monkeypatch.setenv(name, "should-not-leak")

    def blocked(*args, **kwargs):
        raise AssertionError(f"unexpected getaddrinfo {args!r}")

    monkeypatch.setattr(socket, "getaddrinfo", blocked)
    return tmp_path


@pytest.fixture
def state_dir(tmp_path):
    path = tmp_path / "state"
    path.mkdir()
    return path
