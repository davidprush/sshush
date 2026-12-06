from __future__ import annotations

import base64
import os
import stat
import struct
import subprocess
from pathlib import Path

import pytest

from sshush.backend import Backend
from sshush.errors import SSHushError, ValidationError
from sshush.fsutil import atomic_write
from sshush.keys import (
    REMOTE_AUTHORIZED_KEYS_SCRIPT,
    build_keygen_argv,
    generate_ed25519,
    parse_public_key,
    update_authorized_keys,
)
from sshush.paths import open_state


def _sample(raw: bytes | None = None, comment: str = "lab") -> str:
    material = raw or b"\x11" * 32
    blob = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + material
    return f"ssh-ed25519 {base64.b64encode(blob).decode()} {comment}"


def test_public_key_parser_rejects_malformed_lines():
    parsed = parse_public_key(_sample())
    assert parsed.fingerprint.startswith("SHA256:")
    assert parse_public_key(_sample()).fingerprint == parsed.fingerprint
    bad = [
        "ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABgQC7 comment",
        _sample() + "\n" + _sample(b"\x22" * 32),
        "ssh-ed25519 !!! comment",
        "ssh-ed25519 " + base64.b64encode(b"nope").decode(),
        _sample(comment="bad comment"),
        "ssh-ed25519 " + parsed.blob_b64 + " bad\nline",
        _sample().replace("ssh-ed25519", "ssh-ed25519\x1b"),
    ]
    for item in bad:
        with pytest.raises(ValidationError):
            parse_public_key(item)


def test_real_ssh_keygen_fingerprint_matches_parser(tmp_path: Path):
    paths = open_state(tmp_path / "state", demo=False)
    record = generate_ed25519(paths, "mesh", "alice@lab", passphrase=None, confirm_empty=True)
    private = Path(str(record["private_path"]))
    assert private.is_file() and not private.is_symlink()
    assert stat.S_IMODE(private.stat().st_mode) == 0o600
    listed = subprocess.check_output(["ssh-keygen", "-lf", str(private) + ".pub"], text=True)
    assert record["fingerprint"] in listed
    again = tmp_path / "occupied"
    again.mkdir()
    # A second generation gets a new id and does not overwrite the first file.
    other = generate_ed25519(paths, "mesh", "alice@lab", passphrase=None, confirm_empty=True)
    assert other["private_path"] != record["private_path"]
    assert private.read_bytes()


def test_passphrase_not_in_argv_env_or_state(tmp_path: Path):
    paths = open_state(tmp_path / "state", demo=False)
    secret = "horse-battery-staple-99"
    argv = build_keygen_argv("/usr/bin/ssh-keygen", tmp_path / "k", "alice@lab", passphrase_mode=True)
    assert secret not in argv and "-N" not in argv
    record = generate_ed25519(paths, "mesh", "alice@lab", passphrase=secret, confirm_empty=False)
    blob = b""
    for path in paths.root.rglob("*"):
        if path.is_file() and not path.is_symlink():
            blob += path.read_bytes()
    assert secret.encode() not in blob
    # The private key actually requires the passphrase. Wrong input fails, right input returns the pub line.
    from sshush.keys import run_pty_responses

    wrong = run_pty_responses(["ssh-keygen", "-y", "-f", str(record["private_path"])], [b"nope\n"], 10)
    assert wrong[0] != 0
    right = run_pty_responses(
        ["ssh-keygen", "-y", "-f", str(record["private_path"])],
        [secret.encode() + b"\n"],
        10,
    )
    assert right[0] == 0
    assert b"ssh-ed25519" in right[1]


def test_symlink_and_duplicate_authorized_keys(tmp_path: Path):
    root = tmp_path / "root"
    root.mkdir()
    target = root / "authorized_keys"
    key_a = _sample(b"\x01" * 32, "a")
    key_b = _sample(b"\x02" * 32, "b")
    prefix = _sample(b"\x01" * 31 + b"\x03", "prefix")
    assert update_authorized_keys(target, key_a, allowed_root=root) == "installed"
    assert update_authorized_keys(target, key_a, allowed_root=root) == "present"
    assert update_authorized_keys(target, key_b, allowed_root=root) == "installed"
    text = target.read_text()
    assert text.count(parse_public_key(key_a).blob_b64) == 1
    assert update_authorized_keys(target, prefix, allowed_root=root) == "installed"
    outside = tmp_path / "secret"
    outside.write_text("keep", encoding="utf-8")
    link = root / "linked"
    link.symlink_to(outside)
    with pytest.raises(SSHushError):
        update_authorized_keys(link, key_a, allowed_root=root)
    assert outside.read_text() == "keep"
    escaped = tmp_path / "outside-keys"
    with pytest.raises(SSHushError):
        update_authorized_keys(escaped, key_a, allowed_root=root)


def test_atomic_write_preserves_original_on_failure(tmp_path: Path, monkeypatch):
    path = tmp_path / "file"
    path.write_text("original", encoding="utf-8")

    def boom(*args, **kwargs):
        raise OSError("disk")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        atomic_write(path, b"new")
    assert path.read_text() == "original"
    assert list(tmp_path.glob(".tmp-*")) == []


def test_remote_script_is_idempotent_and_rejects_junk(tmp_path: Path):
    home = tmp_path / "remote-home"
    home.mkdir()
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
    key = _sample() + "\n"
    first = subprocess.run(
        ["sh", "-c", REMOTE_AUTHORIZED_KEYS_SCRIPT],
        input=key,
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    second = subprocess.run(
        ["sh", "-c", REMOTE_AUTHORIZED_KEYS_SCRIPT],
        input=key,
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert first.returncode == 0 and "installed" in first.stdout
    assert second.returncode == 0 and "present" in second.stdout
    blob = parse_public_key(_sample()).blob_b64
    body = (home / ".ssh" / "authorized_keys").read_text()
    assert body.count(blob) == 1
    bad = subprocess.run(
        ["sh", "-c", REMOTE_AUTHORIZED_KEYS_SCRIPT],
        input="ssh-rsa AAAA\n",
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert bad.returncode != 0
    assert "ssh-keygen" not in REMOTE_AUTHORIZED_KEYS_SCRIPT
    link = home / ".ssh" / "authorized_keys"
    link.unlink()
    outside = tmp_path / "x"
    outside.write_text("safe", encoding="utf-8")
    link.symlink_to(outside)
    refused = subprocess.run(
        ["sh", "-c", REMOTE_AUTHORIZED_KEYS_SCRIPT],
        input=key,
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert refused.returncode != 0
    assert outside.read_text() == "safe"


def test_demo_does_not_generate_keys(tmp_path: Path):
    backend = Backend(tmp_path / "demo", demo=True)
    with pytest.raises(SSHushError) as caught:
        backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    assert caught.value.code == "demo_blocked"
    assert list(backend.paths.keys_dir.rglob("*")) == []
    assert backend.jobs.list_jobs()[0]["status"] == "blocked"
