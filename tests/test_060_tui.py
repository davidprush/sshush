"""0.6 TUI screens: open from the Mesh menu and shortcuts, fit 80x24 and 70x24,
and every change goes through Preview, the typed approval line, and undo."""

from __future__ import annotations

import json

import pytest
from textual.widgets import Button, Input, Select, Static

from sshush.errors import ValidationError
from sshush.mesh import changeset, fleet, syncjobs, tasks
from sshush.ui.app import SSHushApp
from sshush.ui.menubar import MenuBar
from tests.test_060_mesh import fake_gh, fake_launchd  # noqa: F401
from tests.test_rc3_acceptance import _settle
from tests.test_rc7_fresh_state import fresh  # noqa: F401

SCREENS = [("m", "MeshScreen"), ("s", "SyncScreen"), ("l", "TasksScreen"), ("c", "ConfigScreen"), ("p", "PolicyScreen"),
           ("g", "GitHubScreen"), ("u", "ChangesScreen")]


def _text(app, wid):
    return str(app.screen.query_one(wid, Static).render())


async def _open(pilot, key):
    pilot.app.set_focus(None)
    await pilot.press(key)
    for _ in range(3):
        await _settle(pilot)


async def _pick(pilot, op):
    pilot.app.screen.query_one("#t06-op", Select).value = op
    await _settle(pilot)


async def _fill(pilot, op, **values):
    for key, value in values.items():
        pilot.app.screen.query_one(f"#t06-f-{op}-{key}", Input).value = value
    await _settle(pilot)


async def _click(pilot, wid):
    await pilot.click(wid)
    for _ in range(4):
        await _settle(pilot)


async def _wait_done(pilot):
    for _ in range(60):
        await pilot.pause(0.05)
        if "Working" not in _text(pilot.app, "#t06-status"):
            break
    await _settle(pilot)


async def _approve(pilot, typed):
    pilot.app.screen.query_one("#t06-confirm", Input).value = typed
    await _click(pilot, "#t06-approve")
    await _wait_done(pilot)


def _confirmation(app):
    body = _text(app, "#t06-preview")
    return body.rsplit("Type exactly: ", 1)[1].strip()


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(80, 24), (70, 24)])
@pytest.mark.parametrize("key,name", SCREENS)
async def test_screen_fits_and_has_a_way_forward_and_back(fresh, size, key, name):  # noqa: F811
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        bar = app.query_one(MenuBar)
        mesh_index = [m.title for m in bar.menus].index("Mesh")
        assert bar.spans[mesh_index][1] <= size[0], "Mesh menu title is cut off"
        await _open(pilot, key)
        assert type(app.screen).__name__ == name
        box = app.screen.query_one("#t06-dialog").region
        assert box.right <= size[0] and box.bottom <= size[1]
        # The way forward and back is always on screen; the rest scrolls into view when focused.
        for wid in ("#t06-preview-btn", "#t06-approve", "#t06-back", "#t06-scroll"):
            region = app.screen.query_one(wid).region
            assert region.width > 0 and region.height > 0 and box.contains_region(region), f"{wid} outside the dialog at {size}"
        scroll = app.screen.query_one("#t06-scroll").region
        for wid in ("#t06-op", "#t06-confirm"):
            app.screen.query_one(wid).focus()
            for _ in range(3):
                await _settle(pilot)
            region = app.screen.query_one(wid).region
            assert region.height > 0 and scroll.contains_region(region), f"{wid} does not scroll into view at {size}"
        assert _text(app, "#t06-overview")
        # Forward: a preview always says what to do next (or why it is blocked).
        await _click(pilot, "#t06-preview-btn")
        assert _text(app, "#t06-status")
        # Back by button, then again by Esc.
        await _click(pilot, "#t06-back")
        assert type(app.screen).__name__ == "Screen"
        await _open(pilot, key)
        await pilot.press("escape")
        await _settle(pilot)
        assert type(app.screen).__name__ == "Screen"


@pytest.mark.asyncio
async def test_mesh_seed_wrong_line_keeps_input_then_approves(fresh):  # noqa: F811
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        await _open(pilot, "m")
        await _pick(pilot, "seed")
        await _fill(pilot, "seed", this="nowhere")
        await _click(pilot, "#t06-preview-btn")
        assert "unknown mesh member" in _text(app, "#t06-status")
        assert app.screen.query_one("#t06-f-seed-this", Input).value == "nowhere"
        await _fill(pilot, "seed", this="host-a")
        await _click(pilot, "#t06-preview-btn")
        expected = _confirmation(app)
        assert expected.startswith("APPROVE SEED ")
        await _approve(pilot, "APPROVE SEED wrong")
        assert "does not match" in _text(app, "#t06-status")
        assert app.screen.query_one("#t06-confirm", Input).value == "APPROVE SEED wrong"
        assert fleet.load_mesh(app.backend.paths.root).get("this") in (None, "")
        # Editing a field drops the preview, so an approval always matches what was shown.
        await _fill(pilot, "seed", this="host-b")
        assert app.screen.query_one("#t06-approve", Button).disabled
        await _fill(pilot, "seed", this="host-a")
        await _click(pilot, "#t06-preview-btn")
        await _approve(pilot, _confirmation(app))
        assert "Seeded" in _text(app, "#t06-preview")
        assert fleet.load_mesh(app.backend.paths.root)["this"] == "host-a"
        assert "host-a" in _text(app, "#t06-overview") and "receive-only" in _text(app, "#t06-overview")
        # Read-only action: Run, no approval line.
        await _pick(pilot, "matrix-plan")
        await _click(pilot, "#t06-preview-btn")
        assert str(app.screen.query_one("#t06-approve", Button).label) == "Run"
        await _click(pilot, "#t06-approve")
        await _wait_done(pilot)
        assert "host-r" in _text(app, "#t06-preview")


@pytest.mark.asyncio
async def test_sync_assign_error_keeps_fields_then_undo_from_changes(fresh):  # noqa: F811
    app = SSHushApp(fresh, demo=False)
    payload, text = fleet.seed_plan(app.backend, "host-a")
    from sshush.mesh.gate import approve, confirmation_for

    approve(app.backend, payload, text, confirmation_for(payload))
    fleet.apply_seed(app.backend, payload)
    async with app.run_test(size=(70, 24)) as pilot:
        await _settle(pilot)
        await _open(pilot, "s")
        await _fill(pilot, "assign", id="docs", source="host-r", to="host-b", local="/Users/you/Docs")
        await _click(pilot, "#t06-preview-btn")
        assert "validation" in _text(app, "#t06-status")
        assert app.screen.query_one("#t06-f-assign-source", Input).value == "host-r"
        await _fill(pilot, "assign", source="host-a")
        await _click(pilot, "#t06-preview-btn")
        await _approve(pilot, _confirmation(app))
        assert "Applied" in _text(app, "#t06-preview")
        assert syncjobs.get_assignment(app.backend, "docs")["members"] == ["host-b"]
        assert "docs" in _text(app, "#t06-overview")
        # Revert of an unknown run is refused with a message, fields kept.
        await _pick(pilot, "revert")
        await _fill(pilot, "revert", run="run-nope")
        await _click(pilot, "#t06-preview-btn")
        assert _text(app, "#t06-status") and app.screen.query_one("#t06-f-revert-run", Input).value == "run-nope"
        await _click(pilot, "#t06-back")
        await _open(pilot, "u")
        change_id = changeset.list_changes(app.backend.paths.root)[-1]["id"]
        assert change_id in _text(app, "#t06-overview")
        await _fill(pilot, "undo", change=change_id)
        await _click(pilot, "#t06-preview-btn")
        assert _confirmation(app) == f"APPROVE UNDO {change_id}"
        await _approve(pilot, f"APPROVE UNDO {change_id}")
        assert "Undone" in _text(app, "#t06-preview")
    with pytest.raises(ValidationError):
        syncjobs.get_assignment(app.backend, "docs")


@pytest.mark.asyncio
async def test_tasks_add_run_and_remove(fresh, fake_launchd):  # noqa: F811
    agents, log = fake_launchd
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        await _open(pilot, "l")
        await _fill(pilot, "add", id="nightly-matrix", kind="matrix", when="03:30")
        await _click(pilot, "#t06-preview-btn")
        assert _confirmation(app) == "APPROVE TASK nightly-matrix"
        await _approve(pilot, "APPROVE TASK nightly-matrix")
        assert "Installed" in _text(app, "#t06-preview")
        assert tasks.plist_path("nightly-matrix").exists()
        assert "nightly-matrix" in _text(app, "#t06-overview")
        await _pick(pilot, "remove")
        await _fill(pilot, "remove", id="nightly-matrix")
        await _click(pilot, "#t06-preview-btn")
        await _approve(pilot, _confirmation(app))
        assert "Removed" in _text(app, "#t06-preview")
        assert not tasks.plist_path("nightly-matrix").exists()
        assert "bootout" in log.read_text()


@pytest.mark.asyncio
async def test_config_marks_herdr_unconfirmed_and_exports(fresh, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SSHUSH_NO_BREW", "1")
    home = tmp_path / "home"
    (home / ".gitconfig").write_text("[user]\n\tname = D\n")
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=(70, 24)) as pilot:
        await _settle(pilot)
        await _open(pilot, "c")
        assert "herdr" in _text(app, "#t06-overview") and "path unconfirmed" in _text(app, "#t06-overview")
        await _fill(pilot, "export", only="git")
        await _click(pilot, "#t06-preview-btn")
        await _click(pilot, "#t06-approve")
        await _wait_done(pilot)
        assert "exported git" in _text(app, "#t06-preview")
        manifest = json.loads((app.backend.paths.root / "config-export" / "manifest.json").read_text())
        assert any(item["path"] == ".gitconfig" for item in manifest["files"])


@pytest.mark.asyncio
async def test_github_create_passphrase_mismatch_then_create_and_register(fresh, fake_gh):  # noqa: F811
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        await _open(pilot, "g")
        assert "admin:public_key" in _text(app, "#t06-overview")
        await _click(pilot, "#t06-preview-btn")
        assert _confirmation(app) == "APPROVE NEW KEYS gh-main"
        app.screen.query_one("#t06-pass", Input).value = "one-passphrase"
        app.screen.query_one("#t06-pass2", Input).value = "other"
        await _approve(pilot, "APPROVE NEW KEYS gh-main")
        assert "differ" in _text(app, "#t06-status")
        assert app.screen.query_one("#t06-confirm", Input).value == "APPROVE NEW KEYS gh-main"
        app.screen.query_one("#t06-pass", Input).value = ""
        app.screen.query_one("#t06-pass2", Input).value = ""
        await _approve(pilot, "APPROVE NEW KEYS gh-main")
        assert "Created gh-main" in _text(app, "#t06-preview")
        assert "gh-main" in _text(app, "#t06-overview")
        await _pick(pilot, "register")
        await _click(pilot, "#t06-preview-btn")
        expected = _confirmation(app)
        assert expected.startswith("APPROVE GITHUB ADD ")
        await _approve(pilot, expected)
        assert "Done" in _text(app, "#t06-status"), _text(app, "#t06-status")
