"""Stage 3 workflows, schedules, recovery, and the workflow dialog."""

from __future__ import annotations

import json
import os
import sys
import threading
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from sshush.approvals import consume, create_approval
from sshush.backend import Backend
from sshush.errors import ApprovalError, SSHushError, ValidationError
from sshush.jobs import JobStore
from sshush.workflows import WorkflowEngine

# 1.1.4: the slow child these tests start carries a marker unique to this test process, and the "it was killed"
# checks look only for that marker. A plain `sleep 30` from any other job on the same machine no longer fails them.
_SLEEP_MARK = f"sshush-test-sleeper-{os.getpid()}-{uuid.uuid4().hex[:12]}"


def _marked_sleep() -> list[str]:
    """A 30 s sleeper whose argv ends with this run's marker."""
    return [sys.executable, "-c", "import time; time.sleep(30)", _SLEEP_MARK]


def _sleeper_gone() -> bool:
    """True when no process started by this test run's _marked_sleep() is alive (full-width ps, all users)."""
    import subprocess

    return _SLEEP_MARK.encode() not in subprocess.check_output(["ps", "-ww", "-eo", "args"])

SRC = "dev_" + "11" * 16
DST = "dev_" + "22" * 16
EP = "ep_" + "33" * 16
EP2 = "ep_" + "44" * 16


def _step(key: str, action: str, *, depends: list[str] | None = None, retries: int = 0) -> dict:
    step = {
        "key": key,
        "action": action,
        "src_device_id": SRC,
        "device_id": DST if action == "sync.push" else SRC,
        "endpoint_id": EP2 if action == "sync.push" else EP,
        "identity_key_id": "",
        "timeout_seconds": 20,
        "retries": retries,
        "depends_on": depends or [],
    }
    if action == "sync.push":
        step.update(
            {
                "local_path": "/tmp/box",
                "remote_path": "/tmp/remote-box",
                "conflict": "update",
                "includes": [],
                "excludes": [],
            }
        )
    return step


def _engine(tmp_path, clock=None) -> WorkflowEngine:
    path = tmp_path / "jobs.db"
    JobStore(path)
    return WorkflowEngine(path, clock=clock, lease_seconds=30)


def _read(name: str = "morning-read") -> dict:
    return {"name": name, "steps": [_step("report", "host.read", retries=1)]}


def test_import_rejects_shell_secrets_cycles_and_deletion(tmp_path):
    engine = _engine(tmp_path)
    with pytest.raises(ValidationError):
        engine.validate_document({"name": "bad", "steps": [_step("report", "host.read")], "command": "rm -rf /"})
    with pytest.raises(ValidationError):
        engine.validate_document({"name": "bad", "steps": [{**_step("report", "host.read"), "passphrase": "super-secret-value"}]})
    with pytest.raises(ValidationError):
        engine.validate_document({"name": "bad", "steps": [{**_step("report", "host.read"), "webhook": "https://example.test"}]})
    with pytest.raises(ValidationError):
        engine.import_text(json.dumps({"name": "bad", "steps": [{**_step("copy", "sync.push"), "delete": True}]}))
    engine.save(_read("first"))
    with pytest.raises(ValidationError):
        engine.save({"name": "first", "steps": [_step("report", "host.read")], "on": {"workflow": "first", "status": "succeeded"}})
    engine.save({"name": "second", "steps": [_step("a", "host.read"), _step("b", "host.read", depends=["a"])]})
    with pytest.raises(ValidationError):
        engine.validate_document(
            {"name": "loop", "steps": [_step("a", "host.read", depends=["b"]), _step("b", "host.read", depends=["a"])]}
        )
    assert "super-secret-value" not in json.dumps(engine.events())


def test_two_claimants_and_one_owner(tmp_path):
    engine = _engine(tmp_path)
    engine.save(_read())
    engine.start_run("morning-read")
    barrier = threading.Barrier(2)
    found: list[str] = []

    def claim(owner: str) -> None:
        barrier.wait()
        run = engine._claim_queued(owner)
        found.append("" if run is None else owner)

    threads = [threading.Thread(target=claim, args=(owner,)) for owner in ("one", "two")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(found) == ["", "one"] or sorted(found) == ["", "two"]
    assert sum(1 for item in found if item) == 1


def test_expired_mutation_is_not_replayed_and_read_can_repeat(tmp_path):
    engine = _engine(tmp_path)
    engine.save(
        {
            "name": "mixed",
            "steps": [_step("copy", "sync.push"), _step("report", "host.read")],
        }
    )
    run = engine.start_run("mixed")
    calls: list[str] = []

    def runner(spec, cancel):
        calls.append(spec["action"])
        return {"status": "succeeded", "error_code": None, "error_message": spec["key"]}

    waiting = engine.tick("owner", step_runner=runner, needs_passphrase=lambda spec: False)
    assert waiting["state"] == "waiting"
    assert waiting["run"]["status"] == "awaiting_approval"
    assert calls == []
    from sshush.jobs import connect

    old = "2000-01-01T00:00:00+00:00"
    with connect(engine.path) as conn:
        conn.execute(
            "UPDATE wf_runs SET status='running', owner_token='dead', lease_until=? WHERE id=?",
            (old, run["id"]),
        )
        conn.execute(
            "UPDATE wf_steps SET status='running' WHERE run_id=? AND step_key='copy'",
            (run["id"],),
        )
    assert engine.recover_expired() == 1
    recovered = engine.get_run(run["id"])
    assert recovered["status"] == "needs_reconciliation"
    assert recovered["steps"][0]["status"] == "uncertain"
    again = engine.tick("other", step_runner=runner, needs_passphrase=lambda spec: False)
    assert again["state"] == "idle"
    assert calls == []
    engine.reconcile(run["id"])
    moved = engine.tick("other", step_runner=runner, needs_passphrase=lambda spec: False)
    assert calls == ["host.read"]
    assert moved["run"]["steps"][0]["status"] == "skipped"
    assert "not replayed" in (moved["run"]["steps"][0]["error_message"] or "")


def test_expired_read_is_retried_without_a_second_owner(tmp_path):
    engine = _engine(tmp_path)
    engine.save(_read())
    run = engine.start_run("morning-read")
    from sshush.jobs import connect

    with connect(engine.path) as conn:
        conn.execute(
            "UPDATE wf_runs SET status='running', owner_token='dead', lease_until=? WHERE id=?",
            ("2000-01-01T00:00:00+00:00", run["id"]),
        )
        conn.execute("UPDATE wf_steps SET status='running' WHERE run_id=?", (run["id"],))
    engine.recover_expired()
    recovered = engine.get_run(run["id"])
    assert recovered["status"] == "queued"
    assert recovered["steps"][0]["status"] == "pending"
    calls: list[str] = []

    def runner(spec, cancel):
        calls.append(spec["key"])
        return {"status": "succeeded", "error_code": None, "error_message": "ok"}

    engine.tick("live", step_runner=runner, needs_passphrase=lambda spec: False)
    finished = engine.tick("live", step_runner=runner, needs_passphrase=lambda spec: False)
    assert calls == ["report"]
    assert finished["run"]["status"] == "succeeded"


def test_retry_bound_partial_and_pause_does_not_replay(tmp_path):
    engine = _engine(tmp_path)
    engine.save(
        {
            "name": "pair",
            "steps": [_step("one", "host.read", retries=2), _step("two", "host.read", depends=["one"], retries=0)],
        }
    )
    engine.start_run("pair")
    calls: list[str] = []

    def fail_second(spec, cancel):
        calls.append(spec["key"])
        if spec["key"] == "two":
            return {"status": "failed", "error_code": "remote_read_failed", "error_message": "down"}
        return {"status": "succeeded", "error_code": None, "error_message": "ok"}

    seen = ""
    for _ in range(6):
        outcome = engine.tick("owner", step_runner=fail_second, needs_passphrase=lambda spec: False)
        seen = outcome["run"]["status"]
        if seen in {"partial", "failed", "succeeded"}:
            break
    assert seen == "partial"
    assert calls.count("one") == 1
    assert calls.count("two") == 1

    engine.save(
        {"name": "retry", "steps": [_step("report", "host.read", retries=2)]}
    )
    engine.start_run("retry")
    attempts = {"n": 0}

    def always_fail(spec, cancel):
        attempts["n"] += 1
        return {"status": "failed", "error_code": "remote_read_failed", "error_message": "down"}

    status = ""
    for _ in range(6):
        outcome = engine.tick("owner", step_runner=always_fail, needs_passphrase=lambda spec: False)
        status = outcome["run"]["status"]
        if status == "failed":
            break
    assert status == "failed"
    assert attempts["n"] == 3


def test_pause_resume_does_not_replay_a_finished_step(tmp_path):
    engine = _engine(tmp_path)
    engine.save(
        {"name": "two", "steps": [_step("one", "host.read"), _step("two", "host.read", depends=["one"])]}
    )
    run = engine.start_run("two")
    calls: list[str] = []

    def runner(spec, cancel):
        calls.append(spec["key"])
        if spec["key"] == "two":
            for _ in range(30):
                if cancel is not None and cancel.is_set():
                    return {"status": "cancelled", "error_code": "cancelled", "error_message": "stopped"}
                __import__("time").sleep(0.05)
        return {"status": "succeeded", "error_code": None, "error_message": spec["key"]}

    holder: list[dict] = []

    def background() -> None:
        holder.append(engine.tick("owner", step_runner=runner, needs_passphrase=lambda spec: False))
        holder.append(engine.tick("owner", step_runner=runner, needs_passphrase=lambda spec: False))

    thread = threading.Thread(target=background)
    thread.start()
    for _ in range(40):
        if calls == ["one", "two"]:
            break
        __import__("time").sleep(0.05)
    engine.request_control(run["id"], "pause")
    thread.join(timeout=5)
    assert calls.count("one") == 1
    paused = engine.get_run(run["id"])
    assert paused["status"] == "paused"
    assert paused["steps"][0]["status"] == "succeeded"
    engine.resume(run["id"])
    engine.tick("owner2", step_runner=runner, needs_passphrase=lambda spec: False)
    engine.tick("owner2", step_runner=runner, needs_passphrase=lambda spec: False)
    assert calls.count("one") == 1
    assert engine.get_run(run["id"])["steps"][0]["status"] == "succeeded"


def test_schedule_timezone_missed_rules_and_dedup(tmp_path):
    clock = {"now": datetime(2026, 1, 15, 13, 0, tzinfo=UTC)}
    engine = _engine(tmp_path, clock=lambda: clock["now"])
    engine.save(_read())
    schedule = engine.add_schedule(
        "morning",
        "morning-read",
        hour=9,
        minute=0,
        timezone="America/New_York",
        missed="skip",
        grace_seconds=900,
    )
    assert schedule["next_fire_at"].startswith("2026-01-15T14:00:00")
    clock["now"] = datetime(2026, 1, 15, 16, 30, tzinfo=UTC)
    engine.fire_schedules()
    assert engine.list_runs() == []
    assert any(item["kind"] == "schedule.missed" for item in engine.events())
    skipped = engine.list_schedules()[0]
    assert skipped["next_fire_at"].startswith("2026-01-16T14:00:00")

    clock["now"] = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
    once = engine.add_schedule(
        "catchup",
        "morning-read",
        hour=9,
        minute=0,
        timezone="America/New_York",
        missed="once",
        grace_seconds=900,
    )
    late = datetime.fromisoformat(once["next_fire_at"]) + timedelta(hours=3)
    clock["now"] = late
    engine.fire_schedules()
    engine.fire_schedules()
    runs = engine.list_runs("morning-read")
    assert len(runs) == 1
    assert runs[0]["trigger_kind"] == "schedule"


def test_trigger_depth_and_cycle(tmp_path):
    engine = _engine(tmp_path)
    engine.save(_read("a"))
    for name, source in (("b", "a"), ("c", "b"), ("d", "c"), ("e", "d")):
        engine.save({"name": name, "steps": [_step("report", "host.read")], "on": {"workflow": source, "status": "succeeded"}})
        engine.set_trigger_enabled(name, True)
    engine.save({"name": "back", "steps": [_step("report", "host.read")], "on": {"workflow": "a", "status": "succeeded"}})
    engine.set_trigger_enabled("back", True)
    with pytest.raises(ValidationError):
        engine.save({"name": "a", "steps": [_step("report", "host.read")], "on": {"workflow": "back", "status": "any"}})
        engine.set_trigger_enabled("a", True)

    def runner(spec, cancel):
        return {"status": "succeeded", "error_code": None, "error_message": "ok"}

    engine.start_run("a")
    for _ in range(12):
        engine.tick("owner", step_runner=runner, needs_passphrase=lambda spec: False)
    names = []
    for run in engine.list_runs():
        workflow = engine.get(run["workflow_id"])
        names.append((workflow["name"], run["depth"], run["status"]))
    started = {name for name, _depth, _status in names}
    assert "e" not in started
    assert "d" in started


def test_edit_does_not_change_an_active_run_and_approval_is_not_reused(tmp_path):
    backend = Backend(tmp_path / "state", demo=False)
    local = backend.add_device(
        display="here", origin_value="local", user="alice",
        endpoints=[{"host": "192.0.2.10", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    remote = backend.add_device(
        display="lab", origin_value="remote", user="alice",
        endpoints=[{"host": "192.0.2.11", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    key = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    doc = {
        "name": "copy",
        "steps": [
            {
                "key": "copy",
                "action": "sync.push",
                "src_device_id": local["id"],
                "device_id": remote["id"],
                "endpoint_id": remote["endpoints"][0]["id"],
                "identity_key_id": key["id"],
                "timeout_seconds": 20,
                "retries": 0,
                "depends_on": [],
                "local_path": "/tmp/box",
                "remote_path": "/tmp/one",
                "conflict": "skip",
                "includes": [],
                "excludes": [],
            }
        ],
    }
    backend.save_workflow(doc)
    run = backend.workflows.start_run("copy")
    outcome = backend.workflow_tick("test")
    assert outcome["run"]["status"] == "awaiting_approval"
    doc["steps"][0]["remote_path"] = "/tmp/two"
    backend.save_workflow(doc)
    assert backend.workflows.get_run(run["id"])["steps"][0]["spec"]["remote_path"] == "/tmp/one"
    payload = {"action": "sync.apply", "itemize_sha256": "ab" * 32, "dry_run": False}
    from sshush.approvals import expected_confirmation
    from sshush.storage import connect as inv_connect

    approval = create_approval(
        backend.paths.inventory_db, payload, "preview", expected_confirmation(payload)
    )
    with inv_connect(backend.paths.inventory_db) as conn:
        conn.execute("UPDATE approvals SET expires_at=? WHERE id=?", ("2000-01-01T00:00:00+00:00", approval["id"]))
    with pytest.raises(ApprovalError):
        consume(backend.paths.inventory_db, approval["id"], approval["payload"])
    stored = json.dumps(backend.workflows.get_run(run["id"]))
    assert "APPROVE SYNC" not in stored
    assert approval["id"] not in stored


def test_local_host_read_workflow_uses_the_executor(tmp_path):
    backend = Backend(tmp_path / "state", demo=False)
    local = backend.add_device(
        display="here", origin_value="local", user="alice",
        endpoints=[{"host": "192.0.2.10", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    backend.save_workflow(
        {
            "name": "morning-read",
            "steps": [
                {
                    "key": "report",
                    "action": "host.read",
                    "src_device_id": local["id"],
                    "device_id": local["id"],
                    "endpoint_id": local["endpoints"][0]["id"],
                    "identity_key_id": "",
                    "timeout_seconds": 20,
                    "retries": 0,
                    "depends_on": [],
                }
            ],
        }
    )
    run = backend.workflows.start_run("morning-read")
    status = ""
    for _ in range(4):
        outcome = backend.workflow_tick("test")
        status = outcome["run"]["status"] if outcome["run"] else status
        if status == "succeeded":
            break
    assert status == "succeeded"
    text = backend.workflows.get_run(run["id"])["steps"][0]["result_text"]
    assert text
    from sshush.cli import main

    with pytest.raises(SystemExit):
        main(["--state", str(tmp_path / "state"), "--plain", "workflows", "list"])
    with pytest.raises(SystemExit):
        main(["--state", str(tmp_path / "state"), "--plain", "schedules", "add", "nightly", "morning-read", "--hour", "1", "--minute", "5", "--timezone", "UTC", "--missed", "skip"])


@pytest.mark.asyncio
async def test_workflow_dialog_runs_a_read_and_arms_a_schedule(tmp_path):
    from sshush.ui.app import SSHushApp

    app = SSHushApp(tmp_path / "state", demo=False)
    async with app.run_test(size=(110, 40)) as pilot:
        await pilot.pause()
        local = app.backend.add_device(
            display="here", origin_value="local", user="alice",
            endpoints=[{"host": "192.0.2.10", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        )
        app.push_screen(__import__("sshush.ui.dialogs", fromlist=["WorkflowDialog"]).WorkflowDialog())  # deferred: preserved source, no release entry point
        await pilot.pause()
        dialog = pilot.app.screen
        dialog.query_one("#wf-name").value = "morning-read"
        dialog.query_one("#wf-src").value = local["id"]
        dialog.query_one("#wf-dst").value = local["id"]
        dialog.query_one("#wf-add").press()
        await pilot.pause()
        dialog.query_one("#wf-save").press()
        await pilot.pause()
        dialog.query_one("#wf-run").press()
        seen = ""
        for _ in range(30):
            await pilot.pause()
            seen = str(dialog.query_one("#wf-status").render())
            if "succeeded" in seen:
                break
        assert "succeeded" in seen
        assert "host.read" in seen
        dialog.query_one("#wf-hour").value = "9"
        dialog.query_one("#wf-minute").value = "15"
        dialog.query_one("#wf-zone").value = "UTC"
        dialog.query_one("#wf-arm").press()
        await pilot.pause()
        schedule_text = str(dialog.query_one("#wf-status").render())
        assert "morning-read-daily" in schedule_text
        assert "enabled" in schedule_text
        assert "Next" in schedule_text
        dialog.query_one("#wf-disarm").press()
        await pilot.pause()
        assert "disabled" in str(dialog.query_one("#wf-status").render())


@pytest.mark.asyncio
async def test_workflow_dialog_mutation_waits_and_pause_does_not_replay(tmp_path, monkeypatch):
    from sshush.ui.app import SSHushApp

    calls: list[str] = []

    def runner(self, spec, cancel=None, passphrase=None):
        calls.append(spec["key"])
        if spec["key"] == "step2":
            for _ in range(40):
                if cancel is not None and cancel.is_set():
                    return {"status": "cancelled", "error_code": "cancelled", "error_message": "stopped"}
                __import__("time").sleep(0.05)
        return {"status": "succeeded", "error_code": None, "error_message": spec["key"]}

    monkeypatch.setattr(Backend, "run_workflow_step", runner)
    app = SSHushApp(tmp_path / "state", demo=False)
    async with app.run_test(size=(110, 40)) as pilot:
        await pilot.pause()
        local = app.backend.add_device(
            display="here", origin_value="local", user="alice",
            endpoints=[{"host": "192.0.2.20", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        )
        remote = app.backend.add_device(
            display="lab", origin_value="remote", user="alice",
            endpoints=[{"host": "192.0.2.21", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        )
        key = app.backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
        app.push_screen(__import__("sshush.ui.dialogs", fromlist=["WorkflowDialog"]).WorkflowDialog())  # deferred: preserved source, no release entry point
        await pilot.pause()
        dialog = pilot.app.screen
        dialog.query_one("#wf-name").value = "push-later"
        dialog.query_one("#wf-action").value = "sync.push"
        dialog.query_one("#wf-src").value = local["id"]
        dialog.query_one("#wf-dst").value = remote["id"]
        dialog.query_one("#wf-key").value = key["id"]
        dialog.query_one("#wf-local").value = "/tmp/box"
        dialog.query_one("#wf-remote").value = "/tmp/remote-box"
        dialog.query_one("#wf-add").press()
        await pilot.pause()
        dialog.query_one("#wf-save").press()
        await pilot.pause()
        dialog.query_one("#wf-run").press()
        seen = ""
        for _ in range(20):
            await pilot.pause()
            seen = str(dialog.query_one("#wf-status").render())
            if "awaiting_approval" in seen:
                break
        assert "awaiting_approval" in seen
        assert calls == []
        dialog.query_one("#wf-close").press()
        await pilot.pause()

        app.push_screen(__import__("sshush.ui.dialogs", fromlist=["WorkflowDialog"]).WorkflowDialog())  # deferred: preserved source, no release entry point
        await pilot.pause()
        dialog = pilot.app.screen
        dialog.query_one("#wf-name").value = "two-reads"
        dialog.query_one("#wf-action").value = "host.read"
        dialog.query_one("#wf-src").value = local["id"]
        dialog.query_one("#wf-dst").value = local["id"]
        dialog.query_one("#wf-add").press()
        await pilot.pause()
        dialog.query_one("#wf-add").press()
        await pilot.pause()
        dialog.query_one("#wf-save").press()
        await pilot.pause()
        dialog.query_one("#wf-run").press()
        for _ in range(40):
            await pilot.pause()
            if calls.count("step2") == 1:
                break
        dialog.query_one("#wf-pause").press()
        await pilot.pause()
        for _ in range(20):
            await pilot.pause()
            if "paused" in str(dialog.query_one("#wf-status").render()):
                break
        assert calls.count("step1") == 1
        dialog.query_one("#wf-resume").press()
        for _ in range(30):
            await pilot.pause()
            if "succeeded" in str(dialog.query_one("#wf-status").render()):
                break
        assert calls.count("step1") == 1
        assert "succeeded" in str(dialog.query_one("#wf-status").render())


def test_dst_gap_moves_forward_and_fold_uses_the_earlier_offset():
    from sshush.workflows import _civil_to_utc

    gap = _civil_to_utc(2026, 3, 8, 2, 30, "America/New_York")
    # 02:30 does not exist; the next valid minute is 03:00 EDT, which is 07:00 UTC.
    assert gap.isoformat().startswith("2026-03-08T07:00:00")
    fold = _civil_to_utc(2026, 11, 1, 1, 30, "America/New_York")
    assert fold.isoformat().startswith("2026-11-01T05:30:00")


def test_schedule_and_trigger_reserve_the_slot_with_the_run(tmp_path):
    clock = {"now": datetime(2026, 1, 15, 13, 0, tzinfo=UTC)}
    engine = _engine(tmp_path, clock=lambda: clock["now"])
    engine.save(_read())
    engine.add_schedule("morning", "morning-read", hour=9, minute=0, timezone="America/New_York", missed="once", grace_seconds=900)
    clock["now"] = datetime(2026, 1, 15, 14, 0, tzinfo=UTC)
    engine._fail_before_fire_commit = lambda: (_ for _ in ()).throw(RuntimeError("crash before commit"))
    with pytest.raises(RuntimeError):
        engine.fire_schedules()
    assert engine.list_runs() == []
    from sshush.jobs import connect

    with connect(engine.path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM wf_fires").fetchone()[0] == 0
    engine._fail_before_fire_commit = None
    barrier = threading.Barrier(2)

    def fire() -> None:
        barrier.wait()
        engine.fire_schedules()

    threads = [threading.Thread(target=fire) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(engine.list_runs("morning-read")) == 1
    engine.tick("worker", step_runner=lambda spec, cancel: {"status": "succeeded", "error_code": None, "error_message": "ok"}, needs_passphrase=lambda spec: False)
    engine.tick("worker", step_runner=lambda spec, cancel: {"status": "succeeded", "error_code": None, "error_message": "ok"}, needs_passphrase=lambda spec: False)
    engine.fire_schedules()
    assert len(engine.list_runs("morning-read")) == 1


def test_backend_approve_claims_before_copy_and_does_not_repeat(tmp_path, monkeypatch):
    backend = Backend(tmp_path / "state", demo=False)
    local = backend.add_device(
        display="here", origin_value="local", user="alice",
        endpoints=[{"host": "192.0.2.10", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    remote = backend.add_device(
        display="lab", origin_value="remote", user="alice",
        endpoints=[{"host": "192.0.2.11", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    key = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    backend.save_workflow(
        {
            "name": "copy",
            "steps": [
                {
                    "key": "copy",
                    "action": "sync.push",
                    "src_device_id": local["id"],
                    "device_id": remote["id"],
                    "endpoint_id": remote["endpoints"][0]["id"],
                    "identity_key_id": key["id"],
                    "timeout_seconds": 20,
                    "retries": 0,
                    "depends_on": [],
                    "local_path": "/tmp/box",
                    "remote_path": "/tmp/one",
                    "conflict": "skip",
                    "includes": [],
                    "excludes": [],
                }
            ],
        }
    )
    run = backend.workflows.start_run("copy")
    backend.workflow_tick("test")
    copies: list[str] = []
    token = "ab" * 32

    def preview(self, **kwargs):
        from sshush.backend import Preview

        payload = {
            "action": "sync.apply",
            "dry_run": False,
            "itemize_sha256": token,
            "local_path": kwargs["local_path"],
            "remote_path": kwargs["remote_path"],
            "conflict": kwargs["conflict"],
        }
        return Preview(payload, "listing note.txt\n", True)

    def execute_copy(self, preview, typed, passphrase=None, cancel=None, clock=None):
        copies.append(preview.payload["itemize_sha256"])
        if cancel is not None and cancel.is_set():
            return {"status": "cancelled", "error_code": "cancelled", "error_message": "stopped"}
        return {"status": "succeeded", "error_code": None, "error_message": "copied"}

    monkeypatch.setattr(Backend, "preview_sync", preview)
    monkeypatch.setattr(Backend, "run_foreground", execute_copy)
    shown = backend.preview_workflow_step(run["id"], "copy")
    assert "listing note.txt" in shown.text
    assert shown.confirmation in shown.text
    assert "/tmp/one" in shown.text
    with pytest.raises(SSHushError):
        backend.approve_workflow_step(run["id"], "copy", "WRONG")
    assert copies == []
    token_b = "cd" * 32

    def drifted(self, **kwargs):
        from sshush.backend import Preview

        payload = {
            "action": "sync.apply",
            "dry_run": False,
            "itemize_sha256": token_b,
            "local_path": kwargs["local_path"],
            "remote_path": kwargs["remote_path"],
            "conflict": kwargs["conflict"],
        }
        return Preview(payload, "listing changed\n", True)

    monkeypatch.setattr(Backend, "preview_sync", drifted)
    with pytest.raises(SSHushError) as drift:
        backend.approve_workflow_step(run["id"], "copy", shown.confirmation)
    assert drift.value.code == "plan_drift"
    assert copies == []
    monkeypatch.setattr(Backend, "preview_sync", preview)
    shown = backend.preview_workflow_step(run["id"], "copy")
    first = backend.approve_workflow_step(run["id"], "copy", shown.confirmation)
    assert copies == [token]
    assert first["steps"][0]["status"] == "succeeded" or first["status"] in {"queued", "succeeded"}
    with pytest.raises(SSHushError) as again:
        backend.approve_workflow_step(run["id"], "copy", shown.confirmation)
    assert again.value.code == "not_waiting"
    assert copies == [token]

    backend.save_workflow(
        {
            "name": "copy-cancel",
            "steps": [
                {
                    "key": "copy",
                    "action": "sync.push",
                    "src_device_id": local["id"],
                    "device_id": remote["id"],
                    "endpoint_id": remote["endpoints"][0]["id"],
                    "identity_key_id": key["id"],
                    "timeout_seconds": 20,
                    "retries": 0,
                    "depends_on": [],
                    "local_path": "/tmp/box",
                    "remote_path": "/tmp/two",
                    "conflict": "update",
                    "includes": [],
                    "excludes": [],
                }
            ],
        }
    )
    other = backend.workflows.start_run("copy-cancel")
    for _ in range(4):
        backend.workflow_tick("test")
        if backend.workflows.get_run(other["id"])["status"] == "awaiting_approval":
            break
    shown = backend.preview_workflow_step(other["id"], "copy")
    cancel = threading.Event()

    def cancel_during(self, preview, typed, passphrase=None, cancel=None, clock=None):
        copies.append("cancel")
        if cancel is not None:
            cancel.set()
        return {"status": "cancelled", "error_code": "cancelled", "error_message": "stopped"}

    monkeypatch.setattr(Backend, "run_foreground", cancel_during)
    cancelled = backend.approve_workflow_step(other["id"], "copy", shown.confirmation, cancel=cancel)
    assert cancelled["status"] == "needs_reconciliation"
    assert cancelled["steps"][0]["status"] == "uncertain"
    with pytest.raises(SSHushError):
        backend.approve_workflow_step(other["id"], "copy", shown.confirmation)
    assert copies.count("cancel") == 1

    backend.save_workflow(
        {
            "name": "copy-die",
            "steps": [
                {
                    "key": "copy",
                    "action": "sync.push",
                    "src_device_id": local["id"],
                    "device_id": remote["id"],
                    "endpoint_id": remote["endpoints"][0]["id"],
                    "identity_key_id": key["id"],
                    "timeout_seconds": 20,
                    "retries": 0,
                    "depends_on": [],
                    "local_path": "/tmp/box",
                    "remote_path": "/tmp/three",
                    "conflict": "update",
                    "includes": [],
                    "excludes": [],
                }
            ],
        }
    )
    dead = backend.workflows.start_run("copy-die")
    for _ in range(4):
        backend.workflow_tick("test")
        if backend.workflows.get_run(dead["id"])["status"] == "awaiting_approval":
            break
    shown = backend.preview_workflow_step(dead["id"], "copy")

    def die(self, preview, typed, passphrase=None, cancel=None, clock=None):
        copies.append("die")
        from sshush.jobs import connect

        with connect(backend.workflows.path) as conn:
            conn.execute(
                "UPDATE wf_runs SET owner_token='dead', lease_until='2000-01-01T00:00:00+00:00' WHERE id=?",
                (dead["id"],),
            )
        raise SystemExit(1)

    monkeypatch.setattr(Backend, "run_foreground", die)
    with pytest.raises(SystemExit):
        backend.approve_workflow_step(dead["id"], "copy", shown.confirmation)
    assert backend.workflows.recover_expired() == 1
    recovered = backend.workflows.get_run(dead["id"])
    assert recovered["status"] == "needs_reconciliation"
    assert recovered["steps"][0]["status"] == "uncertain"
    with pytest.raises(SSHushError):
        backend.approve_workflow_step(dead["id"], "copy", shown.confirmation)
    assert copies.count("die") == 1


def test_stale_owner_cannot_overwrite_a_reclaimed_step(tmp_path):
    engine = _engine(tmp_path)
    engine.save(_read())
    run = engine.start_run("morning-read")
    started = threading.Event()
    release = threading.Event()

    def stale(spec, cancel):
        started.set()
        release.wait(timeout=3)
        return {"status": "succeeded", "error_code": None, "error_message": "stale"}

    holder: list[dict] = []

    def background() -> None:
        holder.append(engine.tick("old", step_runner=stale, needs_passphrase=lambda spec: False))

    thread = threading.Thread(target=background)
    thread.start()
    assert started.wait(timeout=2)
    from sshush.jobs import connect

    with connect(engine.path) as conn:
        conn.execute(
            "UPDATE wf_runs SET lease_until='2000-01-01T00:00:00+00:00' WHERE id=?",
            (run["id"],),
        )
    assert engine.recover_expired() == 1

    def fresh(spec, cancel):
        return {"status": "succeeded", "error_code": None, "error_message": "fresh"}

    engine.tick("new", step_runner=fresh, needs_passphrase=lambda spec: False)
    engine.tick("new", step_runner=fresh, needs_passphrase=lambda spec: False)
    release.set()
    thread.join(timeout=3)
    saved = engine.get_run(run["id"])
    assert saved["steps"][0]["result_text"] == "fresh"
    assert "stale" not in (saved["steps"][0]["result_text"] or "")


def test_step_timeout_fails_the_read(tmp_path, monkeypatch):
    backend = Backend(tmp_path / "state", demo=False)
    local = backend.add_device(
        display="here", origin_value="local", user="alice",
        endpoints=[{"host": "192.0.2.10", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    backend.save_workflow(
        {
            "name": "slow",
            "steps": [
                {
                    "key": "report",
                    "action": "host.read",
                    "src_device_id": local["id"],
                    "device_id": local["id"],
                    "endpoint_id": local["endpoints"][0]["id"],
                    "identity_key_id": "",
                    "timeout_seconds": 1,
                    "retries": 0,
                    "depends_on": [],
                }
            ],
        }
    )

    def hang(ctx, payload):
        for _ in range(40):
            if ctx.cancel.is_set():
                return {"status": "cancelled", "error_code": "cancelled", "error_message": "stopped"}
            __import__("time").sleep(0.05)
        return {"status": "succeeded", "error_code": None, "error_message": "too late"}

    monkeypatch.setattr("sshush.executors.execute", hang)
    run = backend.workflows.start_run("slow")
    status = ""
    for _ in range(4):
        outcome = backend.workflow_tick("test")
        if outcome.get("run"):
            status = outcome["run"]["status"]
        if status in {"failed", "succeeded"}:
            break
    assert status == "failed"
    assert backend.workflows.get_run(run["id"])["steps"][0]["error_code"] == "timeout"


def test_import_stops_reading_past_the_size_limit(tmp_path):
    from sshush.cli import main

    path = tmp_path / "huge.json"
    path.write_bytes(b"{" + b"A" * 70_000)
    with pytest.raises(SystemExit):
        main(["--state", str(tmp_path / "state"), "--plain", "workflows", "import", str(path)])


def test_service_does_not_advance_stored_workflows(tmp_path, monkeypatch):
    from sshush.service import JobService

    backend = Backend(tmp_path / "state", demo=False)
    service = JobService(backend.paths)
    called: list[str] = []

    def tick(self, label="worker", *, step_runner, needs_passphrase, external_cancel=None):
        called.append(label)
        return {"state": "idle", "run": None}

    monkeypatch.setattr("sshush.workflows.WorkflowEngine.tick", tick)
    service._workflow_tick()
    assert called == []


def test_displaced_owner_cannot_reset_a_running_mutation_or_skip_steps(tmp_path):
    engine = _engine(tmp_path)
    engine.save({"name": "mixed", "steps": [_step("copy", "sync.push"), _step("later", "host.read", depends=["copy"])]})
    run = engine.start_run("mixed")
    from sshush.jobs import connect
    from sshush.workflows import _mint_owner

    old = _mint_owner()
    new = _mint_owner()
    future = "2099-01-01T00:00:00+00:00"
    with connect(engine.path) as conn:
        conn.execute(
            "UPDATE wf_runs SET status='running', owner_token=?, lease_until=? WHERE id=?",
            (new, future, run["id"]),
        )
        conn.execute(
            "UPDATE wf_steps SET status='running' WHERE run_id=? AND step_key='copy'",
            (run["id"],),
        )
    assert engine._mark_wait(run["id"], "copy", old, "awaiting_approval", "approval_required", "stale") is False
    kept = engine.get_run(run["id"])
    assert kept["owner_token"] == new
    assert kept["status"] == "running"
    assert kept["steps"][0]["status"] == "running"
    with connect(engine.path) as conn:
        conn.execute(
            "UPDATE wf_runs SET lease_until='2000-01-01T00:00:00+00:00' WHERE id=?",
            (run["id"],),
        )
    assert engine.recover_expired() == 1
    assert engine._mark_wait(run["id"], "copy", old, "awaiting_approval", "approval_required", "stale") is False
    uncertain = engine.get_run(run["id"])
    assert uncertain["status"] == "needs_reconciliation"
    assert uncertain["steps"][0]["status"] == "uncertain"
    with connect(engine.path) as conn:
        conn.execute(
            "UPDATE wf_steps SET status='failed' WHERE run_id=? AND step_key='copy'",
            (run["id"],),
        )
        conn.execute(
            "UPDATE wf_runs SET status='running', owner_token=?, lease_until=? WHERE id=?",
            (new, future, run["id"]),
        )
    engine._finish_from_steps(run["id"], old)
    finished = engine.get_run(run["id"])
    assert finished["owner_token"] == new
    assert finished["steps"][1]["status"] == "pending"


def test_deadline_kills_dns_before_copy_and_a_slow_copy_is_uncertain(tmp_path, monkeypatch):
    import os

    from sshush.ssh import StepClock, run_group

    with pytest.raises(SSHushError) as killed:
        run_group(_marked_sleep(), timeout=0.4, cancel=threading.Event())
    assert killed.value.code == "timeout"
    assert _sleeper_gone()

    clock = StepClock(0.05, threading.Event())
    __import__("time").sleep(0.1)
    called: list[int] = []
    monkeypatch.setattr(
        "sshush.policy.current_linux_routes",
        lambda: called.append(1) or [],
    )
    from sshush.policy import platform_routes

    with pytest.raises(SSHushError) as route_deadline:
        platform_routes(["192.0.2.10"], clock=clock)
    assert route_deadline.value.code == "timeout"
    assert called == []
    clock.close()

    backend = Backend(tmp_path / "state", demo=False)
    local = backend.add_device(
        display="here", origin_value="local", user="alice",
        endpoints=[{"host": "192.0.2.10", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    remote = backend.add_device(
        display="lab", origin_value="remote", user="alice",
        endpoints=[{"host": "slow.test", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    key = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    spec = {
        "key": "copy",
        "action": "sync.push",
        "src_device_id": local["id"],
        "device_id": remote["id"],
        "endpoint_id": remote["endpoints"][0]["id"],
        "identity_key_id": key["id"],
        "timeout_seconds": 1,
        "retries": 0,
        "depends_on": [],
        "local_path": "/tmp/box",
        "remote_path": "/tmp/one",
        "conflict": "update",
        "includes": [],
        "excludes": [],
    }
    backend.save_workflow({"name": "slow-name", "steps": [spec]})
    run = backend.workflows.start_run("slow-name")
    backend.workflow_tick("prep")
    from sshush.backend import Preview

    token = "ab" * 32

    def fast_plan(self, **kwargs):
        if kwargs.get("clock") is not None and kwargs["clock"].expired():
            raise SSHushError("timeout", "the step exceeded its deadline")
        return Preview(
            {
                "action": "sync.apply",
                "dry_run": False,
                "itemize_sha256": token,
                "local_path": kwargs["local_path"],
                "remote_path": kwargs["remote_path"],
                "conflict": kwargs.get("conflict", "update"),
            },
            "listing\n",
            True,
        )

    monkeypatch.setattr(Backend, "preview_sync", fast_plan)
    shown = backend.preview_workflow_step(run["id"], "copy")
    monkeypatch.setattr("sshush.dnsguard.dns_argv", lambda host, port: _marked_sleep())
    copies: list[str] = []

    def resolving_preview(self, **kwargs):
        self._read_payload(
            kwargs["src_device_id"],
            kwargs["device_id"],
            kwargs["endpoint_id"],
            "sync.apply",
            clock=kwargs.get("clock"),
        )
        return fast_plan(self, **kwargs)

    def explode(self, preview, typed, passphrase=None, cancel=None, clock=None):
        copies.append("copy")
        return {"status": "succeeded", "error_code": None, "error_message": "copied"}

    monkeypatch.setattr(Backend, "preview_sync", resolving_preview)
    monkeypatch.setattr(Backend, "run_foreground", explode)
    timed = backend.approve_workflow_step(run["id"], "copy", shown.confirmation)
    assert copies == []
    assert timed["steps"][0]["error_code"] == "timeout"
    assert _sleeper_gone()

    other = backend.add_device(
        display="lab2", origin_value="remote", user="alice",
        endpoints=[{"host": "192.0.2.12", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    spec["device_id"] = other["id"]
    spec["endpoint_id"] = other["endpoints"][0]["id"]
    spec["remote_path"] = "/tmp/two"
    backend.save_workflow({"name": "slow-copy", "steps": [spec]})
    copying = backend.workflows.start_run("slow-copy")
    monkeypatch.setattr(Backend, "preview_sync", fast_plan)
    for _ in range(6):
        backend.workflow_tick("copy")
        if backend.workflows.get_run(copying["id"])["status"] == "awaiting_approval":
            break
    shown = backend.preview_workflow_step(copying["id"], "copy")

    def slow_mutation(self, preview, typed, passphrase=None, cancel=None, clock=None):
        copies.append("mutation")
        from sshush.ssh import run_bounded

        run_bounded(_marked_sleep(), env=os.environ.copy(), timeout=20, stdin=None, cancel_event=cancel)
        return {"status": "cancelled", "error_code": "cancelled", "error_message": "stopped"}

    monkeypatch.setattr(Backend, "run_foreground", slow_mutation)
    stopped = backend.approve_workflow_step(copying["id"], "copy", shown.confirmation)
    assert stopped["status"] == "needs_reconciliation"
    assert stopped["steps"][0]["status"] == "uncertain"
    assert copies == ["mutation"]
    assert _sleeper_gone()
    with pytest.raises(SSHushError):
        backend.approve_workflow_step(copying["id"], "copy", shown.confirmation)


def _host_key_line() -> tuple[str, str]:
    import base64
    import struct

    from sshush.keys import parse_public_key

    blob = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + bytes(range(32))
    parsed = parse_public_key("ssh-ed25519 " + base64.b64encode(blob).decode("ascii"))
    return parsed.text, parsed.fingerprint


def test_executor_revalidation_uses_the_step_clock(tmp_path, monkeypatch):
    """Prep can succeed and the executor recheck still has to finish inside the deadline.

    The host-key check stays in front of the second lookup. A substituted copy is not
    used for the timeout. The slow command is the executor's own name lookup.
    """
    import ipaddress
    import os
    import sys

    from sshush.discover import Discovery, MainRoute, Prefix
    from sshush.executors import ExecContext, _policy
    from sshush.policy import Policy, enable_prefix, save_policy
    from sshush.ssh import Completed, StepClock

    discovery = Discovery("test", (Prefix("eth0", "192.0.2.0/24", False, "192.0.2.1"),))
    monkeypatch.setattr("sshush.backend.discover_host", lambda: discovery)
    monkeypatch.setattr("sshush.policy.discover_host", lambda: discovery)
    route_calls: list[int] = []
    clocks: list[object] = []
    import sshush.policy as policy_mod

    real_platform = policy_mod.platform_routes

    def routes() -> list[MainRoute]:
        route_calls.append(1)
        return [MainRoute("eth0", ipaddress.ip_network("192.0.2.0/24"), False, on_link=True)]

    def platform(addresses: list[str], clock: object | None = None) -> list[MainRoute]:
        clocks.append(clock)
        if sys.platform.startswith("linux"):
            return real_platform(addresses, clock)
        # Other platforms: same clock contract, injected route evidence.
        from sshush.ssh import StepClock

        if isinstance(clock, StepClock) and clock.expired():
            raise SSHushError("timeout", "the step exceeded its deadline before the route check")
        return routes()

    monkeypatch.setattr(policy_mod, "current_linux_routes", routes)
    monkeypatch.setattr(policy_mod, "platform_routes", platform)
    fast = [sys.executable, "-c", "import json; print(json.dumps(['192.0.2.50']))"]
    lookups: list[str] = []
    phase: dict[str, int | None] = {"slow_after": None}

    def argv(host: str, port: int) -> list[str]:
        if phase["slow_after"] is not None and len(lookups) >= int(phase["slow_after"]):
            return _marked_sleep()
        lookups.append(host)
        return list(fast)

    monkeypatch.setattr("sshush.dnsguard.dns_argv", argv)
    backend = Backend(tmp_path / "state", demo=False)
    save_policy(
        backend.paths.policy_json,
        enable_prefix(Policy(enabled=()), discovery, "eth0", "192.0.2.0/24"),
    )
    local = backend.add_device(
        display="here", origin_value="local", user="alice",
        endpoints=[{"host": "192.0.2.10", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    remote = backend.add_device(
        display="lab", origin_value="remote", user="alice",
        endpoints=[{"host": "lab.example", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    key = backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    tree = tmp_path / "tree"
    tree.mkdir()
    (tree / "note.txt").write_text("hello\n", encoding="utf-8")

    def read_step(name: str) -> dict:
        return {
            "name": name,
            "steps": [
                {
                    "key": "report",
                    "action": "host.read",
                    "src_device_id": local["id"],
                    "device_id": remote["id"],
                    "endpoint_id": remote["endpoints"][0]["id"],
                    "identity_key_id": key["id"],
                    "timeout_seconds": 1,
                    "retries": 0,
                    "depends_on": [],
                }
            ],
        }

    def drive(run_id: str, done):
        row = backend.workflows.get_run(run_id)
        for _ in range(8):
            if done(row):
                return row
            backend.workflow_tick("tick")
            row = backend.workflows.get_run(run_id)
        return row

    backend.save_workflow(read_step("unpinned"))
    unpinned = backend.workflows.start_run("unpinned")
    denied = drive(unpinned["id"], lambda row: row["status"] == "failed")
    assert denied["steps"][0]["error_code"] == "host_key_not_pinned"
    # Preparation resolves the name twice. The executor stops at the host key
    # and does not start a third lookup.
    assert lookups == ["lab.example", "lab.example"]
    assert len(route_calls) >= 2
    assert any(isinstance(item, StepClock) for item in clocks)

    text, fingerprint = _host_key_line()
    backend.inventory.write_identity(
        device_id=remote["id"],
        endpoint_id=remote["endpoints"][0]["id"],
        address="192.0.2.50",
        port=22,
        public_key=text,
        fingerprint=fingerprint,
        approval_id="job_" + "ab" * 16,
    )
    phase["slow_after"] = len(lookups) + 2
    before_routes = len(route_calls)
    before_clocks = len(clocks)
    backend.save_workflow(read_step("recheck"))
    recheck = backend.workflows.start_run("recheck")
    checked = drive(recheck["id"], lambda row: row["status"] == "failed")
    assert checked["steps"][0]["error_code"] == "timeout"
    assert checked["steps"][0]["status"] != "uncertain"
    assert len(route_calls) > before_routes
    assert any(isinstance(item, StepClock) for item in clocks[before_clocks:])
    assert _sleeper_gone()

    # Sync is deferred; this section only needs a supported *local* rsync
    # version check. macOS ships openrsync, so inject a fixed version banner
    # instead of depending on the host rsync. Copies still go through the fake
    # transport below; nothing is copied.
    fake_rsync = tmp_path / "bin" / "rsync"
    fake_rsync.parent.mkdir()
    fake_rsync.write_text(
        "#!/bin/sh\necho 'rsync  version 3.2.7  protocol version 31'\n", encoding="utf-8"
    )
    fake_rsync.chmod(0o755)
    monkeypatch.setenv("SSHUSH_RSYNC", str(fake_rsync))

    transport_calls: list[str] = []

    def transport(argv, *, env, timeout, stdin, cancel_event=None, pass_fds=()):
        from sshush.ssh import run_bounded

        transport_calls.append(argv[-1] if argv else "")
        if argv and argv[-1] == "rsync --version":
            return Completed(0, b"rsync  version 3.2.7  protocol version 31\n", b"", False, False)
        if argv and "rsync" in os.path.basename(argv[0]) and "--dry-run" in argv:
            return Completed(0, b"", b"", False, False)
        if argv and "rsync" in os.path.basename(argv[0]):
            return run_bounded(_marked_sleep(), env=env, timeout=20, stdin=None, cancel_event=cancel_event)
        return run_bounded(argv, env=env, timeout=timeout, stdin=stdin, cancel_event=cancel_event, pass_fds=pass_fds)

    original_init = ExecContext.__init__

    def init(self, *args, **kwargs):
        kwargs.setdefault("runner", transport)
        original_init(self, *args, **kwargs)

    monkeypatch.setattr(ExecContext, "__init__", init)
    phase["slow_after"] = None
    sync = {
        "key": "copy",
        "action": "sync.push",
        "src_device_id": local["id"],
        "device_id": remote["id"],
        "endpoint_id": remote["endpoints"][0]["id"],
        "identity_key_id": key["id"],
        "timeout_seconds": 1,
        "retries": 0,
        "depends_on": [],
        "local_path": str(tree),
        "remote_path": "/tmp/one",
        "conflict": "update",
        "includes": [],
        "excludes": [],
    }
    backend.save_workflow({"name": "preview-recheck", "steps": [sync]})
    preview_run = backend.workflows.start_run("preview-recheck")
    drive(preview_run["id"], lambda row: row["status"] == "awaiting_approval")
    phase["slow_after"] = len(lookups) + 2
    shown = backend.preview_workflow_step(preview_run["id"], "copy")
    assert shown.executable is False
    assert shown.block_reason == "timeout"
    assert _sleeper_gone()
    assert preview_run["id"]

    phase["slow_after"] = None
    sync["timeout_seconds"] = 4
    sync["remote_path"] = "/tmp/two"
    backend.save_workflow({"name": "approve-recheck", "steps": [dict(sync)]})
    approving = backend.workflows.start_run("approve-recheck")
    drive(approving["id"], lambda row: row["status"] == "awaiting_approval")
    shown = backend.preview_workflow_step(approving["id"], "copy")
    assert shown.executable is True
    assert "APPROVE SYNC" in shown.confirmation
    phase["slow_after"] = len(lookups) + 2
    marked = len(transport_calls)
    timed = backend.approve_workflow_step(approving["id"], "copy", shown.confirmation)
    assert timed["steps"][0]["error_code"] == "timeout"
    assert timed["steps"][0]["status"] != "uncertain"
    assert len(transport_calls) == marked
    assert _sleeper_gone()
    with pytest.raises(SSHushError):
        backend.approve_workflow_step(approving["id"], "copy", shown.confirmation)

    phase["slow_after"] = None
    sync["remote_path"] = "/tmp/three"
    backend.save_workflow({"name": "slow-copy", "steps": [dict(sync)]})
    copying = backend.workflows.start_run("slow-copy")
    drive(copying["id"], lambda row: row["status"] == "awaiting_approval")
    before_copy = len(lookups)
    shown = backend.preview_workflow_step(copying["id"], "copy")
    assert len(lookups) > before_copy
    after_preview = len(lookups)
    stopped = backend.approve_workflow_step(copying["id"], "copy", shown.confirmation)
    assert len(lookups) > after_preview
    assert stopped["status"] == "needs_reconciliation"
    assert stopped["steps"][0]["status"] == "uncertain"
    assert _sleeper_gone()
    with pytest.raises(SSHushError):
        backend.approve_workflow_step(copying["id"], "copy", shown.confirmation)

    plain = ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), "job_" + "00" * 16)
    assert plain.clock is None
    assert plain.resolver is None
    standalone_routes = len(route_calls)
    _policy(plain, ["192.0.2.50"])
    assert clocks[-1] is None
    assert len(route_calls) > standalone_routes
    from sshush.dnsguard import resolve_and_pin

    with pytest.raises(AssertionError, match="unexpected getaddrinfo"):
        resolve_and_pin(
            "lab.example",
            22,
            Policy(enabled=()),
            discovery,
            [],
            resolver=None,
        )
    expired = StepClock(0.05, threading.Event())
    __import__("time").sleep(0.12)
    bounded = backend._workflow_context(threading.Event(), "job_" + "cd" * 16, None, expired)
    assert bounded.resolver is not None
    assert bounded.clock is expired
    held = len(route_calls)
    with pytest.raises(SSHushError) as late:
        _policy(bounded, ["192.0.2.50"])
    assert late.value.code == "timeout"
    assert len(route_calls) == held
    expired.close()


@pytest.mark.asyncio
async def test_workflow_dialog_previews_then_approves_once(tmp_path, monkeypatch):
    from sshush.backend import Preview
    from sshush.ui.app import SSHushApp

    copies: list[int] = []
    token = "ef" * 32

    def preview(self, **kwargs):
        payload = {
            "action": "sync.apply",
            "dry_run": False,
            "itemize_sha256": token,
            "local_path": kwargs["local_path"],
            "remote_path": kwargs["remote_path"],
            "conflict": kwargs.get("conflict", "update"),
        }
        return Preview(payload, "listing note.txt\n", True)

    def execute_copy(self, preview, typed, passphrase=None, cancel=None, clock=None):
        copies.append(1)
        return {"status": "succeeded", "error_code": None, "error_message": "copied"}

    monkeypatch.setattr(Backend, "preview_sync", preview)
    monkeypatch.setattr(Backend, "run_foreground", execute_copy)
    app = SSHushApp(tmp_path / "state", demo=False)
    async with app.run_test(size=(120, 46)) as pilot:
        await pilot.pause()
        local = app.backend.add_device(
            display="here", origin_value="local", user="alice",
            endpoints=[{"host": "192.0.2.20", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        )
        remote = app.backend.add_device(
            display="lab", origin_value="remote", user="alice",
            endpoints=[{"host": "192.0.2.21", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        )
        key = app.backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
        app.push_screen(__import__("sshush.ui.dialogs", fromlist=["WorkflowDialog"]).WorkflowDialog())  # deferred: preserved source, no release entry point
        await pilot.pause()
        dialog = pilot.app.screen
        dialog.query_one("#wf-name").value = "push-once"
        dialog.query_one("#wf-action").value = "sync.push"
        dialog.query_one("#wf-src").value = local["id"]
        dialog.query_one("#wf-dst").value = remote["id"]
        dialog.query_one("#wf-key").value = key["id"]
        dialog.query_one("#wf-local").value = "/tmp/box"
        dialog.query_one("#wf-remote").value = "/tmp/remote-box"
        dialog.query_one("#wf-add").press()
        await pilot.pause()
        dialog.query_one("#wf-save").press()
        await pilot.pause()
        dialog.query_one("#wf-run").press()
        for _ in range(20):
            await pilot.pause()
            if "awaiting_approval" in str(dialog.query_one("#wf-status").render()):
                break
        assert "awaiting_approval" in str(dialog.query_one("#wf-status").render())
        dialog.query_one("#wf-preview").press()
        seen = ""
        for _ in range(20):
            await pilot.pause()
            seen = str(dialog.query_one("#wf-status").render())
            if "APPROVE SYNC" in seen and "/tmp/remote-box" in seen:
                break
        assert "APPROVE SYNC" in seen
        assert "/tmp/remote-box" in seen
        confirmation = "APPROVE SYNC " + token[:16]
        dialog.query_one("#wf-confirm").value = confirmation
        dialog.query_one("#wf-approve").press()
        for _ in range(20):
            await pilot.pause()
            if "succeeded" in str(dialog.query_one("#wf-status").render()):
                break
        assert copies == [1]
        dialog.query_one("#wf-approve").press()
        await pilot.pause()
        await pilot.pause()
        assert copies == [1]
