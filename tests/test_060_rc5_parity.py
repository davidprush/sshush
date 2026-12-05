"""0.6.0rc5: TUI parity. Every 0.6 CLI command (plus policy discover/enable/
check/disable/show) has a TUI action with the same preview, typed approval and
undo, and the new actions are driven by pilot at 80x24 and 70x24."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

import pytest
from textual.widgets import Input, TextArea

from sshush.cli import build_parser
from sshush.discover import Discovery, Prefix
from sshush.mesh import fleet, meshplan, rekey
from sshush.mesh.gate import approve, confirmation_for
from sshush.ui import tools06
from sshush.ui.app import SSHushApp
from tests.test_060_mesh import _keys
from tests.test_060_rc3_policy import route_get
from tests.test_060_tui import _approve, _click, _confirmation, _fill, _open, _pick, _text
from tests.test_rc3_acceptance import _settle
from tests.test_rc7_fresh_state import fresh  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
GROUPS_06 = {"mesh", "undo", "shellenv", "sync", "tasks", "config", "github"}
POLICY = {"discover", "enable", "check", "disable", "show"}
# Flag modes that are their own action in the TUI.
MODES = {"mesh rekey --undo", "mesh rekey --list", "mesh matrix --plan", "mesh pin --hostkeys",
         "mesh fleet --example", "mesh fleet --install", "mesh fleet --save-state"}
SIZES = [(80, 24), (70, 24)]
TB_DISC = Discovery("ifconfig", (Prefix("en0", "192.0.2.0/24", False, "192.0.2.28"),
                                Prefix("en2", "169.254.0.0/16", True, "169.254.186.105"),
                                Prefix("bridge0", "169.254.0.0/16", True, "169.254.77.4")))


def _subparsers(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    return {}


def cli_commands() -> list[str]:
    out = []

    def walk(prefix: str, parser: argparse.ArgumentParser) -> None:
        subs = _subparsers(parser)
        if not subs:
            out.append(prefix)
            # positional choices (mesh authkeys install|remove) are separate actions too
            for action in parser._actions:
                if not action.option_strings and action.choices and action.dest == "mode":
                    out.extend(f"{prefix} {c}" for c in action.choices)
        for name, sub in subs.items():
            walk(f"{prefix} {name}".strip(), sub)

    for name, sub in _subparsers(build_parser()).items():
        if name in GROUPS_06:
            walk(name, sub)
        elif name == "policy":
            for pname, psub in _subparsers(sub).items():
                if pname in POLICY:
                    walk(f"policy {pname}", psub)
    return sorted(out) + sorted(MODES)


def test_every_06_cli_command_has_a_registered_tui_action():
    commands = cli_commands()
    assert len(commands) >= 45, commands
    missing = [c for c in commands if c not in tools06.PARITY]
    assert not missing, f"CLI commands with no TUI action: {missing}"
    for command in commands:
        screen, op = tools06.PARITY[command]
        assert hasattr(tools06, screen), screen
        assert op in {o.id for o in tools06.SCREEN_OPS[screen]}, (command, screen, op)
    stale = [k for k in tools06.PARITY if k not in commands]
    assert not stale, f"PARITY lists commands the CLI no longer has: {stale}"


def test_every_parity_screen_is_reachable_from_a_menu_and_a_shortcut(fresh):  # noqa: F811
    app = SSHushApp(fresh, demo=False)
    actions = {item.action: item.key for menu in app.menus for item in menu.items() if getattr(item, "action", "")}
    for screen in {s for s, _o in tools06.PARITY.values()}:
        name = {"MeshScreen": "mesh_screen", "SyncScreen": "sync_screen", "TasksScreen": "tasks_screen",
                "ConfigScreen": "config_screen", "GitHubScreen": "github_screen", "ChangesScreen": "changes_screen",
                "PolicyScreen": "policy_screen"}[screen]
        assert name in actions and actions[name], f"{screen} has no menu item with a shortcut"
        assert callable(getattr(app, f"action_{name}"))


def test_parity_doc_lists_every_command():
    doc = (ROOT / "docs" / "TUI-Parity.md").read_text()
    for command in cli_commands():
        assert f"`sshush {command}" in doc, command
    runbook = (ROOT / "docs" / "Runbook-0.6.0.md").read_text()
    assert "## Appendix: Doing this in the TUI" in runbook


# ------------------------------------------------------------------ pilots ----
def _seed(backend, this="host-a"):
    payload, text = fleet.seed_plan(backend, this)
    approve(backend, payload, text, confirmation_for(payload))
    fleet.apply_seed(backend, payload)


def _hostkey_line(tmp: Path, name: str) -> str:
    key = tmp / f"hk-{name}"
    subprocess.check_call(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)])
    return f"HOSTKEY {name} " + " ".join((tmp / f"hk-{name}.pub").read_text().split()[:2])


async def _run(pilot):
    await _click(pilot, "#t06-preview-btn")
    await _approve(pilot, "")


@pytest.mark.asyncio
@pytest.mark.parametrize("size", SIZES)
async def test_mesh_new_actions(tbfleet, size, monkeypatch, tmp_path):
    copied = []
    monkeypatch.setattr(tools06, "copy_to_clipboard", lambda _app, text: copied.append(text))
    hk = _hostkey_line(tmp_path, "local")
    monkeypatch.setattr(meshplan, "local_host_key_line", lambda: hk.split(" ", 2)[2])
    app = SSHushApp(tbfleet, demo=False)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        backend = app.backend
        _seed(backend)
        _keys(backend)
        backend.enable_interface("en0", "192.0.2.0/24", "APPROVE en0 192.0.2.0/24")
        backend.enable_interface("bridge0", "169.254.77.0/24", "APPROVE PINNED bridge0 169.254.77.0/24")
        await _open(pilot, "m")
        await _pick(pilot, "show")
        await _run(pilot)
        assert "has_passphrase=0" in _text(app, "#t06-preview") and "This Mac: host-a" in _text(app, "#t06-preview")
        await _pick(pilot, "hostkey")
        await _run(pilot)
        assert copied == [hk.replace("local", "host-a", 1)] and "Copied" in _text(app, "#t06-preview")
        # Pasted HOSTKEY lines: a bad paste keeps the text; a good one previews and pins.
        await _pick(pilot, "pin-paste")
        area = app.screen.query_one("#t06-f-pin-paste-lines", TextArea)
        area.text = "HOSTKEY host-b ssh-ed25519"
        await _click(pilot, "#t06-preview-btn")
        assert "bad HOSTKEY line" in _text(app, "#t06-status") and area.text == "HOSTKEY host-b ssh-ed25519"
        # The real pin_plan needs live DNS and routes (covered by the sshd test); here we check
        # the pasted text reaches it intact and that its approval and apply run through the gate.
        seen = {}

        def fake_plan(_b, hostkeys, **_n):
            seen.update(hostkeys)
            return {"action": "mesh.pin", "items": 2, "plan_sha256": "ab" * 32}, "Pin 2 endpoints\n", ["p1", "p2"]

        monkeypatch.setattr(meshplan, "pin_plan", fake_plan)
        monkeypatch.setattr(meshplan, "apply_pins", lambda _b, previews: [f"pinned {p}" for p in previews])
        lines = [_hostkey_line(tmp_path, "host-b"), _hostkey_line(tmp_path, "host-c")]
        area.text = "\n".join(["# pasted from the other Macs", *lines, ""])
        await _settle(pilot)
        await _click(pilot, "#t06-preview-btn")
        assert set(seen) == {"host-b", "host-c"} and seen["host-b"] == lines[0].split(" ", 2)[2]
        expected = _confirmation(app)
        assert expected.startswith("APPROVE PIN")
        await _approve(pilot, "APPROVE PIN wrong")
        assert "does not match" in _text(app, "#t06-status") and area.text.startswith("# pasted")
        await _approve(pilot, expected)
        assert "pinned p1" in _text(app, "#t06-preview")
        # Client fragment: the preview and the result show the Include line to add by hand.
        await _pick(pilot, "fragment")
        await _click(pilot, "#t06-preview-btn")
        assert "Include " in _text(app, "#t06-preview") and "does not have the Include line" in _text(app, "#t06-preview")
        await _approve(pilot, _confirmation(app))
        assert "FIRST line of ~/.ssh/config" in _text(app, "#t06-preview")
        assert meshplan.fragment_path(backend).exists()
        assert not (Path.home() / ".ssh" / "config").exists() or "sshush" not in (Path.home() / ".ssh" / "config").read_text()
        # Rekey list.
        payload, text = rekey.rekey_preview(backend, "mesh-tasks", no_passphrase=True)
        approve(backend, payload, text, confirmation_for(payload))
        row = rekey.apply_rekey(backend, payload, None)
        await _pick(pilot, "rekey-list")
        await _run(pilot)
        assert row["id"] in _text(app, "#t06-preview")
        await _pick(pilot, "matrix-plan")
        await _run(pilot)
        assert "never initiate" in _text(app, "#t06-preview")
        await pilot.press("escape")
        await _settle(pilot)
        assert type(app.screen).__name__ == "Screen"


@pytest.mark.asyncio
@pytest.mark.parametrize("size", SIZES)
async def test_list_actions_on_sync_tasks_github_changes_config(fresh, size, monkeypatch):  # noqa: F811
    from sshush.errors import SSHushError
    from sshush.mesh import github, shellenv

    def no_gh():
        raise SSHushError("gh_missing", "gh is not signed in")

    monkeypatch.setattr(github, "remote_keys", no_gh)
    monkeypatch.setattr(shellenv, "dry_run_local", lambda: (0, "restore-path dry run: 0 changes"))
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        _seed(app.backend)
        for key, op, needle in [("s", "list", "No sync assignments"), ("s", "runs", "No sync runs yet"),
                                ("l", "list", "No tasks"), ("g", "list", "No GitHub keys"),
                                ("u", "list", "No SSHush 0.6 changes yet"), ("c", "shell-dry", "0 changes")]:
            await _open(pilot, key)
            await _pick(pilot, op)
            await _run(pilot)
            assert needle in _text(app, "#t06-preview"), (key, op)
            await _click(pilot, "#t06-back")
            assert type(app.screen).__name__ == "Screen"


@pytest.fixture
def tbfleet(tmp_path, monkeypatch):
    from sshush import policy as pol

    monkeypatch.setattr("sshush.backend.discover_host", lambda: TB_DISC)
    monkeypatch.setattr("sshush.policy.discover_host", lambda: TB_DISC)
    real = pol.evaluate_with_host

    def evaluate(address, policy, **kw):
        return real(address, policy, discovery=TB_DISC, routes=route_get(address, "bridge0"))

    monkeypatch.setattr(pol, "evaluate_with_host", evaluate)
    return tmp_path / "state"


@pytest.mark.asyncio
@pytest.mark.parametrize("size", SIZES)
async def test_policy_screen_discover_pinned_check_revoke(tbfleet, size):
    app = SSHushApp(tbfleet, demo=False)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        await _open(pilot, "p")
        assert type(app.screen).__name__ == "PolicyScreen"
        await _pick(pilot, "discover")
        await _run(pilot)
        body = _text(app, "#t06-preview")
        assert "    2  bridge0" in body and "APPROVE PINNED" in body
        # Exact approval by number.
        await _pick(pilot, "enable")
        await _fill(pilot, "enable", index="0")
        await _click(pilot, "#t06-preview-btn")
        assert _confirmation(app) == "APPROVE en0 192.0.2.0/24"
        await _approve(pilot, "APPROVE en0 192.0.2.0/24")
        # Pinned approval by interface and CIDR; a wrong line keeps every field.
        await _fill(pilot, "enable", index="", interface="bridge0", cidr="169.254.77.0/24")
        await _click(pilot, "#t06-preview-btn")
        assert _confirmation(app) == "APPROVE PINNED bridge0 169.254.77.0/24"
        assert "ROUTE-PINNED" in _text(app, "#t06-preview")
        await _approve(pilot, "APPROVE bridge0 169.254.77.0/24")
        assert "does not match" in _text(app, "#t06-status")
        assert app.screen.query_one("#t06-f-enable-cidr", Input).value == "169.254.77.0/24"
        await _approve(pilot, "APPROVE PINNED bridge0 169.254.77.0/24")
        assert "Approved bridge0 169.254.77.0/24" in _text(app, "#t06-preview")
        assert "route-pinned" in _text(app, "#t06-overview")
        await _pick(pilot, "check")
        await _fill(pilot, "check", addresses="169.254.77.3, 1.1.1.1")
        await _run(pilot)
        out = _text(app, "#t06-preview")
        assert "169.254.77.3: ALLOWED" in out and "1.1.1.1: DENIED" in out
        await _pick(pilot, "revoke")
        await _fill(pilot, "revoke", interface="bridge0", cidr="169.254.77.0/24")
        await _click(pilot, "#t06-preview-btn")
        await _approve(pilot, _confirmation(app))
        assert "route-pinned" not in _text(app, "#t06-overview")
        await _pick(pilot, "show")
        await _run(pilot)
        assert "192.0.2.0/24" in _text(app, "#t06-preview")
        await _click(pilot, "#t06-back")
        assert type(app.screen).__name__ == "Screen"


@pytest.mark.asyncio
async def test_discover_dialog_accepts_pinned_line(tbfleet):
    from sshush.ui.dialogs import DiscoverDialog

    app = SSHushApp(tbfleet, demo=False)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        app.push_screen(DiscoverDialog(app.backend))
        await _settle(pilot)
        box = app.screen.query_one("#discover-confirm", Input)
        box.value = "APPROVE PINNED bridge0 10.0.0.0/24"
        await _click(pilot, "#discover-enable")
        assert "Not approved" in str(app.screen.query_one("#discover-status").render())
        assert box.value == "APPROVE PINNED bridge0 10.0.0.0/24"
        box.value = "APPROVE PINNED bridge0 169.254.77.0/24"
        await _click(pilot, "#discover-enable")
        assert "route-pinned" in str(app.screen.query_one("#discover-status").render())
        assert any(e.route_pinned for e in app.backend.policy().enabled)


def test_cli_policy_disable_is_the_undo_of_enable(tbfleet, capsys):
    from sshush.cli import main

    state = str(tbfleet)
    assert main(["--state", state, "policy", "enable", "--interface", "bridge0", "--cidr", "169.254.77.0/24",
                 "--confirm", "APPROVE PINNED bridge0 169.254.77.0/24"]) == 0
    assert main(["--state", state, "policy", "disable", "--interface", "bridge0", "--cidr", "169.254.77.0/24",
                 "--confirm", "APPROVE bridge0 169.254.77.0/24"]) != 0
    assert main(["--state", state, "policy", "disable", "--interface", "bridge0", "--cidr", "169.254.77.0/24",
                 "--confirm", "APPROVE REVOKE bridge0 169.254.77.0/24"]) == 0
    from sshush.backend import Backend

    assert not Backend(tbfleet, demo=False).policy().enabled
