"""Regressions for the stage 1 static QA blockers."""

from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from rich.segment import Segment
from rich.style import Style

from sshush.backend import Backend
from sshush.discover import MainRoute, discover_linux
from sshush.errors import SSHushError, ValidationError
from sshush.executors import ExecContext, _policy
from sshush.keys import REMOTE_AUTHORIZED_KEYS_SCRIPT, parse_public_key
from sshush.ssh import quote_config_token, write_isolated_config
from sshush.ui.app import SSHushApp
from tests.netutil import enable_on_link


def _sample_key(raw: bytes = b"\x21" * 32) -> str:
    import base64
    import struct

    blob = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + raw
    return f"ssh-ed25519 {base64.b64encode(blob).decode()} host"


def test_identity_file_none_ignores_ambient_key_and_spaces(tmp_path, monkeypatch):
    home = Path(os.environ["HOME"])
    ssh_dir = home / ".ssh"
    ssh_dir.mkdir(exist_ok=True)
    (ssh_dir / "config").write_text("Host *\n  IdentityFile ~/.ssh/id_ed25519\n", encoding="utf-8")
    state = tmp_path / "Application Support" / "sshush-eval"
    state.mkdir(parents=True)
    known = state / "known_hosts"
    known.write_text("# empty\n", encoding="utf-8")
    config = state / "client.conf"
    write_isolated_config(config, known_hosts=known, identity_file=None, extra=[])
    text = config.read_text()
    assert "IdentityFile none" in text
    assert quote_config_token(str(known)) in text
    probe = subprocess.run(
        ["ssh", "-F", str(config), "-G", "10.0.0.8"],
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert probe.returncode == 0, probe.stderr
    values = [line.split(" ", 1)[1] for line in probe.stdout.splitlines() if line.startswith("identityfile ")]
    assert values == ["none"]
    spaced_key = state / "purpose key"
    spaced_key.write_text("not-a-real-key\n", encoding="utf-8")
    write_isolated_config(config, known_hosts=known, identity_file=spaced_key, extra=[])
    probe = subprocess.run(
        ["ssh", "-F", str(config), "-G", "10.0.0.8"],
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )
    parsed = {
        line.split(" ", 1)[0]: line.split(" ", 1)[1]
        for line in probe.stdout.splitlines()
        if " " in line and line.split(" ", 1)[0] == "identityfile"
    }
    assert parsed["identityfile"] == str(spaced_key)


def test_dns_name_is_numeric_before_route_lookup(monkeypatch):
    seen: list[str] = []

    def fake_routes(addresses: list[str]):
        seen.extend(addresses)
        return [MainRoute("en0", __import__("ipaddress").ip_network("192.168.1.0/24"), False, on_link=True)]

    monkeypatch.setattr("sshush.policy.platform_routes", fake_routes)
    discovery = discover_linux(ifconfig_text=(Path(__file__).parent / "fixtures" / "macos-ifconfig.txt").read_text())

    backend = Backend(Path("/tmp") / "sshush-dns-route-test", demo=False)
    ctx = ExecContext(
        paths=backend.paths,
        inventory=backend.inventory,
        jobs=backend.jobs,
        cancel=threading.Event(),
        job_id="job_" + "ab" * 16,
        discovery=discovery,
        routes=None,
        resolver=lambda host, port: ["192.168.1.50", "10.0.0.8"] if host in {"machine.local", "studio.lan"} else [],
    )
    _policy(ctx, ["machine.local"])
    _policy(ctx, ["studio.lan"])
    assert seen[:2] == ["192.168.1.50", "10.0.0.8"]
    assert seen[2:] == ["192.168.1.50", "10.0.0.8"]
    with pytest.raises(ValidationError):
        from sshush.validate import normalize_ip

        normalize_ip("machine.local")


def test_fetch_rejects_unpinned_address_without_ssh(tmp_path):
    backend = Backend(tmp_path / "state", demo=False)
    address = enable_on_link(backend)
    device = backend.add_device(
        display="lab",
        origin_value="remote",
        user="alice",
        endpoints=[{"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    key = _sample_key()
    fingerprint = parse_public_key(key).fingerprint
    preview = backend.preview_enroll(device["id"], device["endpoints"][0]["id"], fingerprint, key)
    approval = backend.approve(preview, fingerprint)
    from sshush.executors import execute

    job = backend.jobs.create_job(
        action="ssh.enroll", status="running", payload=approval["payload"], approval_id=approval["id"]
    )
    assert (
        execute(
            ExecContext(
                backend.paths,
                backend.inventory,
                backend.jobs,
                threading.Event(),
                job["id"],
                routes=backend._routes(None, [address], 22, None),
            ),
            approval["payload"],
        )["status"]
        == "succeeded"
    )
    user = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    called = {"n": 0}

    def runner(*args, **kwargs):
        called["n"] += 1
        raise AssertionError("ssh should not run")

    payload = {
        "action": "ssh.fetch_pubkey",
        "dry_run": False,
        "policy_hash": backend.policy().fingerprint(),
        "device_id": device["id"],
        "endpoint_id": device["endpoints"][0]["id"],
        "address": "192.0.2.10",
        "port": 22,
        "username": "alice",
        "identity_key_id": user["id"],
        "fingerprint": fingerprint,
    }
    result = execute(
        ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), job["id"], runner=runner),
        payload,
    )
    assert result["status"] == "failed"
    assert called["n"] == 0


def _sshd_binary() -> str | None:
    for candidate in (
        os.environ.get("SSHUSH_SSHD", ""),
        "/usr/sbin/sshd",
        "/usr/bin/sshd",
        "/tmp/sshd-extract/usr/sbin/sshd",
    ):
        if candidate and Path(candidate).is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def test_askpass_answers_only_the_intended_key_prompt(tmp_path):
    backend = Backend(tmp_path / "state", demo=False)
    secret = "correct-horse-staple"
    record = backend.generate_key("mesh", "alice@lab", passphrase=secret, confirm_empty=False)
    identity = Path(str(record["private_path"]))
    from sshush.ssh import PassphraseAskpass

    bridge = PassphraseAskpass(secret, identity)
    try:
        assert secret not in bridge.script.read_text(encoding="utf-8")
        assert secret not in " ".join(bridge.child_env().values())
        assert bridge.presented.is_symlink()
        assert bridge.presented.resolve() == identity.resolve()
        assert len(str(bridge.presented)) <= 100
        env = {"PATH": os.environ["PATH"], **bridge.child_env()}
        password = subprocess.run(
            [str(bridge.script), "ubuntu@127.0.0.1's password: "],
            check=False,
            capture_output=True,
            env=env,
            timeout=5,
        )
        other = subprocess.run(
            [str(bridge.script), "Enter passphrase for key '/tmp/other-key': "],
            check=False,
            capture_output=True,
            env=env,
            timeout=5,
        )
        assert password.returncode != 0 and password.stdout == b""
        assert other.returncode != 0 and other.stdout == b""
        good = subprocess.run(
            [str(bridge.script), f"Enter passphrase for key '{bridge.presented}': "],
            check=False,
            capture_output=True,
            env=env,
            timeout=5,
        )
        assert good.returncode == 0
        assert good.stdout == secret.encode() + b"\n"
        again = subprocess.run(
            [str(bridge.script), f"Enter passphrase for key '{bridge.presented}': "],
            check=False,
            capture_output=True,
            env=env,
            timeout=5,
        )
        assert again.returncode != 0
    finally:
        bridge.close()
    assert not bridge.bridge.exists()
    assert secret.encode() not in backend.paths.jobs_db.read_bytes()
    assert secret.encode() not in backend.paths.inventory_db.read_bytes()


def test_encrypted_key_authenticates_to_ephemeral_sshd(tmp_path):
    sshd = _sshd_binary()
    if sshd is None:
        pytest.skip("sshd is not available; encrypted SSH authentication was not executed")
    import getpass
    import textwrap

    from sshush.executors import _run_ssh
    from sshush.ssh import build_ssh_argv, write_isolated_config

    backend = Backend(tmp_path / "state", demo=False)
    secret = "correct-horse-staple"
    record = backend.generate_key("mesh", "alice@lab", passphrase=secret, confirm_empty=False)
    identity = Path(str(record["private_path"]))
    host_priv = tmp_path / "hostkey"
    subprocess.check_call(["ssh-keygen", "-t", "ed25519", "-f", str(host_priv), "-N", "", "-q"])
    host_pub = Path(str(host_priv) + ".pub").read_text().split()
    ak = tmp_path / "authorized_keys"
    ak.write_text(record["public_text"] + "\n", encoding="utf-8")
    ak.chmod(0o600)
    host_priv.chmod(0o600)
    import socket

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    user = getpass.getuser()
    cfg = tmp_path / "sshd_config"
    cfg.write_text(
        textwrap.dedent(
            f"""
            Port {port}
            ListenAddress 127.0.0.1
            HostKey {host_priv}
            PidFile {tmp_path / "sshd.pid"}
            AuthorizedKeysFile {ak}
            PasswordAuthentication no
            KbdInteractiveAuthentication no
            ChallengeResponseAuthentication no
            PubkeyAuthentication yes
            UsePAM no
            StrictModes no
            PrintMotd no
            X11Forwarding no
            AllowTcpForwarding no
            AllowUsers {user}
            """
        ),
        encoding="utf-8",
    )
    log = (tmp_path / "sshd.log").open("w", encoding="utf-8")
    server = subprocess.Popen([sshd, "-f", str(cfg), "-D", "-e"], stdout=log, stderr=subprocess.STDOUT)
    bridges_before = set(Path("/tmp").glob("sshush-ask-*"))
    try:
        time.sleep(0.4)
        assert server.poll() is None, (tmp_path / "sshd.log").read_text(encoding="utf-8")
        alias = "sshush-dev_" + "cd" * 16
        known = backend.paths.known_hosts
        known.write_text(f"{alias} {host_pub[0]} {host_pub[1]}\n", encoding="utf-8")
        config = backend.paths.root / "client.conf"

        def invoke(passphrase: str, command: str, cancel: threading.Event | None = None):
            write_isolated_config(
                config, known_hosts=known, identity_file=identity, extra=[], batch_mode=False
            )
            argv = build_ssh_argv(
                address="127.0.0.1",
                port=port,
                user=user,
                config_path=config,
                host_alias_value=alias,
                bind_address=None,
                remote_command=command,
                batch_mode=False,
            )
            assert "NumberOfPasswordPrompts=1" in argv
            assert "PasswordAuthentication=no" in argv
            assert "KbdInteractiveAuthentication=no" in argv
            ctx = ExecContext(
                backend.paths,
                backend.inventory,
                backend.jobs,
                cancel or threading.Event(),
                "job_" + "ef" * 16,
                passphrase=passphrase,
            )
            return _run_ssh(ctx, argv, encrypted=True, identity_file=identity, timeout=15)

        wrong = invoke("not-the-passphrase", "echo sshush-ok")
        assert wrong.returncode != 0
        assert wrong.stdout == b""
        assert b"sshush-ok" not in wrong.stdout
        good = invoke(secret, "echo sshush-ok")
        assert good.returncode == 0, good.stderr
        assert good.stdout == b"sshush-ok\n"
        cancel = threading.Event()
        cancel.set()
        stopped = invoke(secret, "sleep 30", cancel)
        assert stopped.cancelled
        assert secret.encode() not in backend.paths.jobs_db.read_bytes()
        assert secret.encode() not in backend.paths.inventory_db.read_bytes()
        assert secret.encode() not in config.read_bytes()
    finally:
        server.terminate()
        server.wait(timeout=5)
        log.close()
    leftovers = set(Path("/tmp").glob("sshush-ask-*")) - bridges_before
    assert leftovers == set()


def test_unencrypted_key_authenticates_to_ephemeral_sshd(tmp_path):
    sshd = _sshd_binary()
    if sshd is None:
        pytest.skip("sshd is not available; unencrypted SSH authentication was not executed")
    import getpass
    import socket
    import textwrap

    from sshush.executors import _run_ssh
    from sshush.ssh import build_ssh_argv, write_isolated_config

    backend = Backend(tmp_path / "state", demo=False)
    record = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    identity = Path(str(record["private_path"]))
    assert record["has_passphrase"] is False
    assert oct(identity.stat().st_mode & 0o777) == "0o600"
    host_priv = tmp_path / "hostkey"
    subprocess.check_call(["ssh-keygen", "-t", "ed25519", "-f", str(host_priv), "-N", "", "-q"])
    host_pub = Path(str(host_priv) + ".pub").read_text().split()
    ak = tmp_path / "authorized_keys"
    ak.write_text(record["public_text"] + "\n", encoding="utf-8")
    ak.chmod(0o600)
    host_priv.chmod(0o600)
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    user = getpass.getuser()
    cfg = tmp_path / "sshd_config"
    cfg.write_text(
        textwrap.dedent(
            f"""
            Port {port}
            ListenAddress 127.0.0.1
            HostKey {host_priv}
            PidFile {tmp_path / "sshd.pid"}
            AuthorizedKeysFile {ak}
            PasswordAuthentication no
            KbdInteractiveAuthentication no
            ChallengeResponseAuthentication no
            PubkeyAuthentication yes
            UsePAM no
            StrictModes no
            PrintMotd no
            X11Forwarding no
            AllowTcpForwarding no
            AllowUsers {user}
            """
        ),
        encoding="utf-8",
    )
    log = (tmp_path / "sshd.log").open("w", encoding="utf-8")
    server = subprocess.Popen([sshd, "-f", str(cfg), "-D", "-e"], stdout=log, stderr=subprocess.STDOUT)
    try:
        time.sleep(0.4)
        assert server.poll() is None, (tmp_path / "sshd.log").read_text(encoding="utf-8")
        alias = "sshush-dev_" + "ab" * 16
        known = backend.paths.known_hosts
        known.write_text(f"{alias} {host_pub[0]} {host_pub[1]}\n", encoding="utf-8")
        config = backend.paths.root / "client.conf"
        write_isolated_config(config, known_hosts=known, identity_file=identity, extra=[], batch_mode=True)
        argv = build_ssh_argv(
            address="127.0.0.1",
            port=port,
            user=user,
            config_path=config,
            host_alias_value=alias,
            bind_address=None,
            remote_command="echo sshush-ok",
            batch_mode=True,
        )
        assert "BatchMode=yes" in argv
        ctx = ExecContext(
            backend.paths,
            backend.inventory,
            backend.jobs,
            threading.Event(),
            "job_" + "ab" * 16,
            passphrase=None,
        )
        good = _run_ssh(ctx, argv, encrypted=False, identity_file=identity, timeout=15)
        assert good.returncode == 0, (good.stderr, (tmp_path / "sshd.log").read_text(encoding="utf-8"))
        assert good.stdout == b"sshush-ok\n"
        wrong_host = known.read_text(encoding="utf-8").replace(host_pub[1], "A" * 40)
        known.write_text(wrong_host, encoding="utf-8")
        refused = _run_ssh(ctx, argv, encrypted=False, identity_file=identity, timeout=15)
        assert refused.returncode != 0
        assert b"sshush-ok" not in refused.stdout
    finally:
        server.terminate()
        server.wait(timeout=5)
        log.close()


def test_remote_script_rejects_symlink_dir_and_preserves_newline(tmp_path):
    home = tmp_path / "remote-home"
    home.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (home / ".ssh").symlink_to(outside)
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
    key = _sample_key() + "\n"
    refused = subprocess.run(
        ["sh", "-c", REMOTE_AUTHORIZED_KEYS_SCRIPT],
        input=key,
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert refused.returncode == 3
    assert list(outside.iterdir()) == []
    (home / ".ssh").unlink()
    proc = subprocess.run(
        ["sh", "-c", REMOTE_AUTHORIZED_KEYS_SCRIPT],
        input=key,
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0
    ak = home / ".ssh" / "authorized_keys"
    ak.write_bytes(ak.read_bytes().rstrip(b"\n"))
    second = _sample_key(b"\x22" * 32) + "\n"
    again = subprocess.run(
        ["sh", "-c", REMOTE_AUTHORIZED_KEYS_SCRIPT],
        input=second,
        text=True,
        capture_output=True,
        env=env,
        check=False,
    )
    assert again.returncode == 0
    lines = [line for line in ak.read_text().splitlines() if line]
    assert len(lines) == 2
    assert lines[0].split()[1] != lines[1].split()[1]


def test_sqlite_symlink_is_refused(tmp_path):
    secret = tmp_path / "secret"
    secret.write_text("keep", encoding="utf-8")
    link = tmp_path / "linked.sqlite"
    link.symlink_to(secret)
    from sshush.fsutil import PrivateConnection

    with pytest.raises(SSHushError):
        PrivateConnection(link)
    assert secret.read_text() == "keep"


def test_stop_interrupts_live_ssh_and_second_start_does_not(tmp_path, monkeypatch):
    backend = Backend(tmp_path / "state", demo=False)
    address = enable_on_link(backend)
    device = backend.add_device(
        display="lab",
        origin_value="local",
        user="alice",
        endpoints=[{"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    host = _sample_key()
    fingerprint = parse_public_key(host).fingerprint
    preview = backend.preview_enroll(device["id"], device["endpoints"][0]["id"], fingerprint, host)
    approval = backend.approve(preview, fingerprint)
    from sshush.executors import execute
    from sshush.service import start_service, stop_service

    enroll = backend.jobs.create_job(
        action="ssh.enroll", status="running", payload=approval["payload"], approval_id=approval["id"]
    )
    assert (
        execute(
            ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), enroll["id"]),
            approval["payload"],
        )["status"]
        == "succeeded"
    )
    user = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    script = tmp_path / "sleep-ssh"
    script.write_text("#!/usr/bin/env python3\nimport time\ntime.sleep(30)\n", encoding="utf-8")
    script.chmod(0o755)
    monkeypatch.setenv("SSHUSH_SSH_BIN", str(script))
    start_service(backend.paths)
    running = backend.jobs.create_job(
        action="marker", status="running", payload={"action": "marker"}, approval_id=None
    )
    from sshush.service import service_env

    env = service_env(backend.paths)
    env["SSHUSH_SSH_BIN"] = str(script)
    second = subprocess.Popen(
        [sys.executable, "-m", "sshush", "service", "foreground", "--state", str(backend.paths.root)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    second.wait(timeout=5)
    assert second.returncode != 0
    assert backend.jobs.get(running["id"])["status"] == "running"
    connect = backend.preview_connect(device["id"], device["id"], device["endpoints"][0]["id"], user["id"])
    job = backend.submit(backend.approve(connect, connect.confirmation)["id"])
    deadline = time.time() + 8
    while time.time() < deadline and backend.jobs.get(job["id"])["status"] == "queued":
        time.sleep(0.05)
    stop_service(backend.paths)
    final = backend.jobs.get(job["id"])["status"]
    assert final in {"cancelled", "interrupted"}
    leftover = subprocess.run(["pgrep", "-f", str(script)], check=False, capture_output=True, text=True)
    assert leftover.stdout.strip() == ""


@pytest.mark.asyncio
async def test_tui_port_q_and_directed_check(tmp_path, monkeypatch):
    state = tmp_path / "state"
    backend = Backend(state, demo=False)
    address = enable_on_link(backend)
    device = backend.add_device(
        display="qa host",
        origin_value="local",
        user="alice",
        endpoints=[{"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    host = _sample_key(b"\x41" * 32)
    fingerprint = parse_public_key(host).fingerprint
    preview = backend.preview_enroll(device["id"], device["endpoints"][0]["id"], fingerprint, host)
    from sshush.executors import execute

    enroll = backend.jobs.create_job(
        action="ssh.enroll", status="running", payload=preview.payload, approval_id=None
    )
    # The preview is not yet an approval; execute the enroll payload directly in tests after approving.
    approved = backend.approve(preview, fingerprint)
    assert (
        execute(
            ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), enroll["id"]),
            approved["payload"],
        )["status"]
        == "succeeded"
    )
    user = backend.generate_key("mesh", "qa@lab", passphrase=None, confirm_empty=True)
    remote = backend.add_device(
        display="remote-only",
        origin_value="remote",
        user="alice",
        endpoints=[{"host": "192.0.2.10", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    script = tmp_path / "fake-ssh"
    script.write_text(
        "#!/usr/bin/env python3\nimport sys\nsys.stdout.buffer.write(b'sshush-ok\\n')\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("SSHUSH_SSH_BIN", str(script))
    from sshush.service import start_service, stop_service

    start_service(backend.paths)
    app = SSHushApp(state, demo=False)
    async with app.run_test(size=(120, 42)) as pilot:
        await pilot.pause()
        await pilot.press("n")
        await pilot.pause()
        pilot.app.screen.query_one("#dev-name").focus()
        await pilot.press("q", "a")
        await pilot.pause()
        assert pilot.app.screen.__class__.__name__ == "DeviceForm"
        assert "q" in pilot.app.screen.query_one("#dev-name").value
        pilot.app.screen.query_one("#dev-user").value = "alice"
        pilot.app.screen.query_one("#dev-endpoints").text = "192.0.2.10 abc ipv4 -"
        pilot.app.screen.query_one("#dev-save").press()
        await pilot.pause()
        assert "port" in str(pilot.app.screen.query_one("#dev-error").render())
        await pilot.press("escape")
        await pilot.pause()
        await pilot.press("2")
        await pilot.pause()
        source = pilot.app.query_one("#check-src")
        option_values = [item[1] for item in source._options]
        assert device["id"] in option_values
        assert remote["id"] not in option_values
        assert source.value != remote["id"]
        pilot.app.query_one("#check-src").value = device["id"]
        pilot.app.query_one("#check-dst").value = device["id"]
        await pilot.pause()
        pilot.app.query_one("#check-endpoint").value = device["endpoints"][0]["id"]
        pilot.app.query_one("#check-key").value = user["id"]
        pilot.app.query_one("#check-preview").press()
        await pilot.pause()
        body = str(pilot.app.query_one("#check-preview-body").render())
        assert "Directed" in body or "directed" in body
        confirm = pilot.app.pending_check.confirmation
        pilot.app.query_one("#check-confirm").value = confirm
        pilot.app.query_one("#check-run").press()
        await pilot.pause()
        deadline = time.time() + 8
        status = ""
        while time.time() < deadline:
            jobs = [item for item in pilot.app.backend.jobs.list_jobs() if item["action"] == "ssh.connect_check"]
            if jobs and jobs[-1]["status"] not in {"queued", "running"}:
                status = jobs[-1]["status"]
                break
            await pilot.pause(0.1)
        assert status == "succeeded"
        links = pilot.app.backend.inventory.list_links()
        assert links and links[0]["status"] == "verified"
    stop_service(backend.paths)


@pytest.mark.asyncio
async def test_cancel_uses_selected_row_and_no_color(tmp_path):
    from textual.color import Color
    from textual.filter import NoColor

    app = SSHushApp(tmp_path / "state", demo=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        first = pilot.app.backend.jobs.create_job(
            action="older", status="queued", payload={"action": "older"}, approval_id=None
        )
        second = pilot.app.backend.jobs.create_job(
            action="newer", status="queued", payload={"action": "newer"}, approval_id=None
        )
        await pilot.press("5")
        await pilot.pause()
        pilot.app.selected_job_id = first["id"]
        pilot.app._cancel_selected_job()
        assert pilot.app.backend.jobs.get(first["id"])["status"] == "cancelled"
        assert pilot.app.backend.jobs.get(second["id"])["status"] == "queued"
        pilot.app.backend.set_color_mode("none")
        pilot.app._apply_appearance()
        assert any(isinstance(item, NoColor) for item in pilot.app._filters)
        filtered = next(item for item in pilot.app._filters if isinstance(item, NoColor))
        segments = filtered.apply([Segment("UNTESTED", Style(color="red"))], Color(0, 0, 0))
        assert "red" not in str(segments[0].style)
        assert "UNTESTED" in segments[0].text


def test_darwin_previews_resolve_then_route(tmp_path, monkeypatch):
    import ipaddress

    seen: list[list[str]] = []

    def fake_routes(addresses: list[str]):
        seen.append(list(addresses))
        assert "machine.local" not in addresses
        assert "evil.local" not in addresses
        return [MainRoute("en0", ipaddress.ip_network("192.168.1.0/24"), False, on_link=True)]

    monkeypatch.setattr("sshush.policy.platform_routes", fake_routes)
    monkeypatch.setattr("sys.platform", "darwin")
    discovery = discover_linux(
        ifconfig_text=(Path(__file__).parent / "fixtures" / "macos-ifconfig.txt").read_text(encoding="utf-8")
    )
    backend = Backend(tmp_path / "state", demo=False)
    index = next(i for i, item in enumerate(discovery.prefixes) if item.cidr == "192.168.1.0/24")
    backend.enable_discovered(index, "APPROVE en0 192.168.1.0/24", discovery=discovery)

    def resolver(host: str, port: int) -> list[str]:
        if host == "machine.local":
            return ["192.168.1.50"]
        if host == "evil.local":
            return ["192.168.1.50", "8.8.8.8"]
        raise AssertionError(host)

    local = backend.add_device(
        display="this-mac",
        origin_value="local",
        user="alice",
        endpoints=[{"host": "192.168.1.20", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    remote = backend.add_device(
        display="other-mac",
        origin_value="remote",
        user="alice",
        endpoints=[{"host": "machine.local", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    public = backend.add_device(
        display="public",
        origin_value="remote",
        user="alice",
        endpoints=[{"host": "8.8.8.8", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    mixed = backend.add_device(
        display="mixed",
        origin_value="remote",
        user="alice",
        endpoints=[{"host": "evil.local", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    key = _sample_key(b"\x61" * 32)
    fingerprint = parse_public_key(key).fingerprint
    good = backend.preview_enroll(
        remote["id"], remote["endpoints"][0]["id"], fingerprint, key, discovery=discovery, routes=None, resolver=resolver
    )
    assert good.executable, good.text
    assert any("192.168.1.50" in call for call in seen)
    denied_public = backend.preview_enroll(
        public["id"], public["endpoints"][0]["id"], fingerprint, key, discovery=discovery, routes=None, resolver=resolver
    )
    assert not denied_public.executable
    denied_mixed = backend.preview_dns(
        mixed["id"], mixed["endpoints"][0]["id"], discovery=discovery, routes=None, resolver=resolver
    )
    assert not denied_mixed.executable
    pin = backend.preview_dns(
        local["id"], local["endpoints"][0]["id"], discovery=discovery, routes=None, resolver=resolver
    )
    assert pin.executable
    from sshush.executors import execute

    approved = backend.approve(good, fingerprint)
    job = backend.jobs.create_job(
        action="ssh.enroll", status="running", payload=approved["payload"], approval_id=approved["id"]
    )
    assert (
        execute(
            ExecContext(
                backend.paths,
                backend.inventory,
                backend.jobs,
                threading.Event(),
                job["id"],
                discovery=discovery,
                routes=None,
                resolver=resolver,
            ),
            approved["payload"],
        )["status"]
        == "succeeded"
    )
    user = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    connect = backend.preview_connect(
        local["id"],
        remote["id"],
        remote["endpoints"][0]["id"],
        user["id"],
        discovery=discovery,
        routes=None,
        resolver=resolver,
    )
    assert connect.executable
    assert connect.payload["checks"][0]["src_device_id"] == local["id"]
    with pytest.raises(ValidationError):
        backend.preview_connect(
            remote["id"],
            local["id"],
            local["endpoints"][0]["id"],
            user["id"],
            discovery=discovery,
            routes=None,
            resolver=resolver,
        )
    called = {"n": 0}

    def runner(*args, **kwargs):
        called["n"] += 1
        raise AssertionError("ssh ran")

    forged = dict(connect.payload)
    forged["checks"] = [dict(forged["checks"][0], src_device_id=remote["id"])]
    result = execute(
        ExecContext(
            backend.paths,
            backend.inventory,
            backend.jobs,
            threading.Event(),
            job["id"],
            discovery=discovery,
            routes=None,
            resolver=resolver,
            runner=runner,
        ),
        forged,
    )
    assert result["status"] == "failed"
    assert result["error_code"] == "not_local_origin"
    assert called["n"] == 0
