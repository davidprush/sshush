"""0.6.0rc4: `mesh rekey` (retire + create, with undo) and the `mesh keys` prompt
that never aborts halfway. Temp state only; passphrases never in argv."""

from __future__ import annotations

import io
import json
import sys

import pytest

from sshush.errors import SSHushError, ValidationError
from sshush.mesh import meshplan, rekey
from sshush.mesh.gate import approve, confirmation_for
from tests.test_060_mesh import _keys, _seeded
from tests.test_rc7_fresh_state import fresh  # noqa: F401


class _Tty(io.StringIO):
    def isatty(self) -> bool:
        return True


def _answers(monkeypatch, hidden, shown=()):
    hidden, shown = list(hidden), list(shown)
    monkeypatch.setattr(sys, "stdin", _Tty())
    monkeypatch.setattr("getpass.getpass", lambda _p="": hidden.pop(0))
    monkeypatch.setattr("builtins.input", lambda _p="": shown.pop(0))
    return hidden, shown


def _admin_keys(backend):
    return [k for k in backend.inventory.list_user_keys() if k["purpose"] == "mesh-admin"]


def test_generate_key_refuses_active_purpose_but_allows_after_retire(tmp_path):
    backend = _seeded(tmp_path, "host-b")
    _keys(backend)
    with pytest.raises(ValidationError, match="already exists"):
        backend.generate_key("mesh-admin", "x", passphrase=None, confirm_empty=True)
    old = meshplan.active_key(backend, "mesh-admin")
    meshplan.key_status_path(backend.paths.root).write_text(json.dumps({"retired": [old["id"]]}))
    new = backend.generate_key("mesh-admin", "x", passphrase=None, confirm_empty=True)
    assert meshplan.active_key(backend, "mesh-admin")["id"] == new["id"] != old["id"]


def test_rekey_with_passphrase_to_free_then_undo(tmp_path):
    backend = _seeded(tmp_path, "host-b")
    backend.generate_key("mesh-admin", "a", passphrase="correct horse 1", confirm_empty=False)
    for p in meshplan.UNATTENDED:
        backend.generate_key(p, p, passphrase=None, confirm_empty=True)
    old = meshplan.active_key(backend, "mesh-admin")
    assert old["has_passphrase"]
    payload, text = rekey.rekey_preview(backend, "mesh-admin", no_passphrase=True)
    assert confirmation_for(payload) == "APPROVE REKEY mesh-admin"
    assert "file is kept" in text and "not in any installed" in text and "--undo" in text
    with pytest.raises(SSHushError):
        approve(backend, payload, text, "APPROVE REKEY mesh-sync")
    assert meshplan.active_key(backend, "mesh-admin")["id"] == old["id"]
    approve(backend, payload, text, "APPROVE REKEY mesh-admin")
    with pytest.raises(ValidationError):  # the choice must match the preview
        rekey.apply_rekey(backend, payload, "sneaky")
    row = rekey.apply_rekey(backend, payload, None)
    active = meshplan.active_key(backend, "mesh-admin")
    assert active["id"] == row["new_key_id"] and not active["has_passphrase"] and not row["new_has_passphrase"]
    assert old["id"] in meshplan.retired_keys(backend.paths.root)
    assert (backend.paths.root / "keys" / "mesh-admin" / old["id"]).exists(), "the old key file is kept"
    assert len(_admin_keys(backend)) == 2
    # A second apply of the same plan drifts and changes nothing.
    with pytest.raises(SSHushError):
        rekey.apply_rekey(backend, payload, None)
    upayload, utext = rekey.undo_preview(backend, row["id"])
    assert confirmation_for(upayload) == f"APPROVE UNDO REKEY {row['id']}"
    approve(backend, upayload, utext, confirmation_for(upayload))
    rekey.apply_undo(backend, upayload)
    assert meshplan.active_key(backend, "mesh-admin")["id"] == old["id"]
    assert row["new_key_id"] in meshplan.retired_keys(backend.paths.root)
    with pytest.raises(ValidationError, match="already undone"):
        rekey.undo_preview(backend, row["id"])
    blob = json.dumps(rekey.list_rekeys(backend)) + (backend.paths.root / "key-status.json").read_text()
    assert "correct horse" not in blob and "sneaky" not in blob


def test_rekey_failure_leaves_old_key_active(tmp_path, monkeypatch):
    backend = _seeded(tmp_path, "host-b")
    _keys(backend)
    old = meshplan.active_key(backend, "mesh-tasks")
    payload, text = rekey.rekey_preview(backend, "mesh-tasks", no_passphrase=True)
    approve(backend, payload, text, confirmation_for(payload))

    def boom(*_a, **_k):
        raise SSHushError("keygen_failed", "boom")

    monkeypatch.setattr(backend, "generate_key", boom)
    with pytest.raises(SSHushError):
        rekey.apply_rekey(backend, payload, None)
    assert meshplan.active_key(backend, "mesh-tasks")["id"] == old["id"]
    assert old["id"] not in meshplan.retired_keys(backend.paths.root)


def test_rekey_preview_warns_where_old_key_was_installed(tmp_path):
    backend = _seeded(tmp_path, "host-b")
    _keys(backend)
    old = meshplan.active_key(backend, "mesh-admin")
    ids = [meshplan.active_key(backend, p)["id"] for p in meshplan.PURPOSES]
    for dst, mode, status, key_ids in [("host-a", "install", "succeeded", ids), ("host-c", "install", "failed", ids),
                                       ("host-r", "install", "succeeded", ["key_other"]),
                                       ("host-c2", "install", "succeeded", None)]:
        payload = {"dst_name": dst, "mode": mode, "source": "host-b"}
        if key_ids is not None:
            payload["key_ids"] = key_ids
        backend.jobs.create_job(action="authkeys.block", status=status, payload=payload, approval_id=None)
    hosts = rekey.installed_hosts(backend, old)
    assert hosts == ["host-a", "host-c2"]  # pre-rc4 job without ids counts; failed and other-key ones do not
    _p, text = rekey.rekey_preview(backend, "mesh-admin", no_passphrase=True)
    assert "WARNING" in text and "host-a" in text and "sshush mesh authkeys install --to" in text
    backend.jobs.create_job(action="authkeys.block", status="succeeded",
                            payload={"dst_name": "host-a", "mode": "remove"}, approval_id=None)
    assert rekey.installed_hosts(backend, old) == ["host-c2"]


def test_block_plan_records_key_ids(tmp_path):
    import inspect

    assert '"key_ids": key_ids' in inspect.getsource(meshplan.block_plan)


def test_ask_new_passphrase_paths():
    seq = iter(["", "pw1", "pw1"])
    shown = iter([""])
    assert rekey.ask_new_passphrase("mesh-admin", ask=lambda _p: next(seq), confirm=lambda _p: next(shown),
                                    say=lambda _m: None, isatty=lambda: True) == "pw1"
    seq = iter([""])
    assert rekey.ask_new_passphrase("mesh-admin", ask=lambda _p: next(seq), confirm=lambda _p: "NO PASSPHRASE",
                                    say=lambda _m: None, isatty=lambda: True) is None
    seq = iter(["a", "b", "c", "d", "", ])
    with pytest.raises(ValidationError, match="nothing was created"):
        rekey.ask_new_passphrase("mesh-admin", ask=lambda _p: next(seq), confirm=lambda _p: "no",
                                 say=lambda _m: None, isatty=lambda: True)
    with pytest.raises(ValidationError, match="terminal"):
        rekey.ask_new_passphrase("mesh-admin", isatty=lambda: False)


def test_cli_keys_empty_then_no_passphrase_creates_all(tmp_path, capsys, monkeypatch):
    from sshush.cli import main

    backend = _seeded(tmp_path, "host-b")
    hidden, shown = _answers(monkeypatch, [""], ["NO PASSPHRASE", "APPROVE NEW KEYS mesh-admin,mesh-sync,mesh-tasks"])
    assert main(["--state", str(tmp_path / "state"), "mesh", "keys"]) == 0
    out = capsys.readouterr().out
    assert "passphrase-free, as you chose" in out and not hidden and not shown
    assert meshplan.missing_purposes(backend) == []
    assert not meshplan.active_key(backend, "mesh-admin")["has_passphrase"]


def test_cli_keys_empty_then_retype_makes_protected_key(tmp_path, capsys, monkeypatch):
    from sshush.cli import main

    backend = _seeded(tmp_path, "host-b")
    _answers(monkeypatch, ["", "pw-a", "pw-b", "pw-c", "pw-c"], ["", "APPROVE NEW KEYS mesh-admin,mesh-sync,mesh-tasks"])
    assert main(["--state", str(tmp_path / "state"), "mesh", "keys"]) == 0
    assert "entries differ" in capsys.readouterr().out
    assert meshplan.active_key(backend, "mesh-admin")["has_passphrase"]
    assert not meshplan.active_key(backend, "mesh-sync")["has_passphrase"]


def test_cli_keys_gives_up_on_admin_but_creates_sync_and_tasks(tmp_path, capsys, monkeypatch):
    from sshush.cli import main

    backend = _seeded(tmp_path, "host-b")
    state = str(tmp_path / "state")
    _answers(monkeypatch, ["", "", ""], ["", "", "", "APPROVE NEW KEYS mesh-sync,mesh-tasks"])
    assert main(["--state", state, "mesh", "keys"]) == 1
    assert "mesh-admin is skipped" in capsys.readouterr().out
    assert meshplan.missing_purposes(backend) == ["mesh-admin"]
    # Later, the flag adds mesh-admin passphrase-free without a passphrase prompt.
    _answers(monkeypatch, [], ["APPROVE NEW KEYS mesh-admin"])
    assert main(["--state", state, "mesh", "keys", "--admin-no-passphrase"]) == 0
    assert meshplan.missing_purposes(backend) == []


def test_cli_keys_one_failure_does_not_stop_the_others(tmp_path, capsys, monkeypatch):
    from sshush.backend import Backend
    from sshush.cli import main

    _seeded(tmp_path, "host-b")
    real = Backend.generate_key

    def flaky(self, purpose, *a, **k):
        if purpose == "mesh-admin":
            raise SSHushError("keygen_failed", "simulated")
        return real(self, purpose, *a, **k)

    monkeypatch.setattr(Backend, "generate_key", flaky)
    _answers(monkeypatch, [], [])
    assert main(["--state", str(tmp_path / "state"), "mesh", "keys", "--admin-no-passphrase",
                 "--confirm", "APPROVE NEW KEYS mesh-admin,mesh-sync,mesh-tasks"]) == 1
    assert "FAILED mesh-admin" in capsys.readouterr().out
    assert meshplan.missing_purposes(Backend(tmp_path / "state", demo=False)) == ["mesh-admin"]


def test_cli_rekey_and_show(tmp_path, capsys, monkeypatch):
    from sshush.backend import Backend
    from sshush.cli import main

    backend = _seeded(tmp_path, "host-b")
    backend.generate_key("mesh-admin", "a", passphrase="pw-in-pty-only", confirm_empty=False)
    for p in meshplan.UNATTENDED:
        backend.generate_key(p, p, passphrase=None, confirm_empty=True)
    state = str(tmp_path / "state")
    with pytest.raises(SystemExit) as exc:
        main(["--state", state, "mesh", "rekey", "--purpose", "mesh-admin", "--no-passphrase"])
    assert exc.value.code == 3
    assert "APPROVE REKEY mesh-admin" in capsys.readouterr().out
    assert main(["--state", state, "mesh", "rekey", "--purpose", "mesh-admin", "--no-passphrase",
                 "--confirm", "APPROVE REKEY mesh-admin"]) == 0
    out = capsys.readouterr().out
    rid = out.rsplit("--undo ", 1)[1].split()[0]
    assert main(["--state", state, "mesh", "show"]) == 0
    show = [ln for ln in capsys.readouterr().out.splitlines() if "mesh-admin" in ln and "active" in ln]
    assert len(show) == 1 and "has_passphrase=0" in show[0]
    assert main(["--state", state, "mesh", "rekey", "--list"]) == 0
    assert rid in capsys.readouterr().out
    assert main(["--state", state, "mesh", "rekey", "--undo", rid, "--confirm", f"APPROVE UNDO REKEY {rid}"]) == 0
    assert meshplan.active_key(Backend(tmp_path / "state", demo=False), "mesh-admin")["has_passphrase"]
    # Protected new key without a terminal is refused before anything changes.
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    assert main(["--state", state, "mesh", "rekey", "--purpose", "mesh-admin", "--confirm", "APPROVE REKEY mesh-admin"]) == 1


def test_no_cli_option_takes_a_passphrase_value():
    from sshush.cli import build_parser

    seen = []

    def walk(parser):
        for action in parser._actions:
            if getattr(action, "choices", None) and isinstance(action.choices, dict):
                for sub in action.choices.values():
                    walk(sub)
            for opt in action.option_strings:
                if "passphrase" in opt or "password" in opt:
                    seen.append((opt, action.nargs))
    walk(build_parser())
    assert seen and all(nargs == 0 for _o, nargs in seen), seen


@pytest.mark.asyncio
async def test_tui_keys_needs_explicit_no_passphrase_then_rekey_and_undo(fresh):  # noqa: F811
    from textual.widgets import Input

    from sshush.mesh import fleet
    from sshush.ui.app import SSHushApp
    from tests.test_060_tui import _approve, _click, _confirmation, _fill, _open, _pick, _text
    from tests.test_rc3_acceptance import _settle

    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        backend = app.backend
        payload, text = fleet.seed_plan(backend, "host-b")
        approve(backend, payload, text, confirmation_for(payload))
        fleet.apply_seed(backend, payload)
        await _open(pilot, "m")
        await _pick(pilot, "keys")
        await _click(pilot, "#t06-preview-btn")
        await _approve(pilot, _confirmation(app))
        assert "not taken as passphrase-free" in _text(app, "#t06-status")
        assert meshplan.missing_purposes(backend) == list(meshplan.PURPOSES), "nothing created on a bad input"
        await _fill(pilot, "keys", admin_free="yes")
        await _click(pilot, "#t06-preview-btn")
        await _approve(pilot, _confirmation(app))
        assert meshplan.missing_purposes(backend) == []
        assert "passphrase=no" in _text(app, "#t06-preview")
        old = meshplan.active_key(backend, "mesh-admin")
        await _pick(pilot, "rekey")
        await _fill(pilot, "rekey", purpose="mesh-admin", free="no")
        app.screen.query_one("#t06-pass", Input).value = "tui-pw-1"
        app.screen.query_one("#t06-pass2", Input).value = "tui-pw-1"
        await _click(pilot, "#t06-preview-btn")
        assert _confirmation(app) == "APPROVE REKEY mesh-admin"
        await _approve(pilot, "APPROVE REKEY mesh-admin")
        new = meshplan.active_key(backend, "mesh-admin")
        assert new["id"] != old["id"] and new["has_passphrase"]
        rid = rekey.list_rekeys(backend)[0]["id"]
        assert rid in _text(app, "#t06-preview")
        await _pick(pilot, "rekey-undo")
        await _fill(pilot, "rekey-undo", rekey=rid)
        await _click(pilot, "#t06-preview-btn")
        await _approve(pilot, _confirmation(app))
        assert meshplan.active_key(backend, "mesh-admin")["id"] == old["id"]
        assert "has_passphrase=0" in _text(app, "#t06-overview")
