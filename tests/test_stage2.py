"""Stage 2 contracts, topology geometry, dialogs, and menus."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import threading
from pathlib import Path

import pytest

from sshush.backend import Backend
from sshush.errors import SSHushError, ValidationError
from sshush.executors import ExecContext, execute
from sshush.meshgraph import Camera2D, Camera3D, build_mesh, cycle_ids, pick, render_2d, render_3d
from sshush.ops import brew as brewop
from sshush.ops import hostcfg
from sshush.ops import metrics as metricsop
from sshush.ops import sync as syncop
from sshush.ssh import Completed
from sshush.storage import SCHEMA_VERSION, Inventory
from sshush.themes import PALETTES
from sshush.ui.app import SSHushApp
from tests.test_regressions import _sample_key


def _mesh():
    devices = [
        {
            "id": "dev_" + "aa" * 16,
            "display_name": "here",
            "origin": "local",
            "ssh_username": "me",
            "endpoints": [{"host": "192.168.1.20", "port": 22}],
        },
        {
            "id": "dev_" + "bb" * 16,
            "display_name": "there",
            "origin": "remote",
            "ssh_username": "you",
            "endpoints": [{"host": "192.168.1.50", "port": 22}],
        },
    ]
    links = [
        {
            "src_device_id": devices[0]["id"],
            "dst_device_id": devices[1]["id"],
            "status": "verified",
            "detail": "measured",
        }
    ]
    return devices, links


def test_2d_and_3d_are_different_and_bounded():
    devices, links = _mesh()
    mesh = build_mesh(devices, links, demo=False)
    for cols, rows in ((80, 24), (20, 6), (100, 30)):
        flat = render_2d(mesh, Camera2D(), cols, rows)
        solid = render_3d(mesh, Camera3D(), cols, rows)
        assert flat.plain != solid.plain
        assert flat.plain.startswith("2D")
        assert solid.plain.startswith("3D")
        assert "[" in flat.plain
        assert "here" in flat.plain
        lines = flat.plain.splitlines()
        assert len(lines) == rows
        assert all(len(line) <= cols for line in lines)
        picture = solid.plain.splitlines()
        assert len(picture) == rows
        assert any(ord(ch) >= 0x2800 for ch in solid.plain)
    ascii_3d = render_3d(mesh, Camera3D(), 80, 24, ascii_mode=True)
    assert "3D ascii" in ascii_3d.plain
    assert "[" not in ascii_3d.plain.splitlines()[2]
    selected = cycle_ids(mesh, None, 1)
    assert selected == devices[0]["id"]
    nxt = cycle_ids(mesh, selected, 1)
    assert nxt == devices[1]["id"]
    marked = render_2d(mesh, Camera2D(), 80, 24, selected=selected)
    assert "<here>" in marked.plain or "<" in marked.plain


def test_only_verified_is_a_solid_spoke_and_demo_is_labeled():
    devices, links = _mesh()
    measured = build_mesh(devices, links, demo=False)
    drawn = render_2d(measured, Camera2D(), 80, 24).plain
    assert "#" in drawn or "+" in drawn
    untested = build_mesh(devices, [{**links[0], "status": "untested"}], demo=False)
    dotted = render_2d(untested, Camera2D(), 80, 24).plain
    assert "verified 0" in dotted
    demo = build_mesh(devices, [], demo=True)
    assert any(edge.status == "illustrative" and not edge.measured for edge in demo.edges)
    illustrative = render_2d(demo, Camera2D(), 80, 24).plain
    assert "ILLUSTRATIVE" in illustrative
    real_empty = build_mesh(devices, [], demo=False)
    assert real_empty.edges == ()
    assert "No measured link" in render_2d(real_empty, Camera2D(), 60, 12).plain


def test_pick_hits_a_projected_node_and_themes_render():
    devices, links = _mesh()
    mesh = build_mesh(devices, links, demo=False)
    cam = Camera2D()
    found = None
    for y in range(24):
        for x in range(80):
            hit = pick(mesh, "2d", cam, 80, 24, x, y)
            if hit:
                found = hit
                break
        if found:
            break
    assert found in {devices[0]["id"], devices[1]["id"]}
    for palette in PALETTES:
        text = render_3d(mesh, Camera3D(), 40, 10, palette=palette)
        assert text.plain.startswith("3D")


def test_sync_argv_refuses_traversal_secrets_and_old_rsync(tmp_path):
    assert syncop.parse_rsync_version("rsync version 3.2.7 protocol version 31") == (3, 2, 7)
    old = syncop.rsync_capability("rsync version 2.6.9 protocol version 29")
    assert old["supported"] is False
    mid = syncop.rsync_capability("rsync version 3.1.3 protocol version 31")
    assert mid["supported"] is False
    assert "cannot protect" in str(mid["reason"])
    spec = syncop.remote_spec("alice", "2001:db8::1", "/tmp/box")
    assert spec == "alice@[2001:db8::1]:/tmp/box"
    wrapper_dir = tmp_path / "wrap"
    wrapper_dir.mkdir()
    script = syncop.write_ssh_wrapper(
        wrapper_dir, "/usr/bin/ssh", tmp_path / "c", batch_mode=True,
        host_alias="sshush-dev_" + "ab" * 16, port=2222, bind_address="192.0.2.10",
    )
    text = script.read_text()
    assert "HostKeyAlias=sshush-dev_" in text
    assert "Port=2222" in text
    assert "BindAddress=192.0.2.10" in text
    with pytest.raises(ValidationError):
        syncop.validate_path("/tmp/../etc/passwd")
    with pytest.raises(ValidationError):
        syncop.validate_path("/home/me/.ssh/config")
    argv = syncop.build_rsync_argv(
        binary="/usr/bin/rsync",
        dry_run=True,
        delete=False,
        includes=[],
        excludes=["*.tmp"],
        source="/tmp/src",
        destination="alice@192.0.2.10:/tmp/dst",
        rsh="/tmp/sshush-rsh-test/rsh",
        protect_args=True,
        allow_secrets=False,
    )
    assert "--delete" not in argv
    assert "--dry-run" in argv
    assert argv[-2:] == ["/tmp/sshush-rsh-test/rsh"] or argv[-1] == "/tmp/sshush-rsh-test/rsh"
    assert ".ssh/" in argv
    assert "\n".join(argv).count("alice@192.0.2.10:/tmp/dst") == 1
    nasty = syncop.build_rsync_argv(
        binary="/usr/bin/rsync",
        dry_run=True,
        delete=False,
        includes=[],
        excludes=[],
        source="/tmp/src",
        destination="alice@192.0.2.10:/tmp/a;rm -rf",
        rsh="/tmp/sshush-rsh-test/rsh",
        protect_args=True,
        allow_secrets=False,
    )
    assert any(item == "alice@192.0.2.10:/tmp/a;rm -rf" for item in nasty)
    assert not any(item == "rm" for item in nasty)
    with pytest.raises(SSHushError):
        syncop.build_rsync_argv(
            binary="rsync",
            dry_run=True,
            delete=True,
            includes=[],
            excludes=[],
            source="/tmp/my files",
            destination="a@h:/tmp/x",
            rsh="/tmp/rsh",
            protect_args=False,
            allow_secrets=False,
        )


def test_brew_diff_and_install_stay_disabled(tmp_path):
    listed = brewop.parse_list("wget 1.21\nripgrep 14.1\n")
    other = brewop.parse_list("wget 1.21\nfd 9.0\n")
    diff = brewop.diff_inventory(listed, other)
    assert diff["only_reference"] == ["ripgrep"]
    assert diff["only_other"] == ["fd"]
    backend = Backend(tmp_path / "state", demo=False)
    preview = backend.preview_brew_install("dev_" + "ab" * 16, "wget")
    assert preview.executable is False
    assert preview.block_reason == "brew_network_unscoped"
    ctx = ExecContext(
        backend.paths,
        backend.inventory,
        backend.jobs,
        threading.Event(),
        "job_" + "ab" * 16,
        runner=lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("brew ran")),
    )
    result = execute(ctx, {"action": "brew.install", "dry_run": False, "device_id": "x", "package": "wget"})
    assert result["status"] == "blocked"
    assert result["error_code"] == "brew_network_unscoped"


def test_host_report_and_editorconfig_whitelist():
    linux = hostcfg.parse_identity("Linux 6.8.0 x86_64\n", "", "box")
    assert linux["sw_vers"] == "not_darwin"
    assert linux["platform_state"] == "linux"
    darwin = hostcfg.parse_identity("Darwin 24.0.0 arm64", "ProductName: macOS\nProductVersion: 15.0\n", "mac")
    assert darwin["platform_state"] == "darwin"
    assert darwin["product_version"] == "15.0"
    assert hostcfg.category_policy("host.timezone")["transfer"] is False
    assert hostcfg.editorconfig_path("/work/proj") == "/work/proj/.editorconfig"
    with pytest.raises(ValidationError):
        hostcfg.editorconfig_path("/home/me/.ssh")
    sample = metricsop.parse_linux(
        "0.40 0.20 0.10 1/100 10",
        "MemTotal: 2048 kB\nMemAvailable: 1024 kB\n",
        "Filesystem 1024-blocks Used Available Capacity\n/dev/root 1000 250 750 25% /\n",
        "  lo: 1 0 0 0 0 0 0 0 1 0 0 0 0 0 0 0\n  eth0: 100 0 0 0 0 0 0 0 50 0 0 0 0 0 0 0\n",
    )
    assert sample["cpu_load_1m"] == 0.4
    assert sample["mem_total_mib"] == 2.0
    assert sample["disk_used_pct"] == 25
    assert sample["net_rx_bytes"] == 100
    assert sample["source"] == "measured"
    blank = metricsop.parse_linux("", "", "", "")
    assert blank["freshness"] == "unknown"
    assert all(blank[key] is None for key in metricsop.FIELDS)


def test_legacy_inventory_is_backed_up_and_kept(tmp_path):
    path = tmp_path / "inventory.sqlite"
    conn = sqlite3.connect(path)
    conn.execute(
        """CREATE TABLE devices (
            id TEXT PRIMARY KEY, display_name TEXT, origin TEXT, ssh_username TEXT,
            notes TEXT, created_at TEXT, updated_at TEXT)"""
    )
    conn.execute(
        "INSERT INTO devices VALUES ('dev_" + "cd" * 16 + "', 'kept', 'remote', 'alice', '', 't', 't')"
    )
    conn.commit()
    conn.close()
    inventory = Inventory(path)
    assert any(item["display_name"] == "kept" for item in inventory.list_devices())
    backups = list(tmp_path.glob("inventory.sqlite.bak-0.1.2-*"))
    assert backups
    with sqlite3.connect(path) as again:
        version = again.execute("SELECT value FROM schema_meta WHERE key='version'").fetchone()[0]
    assert version == SCHEMA_VERSION


def test_remote_source_does_not_run_ssh(tmp_path, monkeypatch):
    script = tmp_path / "rsync"
    script.write_text(
        "#!/usr/bin/env python3\nimport sys\n"
        "print('rsync version 3.2.7 protocol version 31')\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("SSHUSH_RSYNC", str(script))
    (tmp_path / "box").mkdir()
    backend = Backend(tmp_path / "state", demo=False)
    remote = backend.add_device(
        display="remote",
        origin_value="remote",
        user="alice",
        endpoints=[{"host": "192.0.2.10", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    other = backend.add_device(
        display="other",
        origin_value="remote",
        user="bob",
        endpoints=[{"host": "192.0.2.11", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    called = {"n": 0}

    def runner(*args, **kwargs):
        called["n"] += 1
        return Completed(0, b"", b"", False, False)

    payload = {
        "action": "sync.apply",
        "dry_run": False,
        "policy_hash": backend.policy().fingerprint(),
        "src_device_id": remote["id"],
        "device_id": other["id"],
        "endpoint_id": other["endpoints"][0]["id"],
        "address": "192.0.2.11",
        "port": 22,
        "username": "bob",
        "identity_key_id": "key_" + "ab" * 16,
        "host_alias": "sshush-" + other["id"],
        "resolved_addresses": ["192.0.2.11"],
        "local_path": str(tmp_path / "box"),
        "remote_path": "/tmp/box",
        "direction": "push",
        "includes": [],
        "excludes": [],
        "delete": False,
        "conflict": "update",
        "allow_secrets": False,
        "itemize_sha256": "0" * 64,
        "content_sha256": "0" * 64,
    }
    result = execute(
        ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), "job_" + "ef" * 16, runner=runner),
        payload,
    )
    assert result["status"] == "failed"
    assert result["error_code"] == "not_local_origin"
    assert called["n"] == 0


def test_real_rsync_dry_run_does_not_copy(tmp_path, monkeypatch):
    monkeypatch.delenv("SSHUSH_RSYNC", raising=False)
    binary = __import__("shutil").which("rsync")
    if not binary:
        pytest.skip("rsync is not installed")
    # macOS ships openrsync, which rejects --protect-args. Sync is deferred in
    # 0.5.0, so this test skips there instead of widening sync support.
    probe = __import__("subprocess").run(
        [binary, "--protect-args", "--version"], capture_output=True, text=True, check=False
    )
    if probe.returncode != 0:
        pytest.skip("this rsync does not support --protect-args (e.g. macOS openrsync); sync is deferred")
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    src.mkdir()
    dst.mkdir()
    (src / "note.txt").write_text("hello", encoding="utf-8")
    argv = syncop.build_rsync_argv(
        binary=binary,
        dry_run=True,
        delete=False,
        includes=[],
        excludes=["*.log"],
        source=str(src) + "/",
        destination=str(dst) + "/",
        rsh="/bin/true",
        protect_args=True,
        allow_secrets=False,
    )
    proc = __import__("subprocess").run(argv, check=False, capture_output=True, text=True, timeout=15)
    assert proc.returncode == 0, proc.stderr
    assert "note.txt" in proc.stdout
    assert "--delete" not in argv
    assert list(dst.iterdir()) == []


def test_fake_rsync_preview_and_drift(tmp_path, monkeypatch):
    log = tmp_path / "argv.log"
    phase = tmp_path / "phase"
    phase.write_text("one", encoding="utf-8")
    script = tmp_path / "rsync"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import pathlib, sys\n"
        f"log = pathlib.Path({str(log)!r})\n"
        f"phase = pathlib.Path({str(phase)!r}).read_text().strip()\n"
        "log.write_text(log.read_text() + ('\\n'.join(sys.argv)) + '\\n---\\n' if log.exists() else ('\\n'.join(sys.argv)) + '\\n---\\n')\n"
        "if '--version' in sys.argv:\n"
        "    print('rsync version 3.2.7 protocol version 31')\n"
        "elif '--dry-run' in sys.argv:\n"
        "    print('>f+++++++++ ' + phase)\n"
        "else:\n"
        "    print('copied')\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("SSHUSH_RSYNC", str(script))
    monkeypatch.setattr("sshush.stage2exec._require_remote_rsync", lambda ctx, payload: None)
    from sshush.keys import parse_public_key
    from tests.netutil import enable_on_link

    backend = Backend(tmp_path / "state", demo=False)
    address = enable_on_link(backend)
    local = backend.add_device(
        display="this",
        origin_value="local",
        user="alice",
        endpoints=[{"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    remote = backend.add_device(
        display="lab",
        origin_value="remote",
        user="alice",
        endpoints=[{"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    key = _sample_key()
    fingerprint = parse_public_key(key).fingerprint
    preview = backend.preview_enroll(remote["id"], remote["endpoints"][0]["id"], fingerprint, key)
    from sshush.executors import execute as run_execute

    job = backend.jobs.create_job(action="ssh.enroll", status="running", payload=preview.payload, approval_id=None)
    approved = backend.approve(preview, fingerprint)
    assert (
        run_execute(
            ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), job["id"]),
            approved["payload"],
        )["status"]
        == "succeeded"
    )
    user = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    src = tmp_path / "src"
    src.mkdir()
    sync_preview = backend.preview_sync(
        src_device_id=local["id"],
        device_id=remote["id"],
        endpoint_id=remote["endpoints"][0]["id"],
        identity_key_id=user["id"],
        local_path=str(src),
        remote_path="/tmp/dest",
        direction="push",
    )
    assert sync_preview.executable, sync_preview.text
    assert "--dry-run" in log.read_text()
    assert "--delete" not in log.read_text()
    assert ".ssh/" in log.read_text()
    phase.write_text("two", encoding="utf-8")
    result = backend.run_foreground(sync_preview, sync_preview.confirmation, None, threading.Event())
    assert result["error_code"] == "plan_drift"
    assert "copied" not in log.read_text()


@pytest.mark.asyncio
async def test_menu_and_dialog_match_dirlume_shell(tmp_path):
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(100, 32)) as pilot:
        await pilot.pause()
        from textual.widgets import Footer

        assert list(pilot.app.query(Footer)) == []
        await pilot.press("f10")
        await pilot.pause()
        assert pilot.app.screen.__class__.__name__ == "MenuScreen"
        menu = str(pilot.app.screen.query_one("#menu-list").render())
        assert "File" not in menu or "Refresh" in menu or "Quit" in menu
        await pilot.press("escape")
        await pilot.pause()
        assert pilot.app.screen.__class__.__name__ != "MenuScreen"
        await pilot.press("n")
        await pilot.pause()
        form = pilot.app.screen
        assert form.__class__.__name__ == "DeviceForm"
        panel = form.query_one(".dialog")
        assert "tall" in panel.classes
        assert "dlg-title" in form.query_one("#dev-title").classes
        assert form.query_one("#dev-save").variant == "primary"
        assert form.query_one("#dev-cancel").variant == "default"
        form.query_one("#dev-name").focus()
        await pilot.press("q")
        await pilot.pause()
        assert form.query_one("#dev-name").value == "q"
        assert pilot.app.screen.__class__.__name__ == "DeviceForm"
        await pilot.press("escape")
        await pilot.pause()
    narrow = SSHushApp(tmp_path / "state2", demo=True)
    async with narrow.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        await pilot.press("n")
        await pilot.pause()
        assert pilot.app.screen.query_one(".dialog")
        await pilot.press("escape")
        await pilot.pause()
        pilot.app.action_topo_mode("3d")
        await pilot.pause()
        assert pilot.app.query_one("#mesh-view").mode == "2d"
        pilot.app.action_topo_mode("2d")
        await pilot.pause()
        assert str(pilot.app.query_one("#mesh-canvas").render()).startswith("2D")
        pilot.app.action_topo_mode("text")
        await pilot.pause()
        await pilot.click("#mesh-canvas")
        await pilot.pause()
        assert pilot.app.query_one("#mesh-view").mode == "text"


def test_failed_dry_run_does_not_apply(tmp_path, monkeypatch):
    script = tmp_path / "rsync"
    script.write_text(
        "#!/usr/bin/env python3\nimport sys\n"
        "print('rsync version 3.2.7 protocol version 31')\n"
        "if '--version' not in sys.argv:\n"
        "    sys.exit(1)\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("SSHUSH_RSYNC", str(script))
    from sshush.keys import parse_public_key
    from tests.netutil import enable_on_link

    backend = Backend(tmp_path / "state", demo=False)
    address = enable_on_link(backend)
    local = backend.add_device(
        display="this", origin_value="local", user="alice",
        endpoints=[{"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    remote = backend.add_device(
        display="lab", origin_value="remote", user="alice",
        endpoints=[{"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    key = _sample_key()
    fingerprint = parse_public_key(key).fingerprint
    preview = backend.preview_enroll(remote["id"], remote["endpoints"][0]["id"], fingerprint, key)
    job = backend.jobs.create_job(action="ssh.enroll", status="running", payload=preview.payload, approval_id=None)
    approved = backend.approve(preview, fingerprint)
    assert execute(ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), job["id"]), approved["payload"])["status"] == "succeeded"
    user = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    src = tmp_path / "src"
    src.mkdir()
    (src / "note.txt").write_text("same-size", encoding="utf-8")
    calls = {"live": 0}

    def runner(argv, **kwargs):
        if argv[-1:] == ["rsync --version"]:
            return Completed(0, b"rsync version 3.2.7 protocol version 31\n", b"", False, False)
        if "--dry-run" not in argv and "--version" not in argv:
            calls["live"] += 1
        return Completed(1, b"", b"failed", False, False)

    payload = {
        "action": "sync.apply",
        "dry_run": False,
        "policy_hash": backend.policy().fingerprint(),
        "src_device_id": local["id"],
        "device_id": remote["id"],
        "endpoint_id": remote["endpoints"][0]["id"],
        "address": address,
        "port": 22,
        "username": "alice",
        "identity_key_id": user["id"],
        "host_alias": "sshush-" + remote["id"],
        "resolved_addresses": [address],
        "local_path": str(src),
        "remote_path": "/tmp/dest",
        "direction": "push",
        "includes": [],
        "excludes": [],
        "delete": False,
        "conflict": "update",
        "allow_secrets": False,
        "itemize_sha256": syncop.itemize_digest(""),
        "content_sha256": syncop.content_checksum(src),
    }
    # The enrolled pin may not be `address` if policy pinned a different answer. Read it.
    pinned = backend.inventory.get_device(remote["id"])["identity_addresses"][0]
    payload["address"] = pinned["address"]
    payload["resolved_addresses"] = [pinned["address"]]
    result = execute(
        ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), "job_" + "ab" * 16, runner=runner),
        payload,
    )
    assert result["error_code"] == "sync_preview_failed"
    assert calls["live"] == 0


def test_backup_refuses_symlink_and_clobber(tmp_path):
    source = tmp_path / ".editorconfig"
    source.write_text("root = true\n", encoding="utf-8")
    backup = tmp_path / "bak" / ".editorconfig"
    hostcfg.backup_regular_file(source, backup)
    assert backup.read_text() == "root = true\n"
    with pytest.raises(SSHushError):
        hostcfg.backup_regular_file(source, backup)
    link = tmp_path / "link"
    link.symlink_to(source)
    with pytest.raises(SSHushError):
        hostcfg.backup_regular_file(link, tmp_path / "other" / ".editorconfig")


def test_content_checksum_sees_same_size_edit(tmp_path):
    folder = tmp_path / "tree"
    folder.mkdir()
    target = folder / "note.txt"
    target.write_text("aaaa", encoding="utf-8")
    first = syncop.content_checksum(folder)
    target.write_text("bbbb", encoding="utf-8")
    assert syncop.content_checksum(folder) != first


def test_demo_mesh_has_five_labeled_machines(tmp_path):
    backend = Backend(tmp_path / "demo", demo=True)
    mesh = backend.mesh()
    assert len(mesh.nodes) >= 6
    assert all(not edge.measured for edge in mesh.edges)
    picture = render_3d(mesh, Camera3D(), 80, 20)
    assert "demo-studio" in picture.plain or "demo-this" in picture.plain
    assert "dashed=illustrative" in picture.plain
    solid = build_mesh(
        [{"id": "dev_" + "aa" * 16, "display_name": "a", "origin": "local", "ssh_username": "u", "endpoints": []},
         {"id": "dev_" + "bb" * 16, "display_name": "b", "origin": "remote", "ssh_username": "u", "endpoints": []}],
        [{"src_device_id": "dev_" + "aa" * 16, "dst_device_id": "dev_" + "bb" * 16, "status": "verified", "detail": ""}],
        demo=False,
    )
    failed = build_mesh(
        [{"id": "dev_" + "aa" * 16, "display_name": "a", "origin": "local", "ssh_username": "u", "endpoints": []},
         {"id": "dev_" + "bb" * 16, "display_name": "b", "origin": "remote", "ssh_username": "u", "endpoints": []}],
        [{"src_device_id": "dev_" + "aa" * 16, "dst_device_id": "dev_" + "bb" * 16, "status": "failed", "detail": ""}],
        demo=False,
    )
    assert render_3d(solid, Camera3D(), 60, 16).plain != render_3d(failed, Camera3D(), 60, 16).plain


def test_darwin_netstat_uses_headers():
    text = "Name Ipkts Ierrs Ibytes Opkts Oerrs Obytes Coll\nlo0 1 0 9 1 0 9 0\nen0 2 0 40 3 0 70 0\n"
    sample = metricsop.parse_darwin("2 { 0.5 0.2 0.1 } 17179869184", "Filesystem 1024-blocks Used Avail Capacity\n/ 100 10 90 10% /\n", text)
    assert sample["net_rx_bytes"] == 40
    assert sample["net_tx_bytes"] == 70
    used, total = metricsop.parse_vm_stat("Mach Virtual Memory Statistics:\nPages free: 10.\nPages active: 20.\nPages inactive: 5.\nPages wired down: 5.\nPages speculative: 0.\n")
    assert used == round(25 * 16384 / (1024 * 1024), 1)
    assert total is not None


@pytest.mark.asyncio
async def test_batch_two_clients_and_a_failed_one_is_not_all_green(tmp_path, monkeypatch):
    log = tmp_path / "argv.log"
    script = tmp_path / "rsync"
    script.write_text(
        "#!/usr/bin/env python3\nimport pathlib, sys\n"
        f"path = pathlib.Path({str(log)!r})\n"
        "text = '\\n'.join(sys.argv) + '\\n---\\n'\n"
        "path.write_text((path.read_text() if path.exists() else '') + text)\n"
        "if '--version' in sys.argv:\n"
        "    print('rsync version 3.2.7 protocol version 31')\n"
        "elif '--dry-run' in sys.argv:\n"
        "    print('>f+++++++++ ' + sys.argv[-2])\n"
        "elif any('fail-dest' in item for item in sys.argv):\n"
        "    sys.exit(1)\n"
        "else:\n"
        "    print('copied')\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("SSHUSH_RSYNC", str(script))
    monkeypatch.setattr("sshush.stage2exec._require_remote_rsync", lambda ctx, payload: None)
    from sshush.keys import parse_public_key
    from tests.netutil import enable_on_link

    backend = Backend(tmp_path / "state", demo=False)
    address = enable_on_link(backend)
    local = backend.add_device(
        display="this", origin_value="local", user="alice",
        endpoints=[{"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    remotes = []
    for name in ("one", "two"):
        remotes.append(backend.add_device(
            display=name, origin_value="remote", user="alice",
            endpoints=[{"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        ))
    key = _sample_key()
    fingerprint = parse_public_key(key).fingerprint
    for remote in remotes:
        preview = backend.preview_enroll(remote["id"], remote["endpoints"][0]["id"], fingerprint, key)
        job = backend.jobs.create_job(action="ssh.enroll", status="running", payload=preview.payload, approval_id=None)
        approved = backend.approve(preview, fingerprint)
        assert execute(
            ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), job["id"]),
            approved["payload"],
        )["status"] == "succeeded"
    user = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    src = tmp_path / "src"
    src.mkdir()
    (src / "note.txt").write_text("aaaa", encoding="utf-8")
    clients = []
    for remote, dest, excludes in (
        (remotes[0], "/tmp/keep", ["*.log"]),
        (remotes[1], "/tmp/fail-dest", ["*.tmp"]),
    ):
        clients.append({
            "device_id": remote["id"],
            "endpoint_id": remote["endpoints"][0]["id"],
            "identity_key_id": user["id"],
            "remote_path": dest,
            "includes": [],
            "excludes": excludes,
            "delete": False,
            "conflict": "skip" if excludes == ["*.log"] else "update",
        })
    preview = backend.preview_sync_batch(src_device_id=local["id"], local_path=str(src), clients=clients)
    assert preview.executable, preview.text
    assert "*.log" in preview.text and "*.tmp" in preview.text
    assert "--ignore-existing" in log.read_text()
    (src / "note.txt").write_text("bbbb", encoding="utf-8")
    stale = execute(
        ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), "job_" + "cd" * 16),
        preview.payload,
    )
    assert "plan_drift" in (stale["error_message"] or "")
    (src / "note.txt").write_text("aaaa", encoding="utf-8")
    result = backend.run_foreground(preview, preview.confirmation, None, threading.Event())
    assert result["status"] == "partial"
    assert "succeeded" in (result["error_message"] or "")
    assert "sync_failed" in (result["error_message"] or "")


def test_fleet_snapshot_keeps_a_failed_machine_visible(tmp_path, monkeypatch):
    backend = Backend(tmp_path / "state", demo=False)
    local = backend.add_device(
        display="here", origin_value="local", user="alice",
        endpoints=[{"host": "192.0.2.10", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    other = backend.add_device(
        display="there", origin_value="remote", user="alice",
        endpoints=[{"host": "192.0.2.11", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )

    def body(ctx, payload):
        if payload["device_id"] == other["id"]:
            raise SSHushError("remote_read_failed", "down")
        sample = metricsop.empty_sample("measured", "fresh")
        sample["cpu_load_1m"] = 0.4
        ctx.inventory.add_metric(payload["device_id"], "measured", "fresh", sample)
        return {"status": "succeeded", "error_code": None, "error_message": "ok"}

    monkeypatch.setattr("sshush.stage2exec._metrics_body", body)
    payload = {
        "action": "metrics.fleet",
        "dry_run": False,
        "policy_hash": backend.policy().fingerprint(),
        "src_device_id": local["id"],
        "identity_key_id": "",
        "fields": ["cpu_load_1m", "disk_used_pct"],
        "fleet_sha256": "ab" * 32,
        "targets": [
            {
                "device_id": local["id"], "endpoint_id": local["endpoints"][0]["id"],
                "address": "192.0.2.10", "port": 22, "username": "alice",
                "host_alias": "sshush-" + local["id"], "resolved_addresses": ["192.0.2.10"],
            },
            {
                "device_id": other["id"], "endpoint_id": other["endpoints"][0]["id"],
                "address": "192.0.2.11", "port": 22, "username": "alice",
                "host_alias": "sshush-" + other["id"], "resolved_addresses": ["192.0.2.11"],
            },
        ],
    }
    result = execute(
        ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), "job_" + "ab" * 16),
        payload,
    )
    assert result["status"] == "partial"
    assert "here" in result["error_message"] and "there" in result["error_message"]
    assert "disk_used_pct=unknown" in result["error_message"]
    assert "0" not in result["error_message"].split("disk_used_pct=")[1].split()[0]
    failed = backend.inventory.latest_metric(other["id"])
    assert failed is not None
    assert failed["freshness"] == "offline"
    fresh = backend.inventory.latest_metric(local["id"])
    assert fresh is not None and fresh["freshness"] == "fresh"


def test_nodes_fit_the_viewport_until_the_user_pans():
    backend_devices = []
    names = ["hub", "dock", "loft", "cabin", "pier", "studio"]
    for index, name in enumerate(names):
        backend_devices.append({
            "id": "dev_" + f"{index:02x}" * 16,
            "display_name": name,
            "origin": "local" if index == 0 else "remote",
            "ssh_username": "demo",
            "endpoints": [{"host": f"198.51.100.{index}", "port": 22}],
        })
    mesh = build_mesh(backend_devices, [], demo=True)
    for cols, rows in ((80, 24), (20, 8)):
        points = __import__("sshush.meshgraph", fromlist=["layout_points"]).layout_points(
            mesh, "3d", Camera3D(), cols, rows
        )
        assert all(point is not None for point in points.values())
        for point in points.values():
            assert point is not None
            assert 0 <= point[0] <= cols - 1
            assert 1 <= point[1] <= rows - 2
        picture = render_3d(mesh, Camera3D(), cols, rows)
        assert len(picture.plain.splitlines()) == rows
    camera = Camera3D()
    camera.pan(30, 30)
    render_3d(mesh, camera, 80, 24)
    darwin = metricsop.assemble_local(
        "Darwin",
        "4 { 1.5 1.0 0.5 } 8589934592",
        "",
        "Filesystem 1024-blocks Used Avail Capacity\n/ 100 40 60 40% /\n",
        "Name Ipkts Ierrs Ibytes Opkts Oerrs Obytes Coll\nen0 1 0 10 1 0 20 0\n",
        "Pages free: 10.\nPages active: 30.\nPages inactive: 0.\nPages wired down: 10.\nPages speculative: 0.\n",
    )
    assert darwin["mem_used_mib"] is not None
    assert darwin["net_rx_bytes"] == 10
    assert metricsop.assemble_local("FreeBSD", "", "", "", "")["cpu_load_1m"] is None


def test_rsync_over_ephemeral_sshd_uses_alias_and_port(tmp_path, monkeypatch):
    """Fixture route observation only. Production loopback stays non-exempt."""
    import shutil
    import sys

    from tests.sshd_fixture import sshd_binary

    # This deferred-sync fixture injects a Linux loopback route ("lo") and a
    # loopback-bound sshd; it does not apply to macOS (lo0, openrsync).
    if not sys.platform.startswith("linux"):
        pytest.skip(f"Linux-only fixture (injects Linux 'lo' route; sync is deferred); platform is {sys.platform}")
    sshd = sshd_binary()
    if not sshd:
        pytest.skip("no sshd binary found (SSHUSH_TEST_SSHD, /usr/sbin/sshd, PATH)")
    rsync = shutil.which("rsync")
    if not rsync or subprocess.run([rsync, "--protect-args", "--version"], capture_output=True).returncode:
        pytest.skip("rsync with --protect-args is not available; sync is deferred")
    monkeypatch.delenv("SSHUSH_RSYNC", raising=False)
    import getpass
    import ipaddress
    import textwrap
    import time

    from sshush.discover import MainRoute, discover_host
    from sshush.keys import parse_public_key

    monkeypatch.setattr(
        "sshush.policy.current_linux_routes",
        lambda: [MainRoute("lo", ipaddress.ip_network("127.0.0.0/8"), False, on_link=True)],
    )
    backend = Backend(tmp_path / "state", demo=False)
    found = discover_host()
    index = next(i for i, item in enumerate(found.prefixes) if item.cidr == "127.0.0.0/8")
    backend.enable_discovered(index, "APPROVE lo 127.0.0.0/8", discovery=found)
    host_priv = tmp_path / "hostkey"
    subprocess.check_call(["ssh-keygen", "-t", "ed25519", "-f", str(host_priv), "-N", "", "-q"])
    host_pub = Path(str(host_priv) + ".pub").read_text().split()
    user = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    ak = tmp_path / "authorized_keys"
    ak.write_text(user["public_text"] + "\n", encoding="utf-8")
    ak.chmod(0o600)
    host_priv.chmod(0o600)
    import socket

    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    account = getpass.getuser()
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
            UsePAM no
            StrictModes no
            AllowUsers {account}
            """
        ),
        encoding="utf-8",
    )
    log = (tmp_path / "sshd.log").open("w", encoding="utf-8")
    server = subprocess.Popen([sshd, "-f", str(cfg), "-D", "-e"], stdout=log, stderr=subprocess.STDOUT)
    try:
        time.sleep(0.3)
        assert server.poll() is None, (tmp_path / "sshd.log").read_text(encoding="utf-8")
        local = backend.add_device(
            display="here", origin_value="local", user=account,
            endpoints=[{"host": "127.0.0.1", "port": port, "family_preference": "ipv4", "interface_preference": ""}],
        )
        remote = backend.add_device(
            display="sshd", origin_value="remote", user=account,
            endpoints=[{"host": "127.0.0.1", "port": port, "family_preference": "ipv4", "interface_preference": ""}],
        )
        pasted = f"{host_pub[0]} {host_pub[1]}"
        fingerprint = parse_public_key(pasted).fingerprint
        preview = backend.preview_enroll(remote["id"], remote["endpoints"][0]["id"], fingerprint, pasted)
        assert preview.executable, preview.text
        job = backend.jobs.create_job(action="ssh.enroll", status="running", payload=preview.payload, approval_id=None)
        approved = backend.approve(preview, fingerprint)
        assert execute(ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), job["id"]), approved["payload"])["status"] == "succeeded"
        src = tmp_path / "src"
        src.mkdir()
        (src / "note.txt").write_text("hello", encoding="utf-8")
        dest = tmp_path / "dest"
        dest.mkdir()
        sync_preview = backend.preview_sync(
            src_device_id=local["id"], device_id=remote["id"], endpoint_id=remote["endpoints"][0]["id"],
            identity_key_id=user["id"], local_path=str(src), remote_path=str(dest), direction="push",
        )
        assert sync_preview.executable, sync_preview.text
        assert "note.txt" in sync_preview.text
        assert "HostKeyAlias" not in sync_preview.text
        copied = backend.run_foreground(sync_preview, sync_preview.confirmation, None, threading.Event())
        assert copied["status"] == "succeeded", copied
        assert (dest / "src" / "note.txt").read_text(encoding="utf-8") == "hello"
        local_cfg = tmp_path / "localcfg"
        local_cfg.mkdir()
        (local_cfg / ".editorconfig").write_text("NEW-CONTENT\n", encoding="utf-8")
        remote_cfg = tmp_path / "remotecfg"
        remote_cfg.mkdir()
        (remote_cfg / ".editorconfig").write_text("OLD\n", encoding="utf-8")
        os.utime(remote_cfg / ".editorconfig", (1, 1))
        cfg_preview = backend.preview_editorconfig(
            local["id"], remote["id"], remote["endpoints"][0]["id"], user["id"],
            str(local_cfg / ".editorconfig"), str(remote_cfg), "push",
        )
        assert cfg_preview.executable, cfg_preview.text
        assert cfg_preview.payload["backup_path"] in cfg_preview.text
        assert "config-backups" in cfg_preview.text
        assert "source file" not in cfg_preview.text.lower() or "does not recover" in cfg_preview.text
        transferred = backend.run_foreground(cfg_preview, cfg_preview.confirmation, None, threading.Event())
        assert transferred["status"] == "succeeded", transferred
        assert (remote_cfg / ".editorconfig").read_text(encoding="utf-8") == "NEW-CONTENT\n"
        backup_path = Path(cfg_preview.payload["backup_path"])
        assert backup_path.read_text(encoding="utf-8") == "OLD\n"
        keep = tmp_path / "keep.txt"
        keep.write_text("KEEP\n", encoding="utf-8")
        (remote_cfg / ".editorconfig").unlink()
        (remote_cfg / ".editorconfig").symlink_to(keep)
        (local_cfg / ".editorconfig").write_text("NEWER\n", encoding="utf-8")
        link_preview = backend.preview_editorconfig(
            local["id"], remote["id"], remote["endpoints"][0]["id"], user["id"],
            str(local_cfg / ".editorconfig"), str(remote_cfg), "push",
        )
        if link_preview.executable:
            refused = backend.run_foreground(link_preview, link_preview.confirmation, None, threading.Event())
            assert refused["status"] != "succeeded"
        assert keep.read_text(encoding="utf-8") == "KEEP\n"
        assert (remote_cfg / ".editorconfig").is_symlink()
        (remote_cfg / ".editorconfig").unlink()
        (remote_cfg / ".editorconfig").write_text("OLD\n", encoding="utf-8")
        os.utime(remote_cfg / ".editorconfig", (1, 1))
        (local_cfg / ".editorconfig").write_text("NEW-CONTENT\n", encoding="utf-8")
        again = backend.preview_editorconfig(
            local["id"], remote["id"], remote["endpoints"][0]["id"], user["id"],
            str(local_cfg / ".editorconfig"), str(remote_cfg), "push",
        )
        assert again.executable, again.text

        def boom(ctx, payload, local_file, remote_file):
            Path(remote_file).write_text("BROKEN\n", encoding="utf-8")
            return {"status": "failed", "error_code": "sync_failed", "error_message": "injected replace failure"}

        monkeypatch.setattr("sshush.stage2exec._sync_files", boom)
        failed = backend.run_foreground(again, again.confirmation, None, threading.Event())
        assert failed["status"] == "failed", failed
        assert (remote_cfg / ".editorconfig").read_text(encoding="utf-8") == "OLD\n"
        assert Path(again.payload["backup_path"]).read_text(encoding="utf-8") == "OLD\n"
        assert str(again.payload["backup_path"]) in (failed["error_message"] or "")
    finally:
        server.terminate()
        server.wait(timeout=5)
        log.close()


@pytest.mark.asyncio
async def test_cancel_during_sync_preview_stays_responsive(tmp_path, monkeypatch):
    def slow(self, **kwargs):
        cancel = kwargs.get("cancel")
        for _ in range(40):
            if cancel is not None and cancel.is_set():
                from sshush.backend import Preview

                return Preview({}, "cancelled", False, "cancelled")
            __import__("time").sleep(0.05)
        from sshush.backend import Preview

        return Preview({}, "too slow", False, "slow")

    monkeypatch.setattr(Backend, "preview_sync", slow)
    app = SSHushApp(tmp_path / "state", demo=False)
    async with app.run_test(size=(100, 32)) as pilot:
        await pilot.pause()
        local = app.backend.add_device(
            display="here", origin_value="local", user="alice",
            endpoints=[{"host": "192.0.2.20", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        )
        remote = app.backend.add_device(
            display="there", origin_value="remote", user="alice",
            endpoints=[{"host": "192.0.2.21", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        )
        key = app.backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
        app.push_screen(__import__("sshush.ui.dialogs", fromlist=["SyncDialog"]).SyncDialog())  # deferred: preserved source, no release entry point
        await pilot.pause()
        dialog = pilot.app.screen
        dialog.query_one("#sync-src").value = local["id"]
        dialog.query_one("#sync-dst").value = remote["id"]
        dialog.query_one("#sync-key").value = key["id"]
        dialog.query_one("#sync-local").value = str(tmp_path)
        dialog.query_one("#sync-remote").value = "/tmp/box"
        dialog.query_one("#sync-preview-btn").press()
        await pilot.pause()
        dialog.query_one("#sync-cancel").press()
        await pilot.pause()
        assert pilot.app.screen.__class__.__name__ != "SyncDialog"


def test_content_checksum_refuses_tree_over_2000_files(tmp_path):
    root = tmp_path / "tree"
    root.mkdir()
    for index in range(2001):
        (root / f"f{index:04d}.txt").write_text("same", encoding="utf-8")
    with pytest.raises(ValidationError, match="2000"):
        syncop.content_checksum(root)
    (root / "f2000.txt").write_text("changed-file-2001", encoding="utf-8")
    with pytest.raises(ValidationError, match="2000"):
        syncop.content_checksum(root)


def test_single_sync_skip_reaches_preview_and_apply(tmp_path, monkeypatch):
    log = tmp_path / "argv.log"
    script = tmp_path / "rsync"
    script.write_text(
        "#!/usr/bin/env python3\nimport pathlib, sys\n"
        f"path = pathlib.Path({str(log)!r})\n"
        "path.write_text((path.read_text() if path.exists() else '') + '\\n'.join(sys.argv) + '\\n---\\n')\n"
        "if '--version' in sys.argv:\n"
        "    print('rsync version 3.2.7 protocol version 31')\n"
        "elif '--dry-run' in sys.argv:\n"
        "    print('>f+++++++++ note.txt')\n"
        "else:\n"
        "    print('copied')\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("SSHUSH_RSYNC", str(script))
    monkeypatch.setattr("sshush.stage2exec._require_remote_rsync", lambda ctx, payload: None)
    from sshush.keys import parse_public_key
    from tests.netutil import enable_on_link

    backend = Backend(tmp_path / "state", demo=False)
    address = enable_on_link(backend)
    local = backend.add_device(
        display="this", origin_value="local", user="alice",
        endpoints=[{"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    remote = backend.add_device(
        display="lab", origin_value="remote", user="alice",
        endpoints=[{"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    fingerprint = parse_public_key(_sample_key()).fingerprint
    preview = backend.preview_enroll(remote["id"], remote["endpoints"][0]["id"], fingerprint, _sample_key())
    job = backend.jobs.create_job(action="ssh.enroll", status="running", payload=preview.payload, approval_id=None)
    approved = backend.approve(preview, fingerprint)
    assert execute(ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), job["id"]), approved["payload"])["status"] == "succeeded"
    user = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    src = tmp_path / "src"
    src.mkdir()
    (src / "note.txt").write_text("aaaa", encoding="utf-8")
    sync_preview = backend.preview_sync(
        src_device_id=local["id"], device_id=remote["id"], endpoint_id=remote["endpoints"][0]["id"],
        identity_key_id=user["id"], local_path=str(src), remote_path="/tmp/dest", direction="push",
        conflict="skip",
    )
    assert sync_preview.executable, sync_preview.text
    assert sync_preview.payload["conflict"] == "skip"
    assert "--ignore-existing" in log.read_text(encoding="utf-8")
    result = backend.run_foreground(sync_preview, sync_preview.confirmation, None, threading.Event())
    assert result["status"] == "succeeded", result
    apply_log = log.read_text(encoding="utf-8")
    assert apply_log.count("--ignore-existing") >= 2


def test_remote_rsync_older_than_3_2_blocks_before_dry_run(tmp_path, monkeypatch):
    log = tmp_path / "argv.log"
    script = tmp_path / "rsync"
    script.write_text(
        "#!/usr/bin/env python3\nimport pathlib, sys\n"
        f"path = pathlib.Path({str(log)!r})\n"
        "path.write_text((path.read_text() if path.exists() else '') + '\\n'.join(sys.argv) + '\\n---\\n')\n"
        "print('rsync version 3.2.7 protocol version 31')\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("SSHUSH_RSYNC", str(script))

    def old_remote(ctx, payload, command, stdin=None):
        assert command == "rsync --version"
        return "rsync version 2.6.9 protocol version 29\n"

    monkeypatch.setattr("sshush.stage2exec._ssh_stdout", old_remote)
    from sshush.stage2exec import _require_remote_rsync, itemize_sync

    with pytest.raises(SSHushError) as blocked:
        _require_remote_rsync(None, {})  # type: ignore[arg-type]
    assert blocked.value.code == "rsync_unsupported"
    assert "remote rsync" in blocked.value.message
    src = tmp_path / "src"
    src.mkdir()
    payload = {
        "local_path": str(src),
        "remote_path": "/tmp/dest",
        "direction": "push",
        "includes": [],
        "excludes": [],
        "delete": False,
        "allow_secrets": False,
        "conflict": "update",
    }
    with pytest.raises(SSHushError) as dry:
        itemize_sync(None, payload)  # type: ignore[arg-type]
    assert dry.value.code == "rsync_unsupported"
    assert "--dry-run" not in log.read_text(encoding="utf-8")


def test_cancelled_metric_is_not_stored_as_offline(tmp_path, monkeypatch):
    backend = Backend(tmp_path / "state", demo=False)
    local = backend.add_device(
        display="here", origin_value="local", user="alice",
        endpoints=[{"host": "192.0.2.10", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    payload = {
        "action": "metrics.collect",
        "dry_run": False,
        "policy_hash": backend.policy().fingerprint(),
        "src_device_id": local["id"],
        "device_id": local["id"],
        "endpoint_id": local["endpoints"][0]["id"],
        "address": "192.0.2.10",
        "port": 22,
        "username": "alice",
        "identity_key_id": "",
        "host_alias": "sshush-" + local["id"],
        "resolved_addresses": ["192.0.2.10"],
    }
    cancel = threading.Event()
    cancel.set()
    early = execute(ExecContext(backend.paths, backend.inventory, backend.jobs, cancel, "job_" + "11" * 16), payload)
    assert early["status"] == "cancelled"
    stored = backend.inventory.latest_metric(local["id"])
    assert stored is not None and stored["freshness"] == "cancelled"
    assert stored["freshness"] != "offline"

    def finished():
        later_cancel.set()
        return metricsop.empty_sample("measured", "fresh", "numbers that must be discarded")

    later_cancel = threading.Event()
    monkeypatch.setattr("sshush.stage2exec._local_metrics", finished)
    later = execute(
        ExecContext(backend.paths, backend.inventory, backend.jobs, later_cancel, "job_" + "22" * 16),
        payload,
    )
    assert later["status"] == "cancelled"
    assert "not killed" in (later["error_message"] or "")
    again = backend.inventory.latest_metric(local["id"])
    assert again is not None and again["freshness"] == "cancelled"
    assert again["payload"]["cpu_load_1m"] is None


def test_concurrent_ssh_configs_keep_identity_and_cleanup(tmp_path, monkeypatch):
    import time
    from types import SimpleNamespace

    from sshush.stage2exec import _ssh_stdout

    identities = []
    for index in range(4):
        path = tmp_path / f"id-{index}"
        path.write_text(f"key-{index}\n", encoding="utf-8")
        path.chmod(0o600)
        identities.append(path)
    aliases = ["sshush-dev_" + f"{index:02x}" * 16 for index in range(4)]
    plan = dict(zip(aliases, identities, strict=True))
    seen: list[dict[str, str]] = []
    lock = threading.Lock()

    def remote(ctx, payload):
        return (
            {},
            {},
            SimpleNamespace(pinned="192.0.2.10"),
            SimpleNamespace(interface=""),
            SimpleNamespace(prefixes=[]),
            Path(payload["identity_file"]),
            bool(payload["encrypted"]),
        )

    def runner(argv, env=None, timeout=None, stdin=None, cancel_event=None):
        config = Path(argv[argv.index("-F") + 1])
        before = config.read_text(encoding="utf-8")
        alias = next(item.split("=", 1)[1] for item in argv if item.startswith("HostKeyAlias="))
        identity_line = next(line.strip() for line in before.splitlines() if line.strip().startswith("IdentityFile"))
        pointed = identity_line.split("IdentityFile", 1)[1].strip().strip('"')
        resolved = os.path.realpath(pointed)
        time.sleep(0.25)
        after = config.read_text(encoding="utf-8")
        with lock:
            seen.append(
                {
                    "alias": alias,
                    "before": before,
                    "after": after,
                    "config": str(config),
                    "pointed": pointed,
                    "resolved": resolved,
                }
            )
        return Completed(0, b"Linux\n", b"", False, False)

    monkeypatch.setattr("sshush.stage2exec._remote", remote)
    backend = Backend(tmp_path / "state", demo=False)
    ctx = ExecContext(
        backend.paths, backend.inventory, backend.jobs, threading.Event(), "job_" + "33" * 16,
        runner=runner, passphrase="shared-foreground-secret",
    )
    errors: list[BaseException] = []

    def work(index: int) -> None:
        payload = {
            "port": 22,
            "username": "alice",
            "host_alias": aliases[index],
            "identity_file": str(identities[index]),
            "encrypted": index >= 2,
        }
        try:
            assert _ssh_stdout(ctx, payload, "uname -s") == "Linux\n"
        except BaseException as exc:  # noqa: BLE001 - gathered for the assertion below
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(index,)) for index in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert errors == []
    assert {item["alias"] for item in seen} == set(aliases)
    configs = [item["config"] for item in seen]
    assert len(set(configs)) == 4
    for item in seen:
        assert item["before"] == item["after"]
        assert item["resolved"] == str(plan[item["alias"]])
        assert not Path(item["config"]).exists()
        assert not Path(item["config"]).parent.exists()
    encrypted = [item for item in seen if aliases.index(item["alias"]) >= 2]
    assert len({item["pointed"] for item in encrypted}) == 2
    assert all(not Path(item["pointed"]).exists() for item in encrypted)

    cancelled_configs: list[Path] = []

    def cancel_runner(argv, env=None, timeout=None, stdin=None, cancel_event=None):
        config = Path(argv[argv.index("-F") + 1])
        cancelled_configs.append(config)
        assert cancel_event is not None
        cancel_event.wait(2)
        return Completed(0, b"", b"", False, True)

    ctx.runner = cancel_runner
    ctx.cancel.clear()
    holder: list[BaseException] = []

    def cancelled_work() -> None:
        payload = {
            "port": 22,
            "username": "alice",
            "host_alias": aliases[0],
            "identity_file": str(identities[0]),
            "encrypted": True,
        }
        try:
            _ssh_stdout(ctx, payload, "uname -s")
        except SSHushError as exc:
            holder.append(exc)

    worker = threading.Thread(target=cancelled_work)
    worker.start()
    for _ in range(40):
        if cancelled_configs:
            break
        time.sleep(0.05)
    ctx.cancel.set()
    worker.join(timeout=5)
    assert holder and holder[0].code == "cancelled"
    assert cancelled_configs and not cancelled_configs[0].exists()
    assert not cancelled_configs[0].parent.exists()


async def _type_into(pilot, widget_id: str, text: str) -> None:
    pilot.app.screen.query_one(widget_id).focus()
    await pilot.pause()
    for char in text:
        await pilot.press("space" if char == " " else char)
        await pilot.pause()


@pytest.mark.asyncio
async def test_typed_confirmation_keeps_single_and_batch_preview_until_plan_edit(tmp_path, monkeypatch):
    from sshush.approvals import assert_confirmation
    from sshush.backend import Preview

    started: list[str] = []

    def preview_sync(self, **kwargs):
        assert kwargs["conflict"] == "skip"
        assert "sekret" not in str(kwargs.get("passphrase") or "")
        payload = {"action": "sync.apply", "dry_run": False, "itemize_sha256": "ab" * 32}
        return Preview(payload, "single dry run\n", True)

    def preview_batch(self, **kwargs):
        assert len(kwargs["clients"]) == 2
        assert {item["conflict"] for item in kwargs["clients"]} == {"skip", "update"}
        payload = {"action": "sync.batch", "dry_run": False, "batch_sha256": "cd" * 32}
        return Preview(payload, "batch dry run\n", True)

    def fast_apply(self, preview, typed, passphrase=None, cancel=None, clock=None):
        assert_confirmation(preview.payload, typed)
        assert "sekret" not in str(preview.payload)
        started.append(str(preview.payload["action"]))
        return {"status": "cancelled", "error_code": "cancelled", "error_message": "apply started"}

    monkeypatch.setattr(Backend, "preview_sync", preview_sync)
    monkeypatch.setattr(Backend, "preview_sync_batch", preview_batch)
    monkeypatch.setattr(Backend, "run_foreground", fast_apply)
    app = SSHushApp(tmp_path / "state", demo=False)
    async with app.run_test(size=(110, 36)) as pilot:
        await pilot.pause()
        local = app.backend.add_device(
            display="here", origin_value="local", user="alice",
            endpoints=[{"host": "192.0.2.20", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        )
        first = app.backend.add_device(
            display="one", origin_value="remote", user="alice",
            endpoints=[{"host": "192.0.2.21", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        )
        second = app.backend.add_device(
            display="two", origin_value="remote", user="alice",
            endpoints=[{"host": "192.0.2.22", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        )
        key = app.backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
        app.push_screen(__import__("sshush.ui.dialogs", fromlist=["SyncDialog"]).SyncDialog())  # deferred: preserved source, no release entry point
        await pilot.pause()
        dialog = pilot.app.screen
        dialog.query_one("#sync-src").value = local["id"]
        dialog.query_one("#sync-dst").value = first["id"]
        dialog.query_one("#sync-key").value = key["id"]
        dialog.query_one("#sync-local").value = str(tmp_path)
        dialog.query_one("#sync-remote").value = "/tmp/box"
        dialog.query_one("#sync-conflict").value = "skip"
        dialog.query_one("#sync-preview-btn").press()
        for _ in range(20):
            await pilot.pause()
            if not dialog.query_one("#sync-apply").disabled:
                break
        assert dialog._preview is not None and dialog._preview.executable
        confirmation = dialog._preview.confirmation
        await _type_into(pilot, "#sync-confirm", confirmation)
        assert dialog._preview is not None
        assert not dialog.query_one("#sync-apply").disabled
        await _type_into(pilot, "#sync-pass", "sekret")
        assert dialog._preview is not None
        assert "sekret" not in str(dialog._preview.payload)
        dialog.query_one("#sync-remote").focus()
        await pilot.press("x")
        await pilot.pause()
        assert dialog._preview is None
        assert dialog.query_one("#sync-apply").disabled
        dialog.query_one("#sync-dst").value = first["id"]
        dialog.query_one("#sync-add").press()
        await pilot.pause()
        dialog.query_one("#sync-dst").value = second["id"]
        dialog.query_one("#sync-conflict").value = "update"
        dialog.query_one("#sync-remote").value = "/tmp/other"
        dialog.query_one("#sync-add").press()
        await pilot.pause()
        dialog.query_one("#sync-confirm").value = ""
        dialog.query_one("#sync-preview-btn").press()
        for _ in range(20):
            await pilot.pause()
            if dialog._preview is not None and dialog._preview.executable:
                break
        assert dialog._preview.payload["action"] == "sync.batch"
        await _type_into(pilot, "#sync-confirm", dialog._preview.confirmation)
        assert not dialog.query_one("#sync-apply").disabled
        dialog.query_one("#sync-local").focus()
        await pilot.press("z")
        await pilot.pause()
        assert dialog._preview is None
        assert dialog.query_one("#sync-apply").disabled
        dialog.query_one("#sync-preview-btn").press()
        for _ in range(20):
            await pilot.pause()
            if dialog._preview is not None and not dialog.query_one("#sync-apply").disabled:
                break
        await _type_into(pilot, "#sync-confirm", dialog._preview.confirmation)
        dialog.query_one("#sync-apply").press()
        for _ in range(20):
            await pilot.pause()
            if "apply started" in str(dialog.query_one("#sync-error").render()):
                break
        assert started == ["sync.batch"]
        assert "SUCCEEDED" not in str(dialog.query_one("#sync-error").render())


@pytest.mark.asyncio
async def test_apply_cancel_while_running_reports_cancelled(tmp_path, monkeypatch):
    import time

    from sshush.approvals import assert_confirmation
    from sshush.backend import Preview

    def preview_sync(self, **kwargs):
        payload = {"action": "sync.apply", "dry_run": False, "itemize_sha256": "ef" * 32}
        return Preview(payload, "single dry run\n", True)

    def slow_apply(self, preview, typed, passphrase=None, cancel=None, clock=None):
        assert_confirmation(preview.payload, typed)
        for _ in range(40):
            if cancel is not None and cancel.is_set():
                return {
                    "status": "cancelled",
                    "error_code": "cancelled",
                    "error_message": "stopped while the copy was running",
                }
            time.sleep(0.05)
        return {"status": "succeeded", "error_code": None, "error_message": "finished without a cancel"}

    monkeypatch.setattr(Backend, "preview_sync", preview_sync)
    monkeypatch.setattr(Backend, "run_foreground", slow_apply)
    app = SSHushApp(tmp_path / "state", demo=False)
    async with app.run_test(size=(110, 36)) as pilot:
        await pilot.pause()
        local = app.backend.add_device(
            display="here", origin_value="local", user="alice",
            endpoints=[{"host": "192.0.2.20", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        )
        remote = app.backend.add_device(
            display="there", origin_value="remote", user="alice",
            endpoints=[{"host": "192.0.2.21", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        )
        key = app.backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
        app.push_screen(__import__("sshush.ui.dialogs", fromlist=["SyncDialog"]).SyncDialog())  # deferred: preserved source, no release entry point
        await pilot.pause()
        dialog = pilot.app.screen
        dialog.query_one("#sync-src").value = local["id"]
        dialog.query_one("#sync-dst").value = remote["id"]
        dialog.query_one("#sync-key").value = key["id"]
        dialog.query_one("#sync-local").value = str(tmp_path)
        dialog.query_one("#sync-remote").value = "/tmp/box"
        dialog.query_one("#sync-preview-btn").press()
        for _ in range(20):
            await pilot.pause()
            if not dialog.query_one("#sync-apply").disabled:
                break
        await _type_into(pilot, "#sync-confirm", dialog._preview.confirmation)
        dialog.query_one("#sync-apply").press()
        await pilot.pause()
        assert "Apply running" in str(dialog.query_one("#sync-error").render())
        dialog.query_one("#sync-cancel").press()
        await pilot.pause()
        assert pilot.app.screen.__class__.__name__ == "SyncDialog"
        for _ in range(30):
            await pilot.pause()
            if "CANCELLED" in str(dialog.query_one("#sync-error").render()):
                break
        status = str(dialog.query_one("#sync-error").render())
        assert "CANCELLED" in status
        assert "stopped while the copy was running" in status
        assert "SUCCEEDED" not in status


def test_encrypted_config_preview_without_passphrase_does_not_run(tmp_path):
    backend = Backend(tmp_path / "state", demo=False)
    user = backend.generate_key("mesh", "alice@lab", passphrase="test-pass-1", confirm_empty=False)
    preview = backend.preview_editorconfig(
        "dev_" + "ab" * 16,
        "dev_" + "cd" * 16,
        "ep_" + "ef" * 16,
        user["id"],
        str(tmp_path / ".editorconfig"),
        "/tmp/project",
        "push",
    )
    assert preview.executable is False
    assert preview.block_reason == "encrypted_identity"
    assert "not started" in preview.text
    assert "passphrase" not in str(preview.payload)


def test_destination_check_keeps_the_path_off_the_command(monkeypatch):
    import base64

    from sshush.stage2exec import _DEST_KIND, _destination_kind

    seen: dict[str, object] = {}

    def stdout(ctx, payload, command, stdin=None):
        seen["command"] = command
        seen["stdin"] = stdin
        return "symlink\n"

    monkeypatch.setattr("sshush.stage2exec._ssh_stdout", stdout)
    kind = _destination_kind(None, {}, "/tmp/project/.editorconfig")  # type: ignore[arg-type]
    assert kind == "symlink"
    assert seen["command"] == _DEST_KIND
    assert "/tmp/project/.editorconfig" not in str(seen["command"])
    assert seen["stdin"] == base64.b64encode(b"/tmp/project/.editorconfig") + b"\n"
