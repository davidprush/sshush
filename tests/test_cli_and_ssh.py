from __future__ import annotations

import os
import subprocess
from pathlib import Path

from sshush.cli import main
from sshush.function_map import FUNCTION_MAP
from sshush.keys import parse_public_key
from sshush.ssh import build_ssh_argv, clean_ssh_env, write_isolated_config
from sshush.themes import NAMES


def test_function_map_covers_the_original_script():
    names = [item["original"] for item in FUNCTION_MAP]
    assert names == [
        "print_rich_or_plain",
        "print_topology_chart",
        "setup_logging",
        "parse_arguments",
        "interactive_collect_details",
        "confirm_action",
        "handle_error",
        "run_ssh_command",
        "check_ssh_copy_id",
        "generate_local_key",
        "install_local_key_to_remote",
        "retrieve_remote_public_key",
        "add_public_key_to_file",
        "distribute_all_public_keys",
        "setup_ssh_config_on_local",
        "test_mesh_connections",
        "main",
    ]
    assert {item["status"] for item in FUNCTION_MAP} <= {"implemented", "deferred"}
    deferred = {item["original"] for item in FUNCTION_MAP if item["status"] == "deferred"}
    assert deferred == {"check_ssh_copy_id", "install_local_key_to_remote", "retrieve_remote_public_key"}


def test_cli_dry_run_and_themes(tmp_path, monkeypatch):
    state = tmp_path / "state"
    monkeypatch.setenv("SSHUSH_STATE_DIR", str(state))
    assert (
        main(
            [
                "--state",
                str(state),
                "--plain",
                "devices",
                "add",
                "--name",
                "lab",
                "--user",
                "alice",
                "--endpoint",
                "192.0.2.10:22",
                "--dry-run",
            ]
        )
        == 0
    )
    assert main(["--state", str(state), "--plain", "devices", "list"]) == 0
    # Dry-run must not persist the device.
    code = main(["--state", str(state), "--plain", "devices", "list"])
    assert code == 0
    from sshush.backend import Backend

    assert Backend(state, demo=False).inventory.list_devices() == []
    assert (
        main(
            [
                "--state",
                str(state),
                "--plain",
                "devices",
                "add",
                "--name",
                "lab",
                "--user",
                "alice",
                "--endpoint",
                "192.0.2.10:22",
            ]
        )
        == 0
    )
    assert len(Backend(state).inventory.list_devices()) == 1
    assert main(["--state", str(state), "--plain", "themes", "set", "nord"]) == 0
    assert main(["--state", str(state), "--plain", "themes", "list"]) == 0
    assert Backend(state).theme_id() == "nord"
    assert main(["--state", str(state), "--plain", "themes", "set", "not-a-theme"]) == 1
    assert set(NAMES) >= {"powerlevel10k", "nord", "kanagawa"}
    # No logfile appears in the working directory just because the CLI ran.
    assert list(Path.cwd().glob("ssh_mesh_setup_*.log")) == []


def test_isolated_ssh_config_overrides_user_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv("ALL_PROXY", "http://proxy.example:9")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/agent.sock")
    home = Path(os.environ["HOME"])
    ssh_dir = home / ".ssh"
    ssh_dir.mkdir()
    (ssh_dir / "config").write_text(
        "Host *\n  StrictHostKeyChecking no\n  ProxyCommand echo pwned\n  ForwardAgent yes\n",
        encoding="utf-8",
    )
    known = tmp_path / "known_hosts"
    known.write_text("# empty\n", encoding="utf-8")
    config = tmp_path / "client.conf"
    write_isolated_config(config, known_hosts=known, identity_file=None, extra=[])
    argv = build_ssh_argv(
        address="127.0.0.1",
        port=22,
        user="alice",
        config_path=config,
        host_alias_value="sshush-dev_" + "ab" * 16,
        bind_address=None,
        remote_command="echo sshush-ok",
    )
    assert "StrictHostKeyChecking=no" not in argv
    assert "StrictHostKeyChecking=yes" in argv
    assert "ProxyJump=none" in argv
    assert "ProxyCommand=none" in argv
    assert "ForwardAgent=no" in argv
    env = clean_ssh_env(tmp_path)
    assert "ALL_PROXY" not in env
    assert "SSH_AUTH_SOCK" not in env
    assert env["HOME"] == str(tmp_path)
    # Point HOME at the directory that holds the hostile user config. -F must still win.
    env["HOME"] = str(home)
    ssh = os.environ.get("SSHUSH_SSH_BIN", "ssh")
    probe = subprocess.run(
        [ssh, "-F", str(config), "-G", "127.0.0.1"],
        check=False,
        capture_output=True,
        text=True,
        env=env,
        timeout=5,
    )
    assert probe.returncode == 0, probe.stderr
    settings = {}
    for line in probe.stdout.splitlines():
        if " " not in line:
            continue
        key, value = line.split(" ", 1)
        settings[key] = value
    assert settings["stricthostkeychecking"] in {"yes", "true"}
    assert settings.get("proxycommand", "none") in {"none", ""}
    assert "proxycommand echo" not in probe.stdout.lower()
    assert settings.get("proxyjump", "none") in {"none", ""}
    assert settings["forwardagent"] == "no"
    assert settings["identityfile"] == "none"
    assert "pwned" not in probe.stdout
    assert not (ssh_dir / "known_hosts").exists()


def test_correction_drops_old_endpoint_pin(tmp_path):
    import base64
    import struct
    import threading

    from sshush.backend import Backend
    from sshush.discover import discover_host
    from sshush.executors import ExecContext, execute
    from tests.netutil import host_routes

    backend = Backend(tmp_path / "state", demo=False)
    from tests.netutil import enable_on_link

    address = enable_on_link(backend)
    found = discover_host()
    device = backend.add_device(
        display="loop",
        origin_value="remote",
        user="alice",
        endpoints=[{"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    blob = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + (b"\x55" * 32)
    key = f"ssh-ed25519 {base64.b64encode(blob).decode()} host"
    fingerprint = parse_public_key(key).fingerprint
    preview = backend.preview_enroll(device["id"], device["endpoints"][0]["id"], fingerprint, key)
    approval = backend.approve(preview, fingerprint)
    job = backend.jobs.create_job(
        action="ssh.enroll", status="running", payload=approval["payload"], approval_id=approval["id"]
    )
    result = execute(
        ExecContext(
            paths=backend.paths,
            inventory=backend.inventory,
            jobs=backend.jobs,
            cancel=threading.Event(),
            job_id=job["id"],
            discovery=found,
            routes=host_routes(),
        ),
        approval["payload"],
    )
    assert result["status"] == "succeeded"
    updated = backend.edit_device(
        device["id"],
        display="loop",
        user="alice",
        endpoints=[
            {"host": address, "port": 2222, "family_preference": "ipv4", "interface_preference": ""}
        ],
        notes="",
    )
    assert updated["endpoints"][0]["port"] == 2222
    assert updated["endpoints"][0]["hostkey_status"] == "untrusted"
    assert updated["identity"] is None
    # The old pin is not left behind as a trusted address.
    assert updated["identity_addresses"] == []
    assert device["id"] not in backend.paths.known_hosts.read_text()


def test_changed_host_key_is_rejected(tmp_path):
    import base64
    import struct

    from sshush.backend import Backend
    from sshush.discover import discover_host

    backend = Backend(tmp_path / "state", demo=False)
    from tests.netutil import enable_on_link

    address = enable_on_link(backend)
    found = discover_host()
    device = backend.add_device(
        display="loop",
        origin_value="remote",
        user="alice",
        endpoints=[{"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )

    def key_for(raw: bytes) -> str:
        blob = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + raw
        return f"ssh-ed25519 {base64.b64encode(blob).decode()} host"

    first = key_for(b"\x10" * 32)
    second = key_for(b"\x11" * 32)
    preview = backend.preview_enroll(
        device["id"], device["endpoints"][0]["id"], parse_public_key(first).fingerprint, first
    )
    import threading

    from sshush.executors import ExecContext, execute
    from tests.netutil import host_routes

    approval = backend.approve(preview, preview.confirmation)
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
                found,
                host_routes(),
            ),
            approval["payload"],
        )["status"]
        == "succeeded"
    )
    before = backend.paths.known_hosts.read_text()
    changed = backend.preview_enroll(
        device["id"], device["endpoints"][0]["id"], parse_public_key(second).fingerprint, second
    )
    assert changed.executable is False
    assert changed.block_reason == "host_key_changed"
    assert backend.paths.known_hosts.read_text() == before


def test_fragment_does_not_touch_user_ssh_config(tmp_path):
    from sshush.backend import Backend

    backend = Backend(tmp_path / "state", demo=False)
    device = backend.add_device(
        display="lab",
        origin_value="remote",
        user="alice",
        endpoints=[
            {"host": "192.0.2.10", "port": 22, "family_preference": "ipv4", "interface_preference": ""}
        ],
    )
    # Pin an address without claiming the network allowed a real connection.
    backend.inventory.set_address_pin(device["endpoints"][0]["id"], "192.0.2.10", "address_pinned")
    record = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    text = backend.fragment(device["id"], device["endpoints"][0]["id"], record["id"])
    assert "StrictHostKeyChecking yes" in text
    assert "ProxyJump none" in text
    home_config = Path(os.environ["HOME"]) / ".ssh" / "config"
    assert not home_config.exists()
    written = (backend.paths.ssh_config_dir / f"{device['id']}.conf").read_text()
    assert "192.0.2.10" in written
