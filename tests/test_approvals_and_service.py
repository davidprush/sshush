from __future__ import annotations

import json
import os
import time
from pathlib import Path

from sshush.approvals import consume
from sshush.backend import Backend
from sshush.canon import payload_hash
from sshush.discover import discover_host
from sshush.errors import ApprovalError, SSHushError
from sshush.jobs import is_success
from sshush.present import is_green_status, presentation
from sshush.service import pid_is_our_service, start_service, status_service, stop_service
from sshush.summary import summarize_jobs
from tests.netutil import host_routes


def _enable_loopback(backend: Backend) -> str:
    from tests.netutil import enable_on_link

    return enable_on_link(backend)


def _host_key() -> str:
    import base64
    import struct

    blob = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + (b"\x33" * 32)
    return f"ssh-ed25519 {base64.b64encode(blob).decode()} host"


def test_approval_is_exact_and_cannot_be_replayed(tmp_path: Path):
    backend = Backend(tmp_path / "state", demo=False)
    address = _enable_loopback(backend)
    device = backend.add_device(
        display="loop",
        origin_value="remote",
        user="alice",
        endpoints=[
            {"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}
        ],
    )
    endpoint = device["endpoints"][0]
    key = _host_key()
    from sshush.keys import parse_public_key

    fingerprint = parse_public_key(key).fingerprint
    preview = backend.preview_enroll(device["id"], endpoint["id"], fingerprint, key)
    assert preview.executable
    approval = backend.approve(preview, fingerprint)
    job = backend.submit(approval["id"], dry_run=True)
    assert job["status"] == "dry_run"
    assert not is_success(job["status"])
    assert presentation("partial")[1] != "status-verified"
    assert is_green_status("partial") is False
    with_error = False
    try:
        backend.submit(approval["id"])
    except ApprovalError:
        with_error = True
    assert with_error
    # A changed port is a different payload and cannot reuse the stored approval.
    mutated = dict(preview.payload)
    mutated["port"] = 2222
    assert payload_hash(mutated) != approval["payload_hash"]
    try:
        consume(backend.paths.inventory_db, approval["id"], mutated)
        raised = False
    except ApprovalError:
        raised = True
    assert raised


def _until(check, timeout: float = 45.0, step: float = 0.05):
    """1.1.5 (D8): wait for a condition rather than a fixed time, so a loaded machine only makes the test slower."""
    deadline = time.monotonic() + timeout
    value = check()
    while not value and time.monotonic() < deadline:
        time.sleep(step)
        value = check()
    return value


def test_service_lifecycle_reconnect_cancel_and_restart(tmp_path: Path, monkeypatch, request):
    backend = Backend(tmp_path / "state", demo=False)
    # never leave a service behind for the next test, whatever happens here
    request.addfinalizer(lambda: stop_service(backend.paths, wait=10))
    address = _enable_loopback(backend)
    monkeypatch.setenv("ALL_PROXY", "http://proxy.example:9")
    monkeypatch.setenv("SSH_AUTH_SOCK", "/tmp/not-an-agent")
    log = tmp_path / "argv.json"
    script = tmp_path / "fake-ssh"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys, time\n"
        f"open({str(log)!r}, 'w').write(json.dumps({{'argv': sys.argv, 'env': dict(os.environ)}}))\n"
        "mode = os.environ.get('MODE', '')\n"
        "if '--sleep' in sys.argv:\n"
        "    time.sleep(30)\n"
        "sys.stdout.buffer.write(b'sshush-ok\\n')\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    monkeypatch.setenv("SSHUSH_SSH_BIN", str(script))
    device = backend.add_device(
        display="loop",
        origin_value="local",
        user="alice",
        endpoints=[
            {"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}
        ],
    )
    key = _host_key()
    from sshush.keys import parse_public_key

    fingerprint = parse_public_key(key).fingerprint
    preview = backend.preview_enroll(device["id"], device["endpoints"][0]["id"], fingerprint, key)
    approval = backend.approve(preview, fingerprint)
    queued = backend.submit(approval["id"])
    assert queued["status"] == "queued"
    start_service(backend.paths, wait=30)
    _until(lambda: backend.jobs.get(queued["id"])["status"] not in {"queued", "running"})
    final = backend.jobs.get(queued["id"])
    assert final["status"] == "succeeded"
    assert final["success"] is True
    text = backend.paths.known_hosts.read_text()
    assert "sshush-" + device["id"] in text
    assert "StrictHostKeyChecking=no" not in text
    stopped = stop_service(backend.paths, wait=30)
    assert stopped["stopped"] is True, stopped
    assert _until(lambda: status_service(backend.paths)["running"] is False)
    # Reconnect: start again and a new queued job is still durable.
    start_service(backend.paths, wait=30)
    assert _until(lambda: status_service(backend.paths)["running"] is True)
    events_before = len(backend.jobs.list_client_events())
    backend.service_status()
    kinds = [item["kind"] for item in backend.jobs.list_client_events()]
    assert "connected" in kinds
    assert len(kinds) >= events_before
    # Crash reconciliation.
    running = backend.jobs.create_job(
        action="ssh.connect_check",
        status="running",
        payload={"action": "ssh.connect_check"},
        approval_id=None,
    )
    assert (gone := stop_service(backend.paths, wait=30))["stopped"] is True, gone
    # The stop path does not reconcile; the next start does.
    start_service(backend.paths, wait=30)
    assert backend.jobs.get(running["id"])["status"] == "interrupted"
    assert not is_success("interrupted")
    # Cancellation of a sleeping ssh child.
    sleep_script = tmp_path / "sleep-ssh"
    sleep_script.write_text(
        "#!/usr/bin/env python3\nimport time\ntime.sleep(30)\n",
        encoding="utf-8",
    )
    sleep_script.chmod(0o755)
    monkeypatch.setenv("SSHUSH_SSH_BIN", str(sleep_script))
    # The already-running service inherited the previous binary. Restart to pick up the sleeper.
    assert (gone := stop_service(backend.paths, wait=30))["stopped"] is True, gone
    start_service(backend.paths, wait=30)
    user_key = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    connect = backend.preview_connect(
        device["id"], device["id"], device["endpoints"][0]["id"], user_key["id"]
    )
    capproval = backend.approve(connect, connect.confirmation)
    job = backend.submit(capproval["id"])
    _until(lambda: backend.jobs.get(job["id"])["status"] != "queued")
    backend.cancel(job["id"])
    _until(lambda: backend.jobs.get(job["id"])["status"] not in {"queued", "running"})
    assert backend.jobs.get(job["id"])["status"] == "cancelled"
    assert (gone := stop_service(backend.paths, wait=30))["stopped"] is True, gone
    assert pid_is_our_service(1) is False
    backend.paths.pid_path.write_text("1\n", encoding="utf-8")
    result = stop_service(backend.paths)
    assert result["signalled"] is False
    # pid 1 must still be alive (portable: no /proc on macOS). EPERM also means alive.
    try:
        os.kill(1, 0)
    except PermissionError:
        pass


def test_partial_connect_is_not_success(tmp_path: Path):
    from sshush.executors import ExecContext, execute
    from sshush.ssh import Completed

    backend = Backend(tmp_path / "state", demo=False)
    address = _enable_loopback(backend)
    left = backend.add_device(
        display="left",
        origin_value="local",
        user="alice",
        endpoints=[
            {"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""}
        ],
    )
    right = backend.add_device(
        display="right",
        origin_value="remote",
        user="alice",
        endpoints=[
            {"host": address, "port": 22, "family_preference": "ipv4", "interface_preference": ""},
            {"host": address, "port": 2222, "family_preference": "ipv4", "interface_preference": ""},
        ],
    )
    key = _host_key()
    from sshush.keys import parse_public_key

    fingerprint = parse_public_key(key).fingerprint
    for endpoint in right["endpoints"]:
        preview = backend.preview_enroll(right["id"], endpoint["id"], fingerprint, key)
        approval = backend.approve(preview, fingerprint)
        # Run enroll in-process so both endpoints share one host key.
        job = backend.jobs.create_job(
            action="ssh.enroll", status="running", payload=approval["payload"], approval_id=approval["id"]
        )
        ctx = ExecContext(
            paths=backend.paths,
            inventory=backend.inventory,
            jobs=backend.jobs,
            cancel=__import__("threading").Event(),
            job_id=job["id"],
            discovery=discover_host(),
            routes=host_routes(),
        )
        result = execute(ctx, approval["payload"])
        assert result["status"] == "succeeded", result
    user_key = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    extra = {
        "src_device_id": left["id"],
        "dst_device_id": right["id"],
        "endpoint_id": right["endpoints"][1]["id"],
        "identity_key_id": user_key["id"],
    }
    preview = backend.preview_connect(
        left["id"],
        right["id"],
        right["endpoints"][0]["id"],
        user_key["id"],
        extra_checks=[extra],
    )

    def runner(argv, **kwargs):
        assert "StrictHostKeyChecking=yes" in argv
        assert "StrictHostKeyChecking=no" not in argv
        assert "ProxyJump=none" in argv
        assert "ProxyCommand=none" in argv
        assert kwargs["env"].get("ALL_PROXY") is None
        assert kwargs["env"].get("SSH_AUTH_SOCK") is None
        if any("2222" in item for item in argv):
            return Completed(1, b"", b"no", False, False)
        return Completed(0, b"sshush-ok\n", b"", False, False)

    approval = backend.approve(preview, preview.confirmation)
    ctx = ExecContext(
        paths=backend.paths,
        inventory=backend.inventory,
        jobs=backend.jobs,
        cancel=__import__("threading").Event(),
        job_id="job_" + "ab" * 16,
        discovery=discover_host(),
        routes=host_routes(),
        runner=runner,
    )
    # The executor reads cancel requests from the job row. Create a running row with this id if needed.
    result = execute(ctx, approval["payload"])
    assert result["status"] == "partial"
    assert not is_success(result["status"])
    summary = summarize_jobs([{"status": "partial"}, {"status": "succeeded"}])
    assert summary.startswith("Not complete")
    assert "full mesh" not in backend.topology().lower() or "not implied" in backend.topology().lower()


def test_demo_blocks_and_does_not_open_as_real(tmp_path: Path):
    demo = Backend(tmp_path / "demo", demo=True)
    names = [item["display_name"] for item in demo.inventory.list_devices()]
    assert "demo-this" in names
    assert len(names) >= 6
    assert all(name.startswith("demo-") for name in names)
    for device in demo.inventory.list_devices():
        for endpoint in device["endpoints"]:
            assert endpoint["hostkey_status"] == "untrusted"
            assert endpoint["address_status"] == "unpinned"
    device = demo.inventory.list_devices()[0]
    blocked = demo.preview_enroll(
        device["id"], device["endpoints"][0]["id"], "SHA256:" + "A" * 43, _host_key()
    )
    # Fingerprint may not match the sample key; either mismatch or demo block is acceptable
    # as long as nothing is trusted.
    assert blocked.executable is False
    assert demo.inventory.list_links() == []
    try:
        Backend(demo.paths.root, demo=False)
        opened = True
    except SSHushError:
        opened = False
    assert opened is False


def test_audit_redacts_secret_fields(tmp_path: Path):
    backend = Backend(tmp_path / "state", demo=False)
    backend.jobs.audit("example", {"passphrase": "super-secret", "purpose": "mesh"})
    raw = backend.paths.jobs_db.read_bytes()
    assert b"super-secret" not in raw
    text = json.dumps(backend.jobs.list_client_events())
    assert "super-secret" not in text
