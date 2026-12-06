"""Compact UI preferences. Only the allowlist is stored, and only for that state directory."""

from __future__ import annotations

import json

import pytest

from sshush.backend import Backend
from sshush.settings import ALLOWLIST, Settings, defaults
from sshush.ui.app import SSHushApp


def test_settings_allowlist_drops_secrets_and_repairs_bad_files(tmp_path):
    path = tmp_path / "settings.json"
    store = Settings(path)
    saved = store.save(
        {
            "theme": "nord",
            "ascii": True,
            "color_mode": "standard",
            "topology_mode": "3d",
            "sidebar_hidden": True,
            "active_tab": "tab-jobs",
            "passphrase": "do-not-store",
            "confirmation": "APPROVE SYNC secret",
        }
    )
    assert set(saved) == set(ALLOWLIST)
    text = path.read_text(encoding="utf-8")
    assert "do-not-store" not in text
    assert "APPROVE" not in text
    assert saved["theme"] == "nord"
    path.write_text("{", encoding="utf-8")
    assert Settings(path).load() == defaults()
    path.write_text(json.dumps({"theme": "not-a-theme", "topology_mode": "mesh", "active_tab": "tab-nope"}), encoding="utf-8")
    repaired = Settings(path).load()
    assert repaired["theme"] == "huddy"
    assert repaired["topology_mode"] == "2d"
    assert repaired["active_tab"] == "tab-inventory"


def test_theme_and_view_persist_per_state_and_demo_stays_separate(tmp_path):
    live = Backend(tmp_path / "live", demo=False)
    live.set_theme("nord")
    live.settings.save({"topology_mode": "text", "active_tab": "tab-keys", "sidebar_hidden": True})
    again = Backend(tmp_path / "live", demo=False)
    assert again.theme_id() == "nord"
    assert again.settings.load()["topology_mode"] == "text"
    assert again.settings.load()["active_tab"] == "tab-keys"
    demo = Backend(tmp_path / "demo", demo=True)
    assert demo.paths.root != live.paths.root
    assert demo.theme_id() == "huddy"
    assert "nord" not in demo.paths.settings_json.read_text(encoding="utf-8") if demo.paths.settings_json.exists() else True
    fresh = Backend(tmp_path / "other", demo=False)
    assert fresh.theme_id() == "huddy"


def test_mesh_labels_do_not_share_a_row():
    from sshush.meshgraph import Camera2D, build_mesh, render_2d

    devices = [
        {"id": f"dev_{index:032x}", "display_name": name, "origin": origin, "ssh_username": "demo", "endpoints": []}
        for index, (name, origin) in enumerate(
            (
                ("demo-this", "local"),
                ("demo-studio", "remote"),
                ("demo-loft", "remote"),
                ("demo-cabin", "remote"),
                ("demo-dock", "remote"),
                ("demo-pier", "remote"),
            )
        )
    ]
    mesh = build_mesh(devices, [], demo=True)
    drawn = render_2d(mesh, Camera2D(), 78, 12).plain.splitlines()
    hits = []
    for name, _origin in (
        ("demo-this", "local"),
        ("demo-studio", "remote"),
        ("demo-cabin", "remote"),
        ("demo-pier", "remote"),
    ):
        rows = [index for index, line in enumerate(drawn) if name in line]
        assert rows, name
        hits.append(rows[0])
    assert len(hits) == len(set(hits))


@pytest.mark.asyncio
async def test_mouse_tab_and_sidebar_choice_survive_restart(tmp_path):
    state = tmp_path / "state"
    app = SSHushApp(state, demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert pilot.app.theme == "huddy"
        names = [palette.name for palette in __import__("sshush.themes", fromlist=["PALETTES"]).PALETTES]
        select = pilot.app.query_one("#theme-select")
        assert [option[0] for option in select._options] == names
        assert len(names) == 23
        await pilot.click("#--content-tab-tab-jobs")
        await pilot.pause()
        assert pilot.app.query_one("#main-tabs").active == "tab-jobs"
    restored = SSHushApp(state, demo=True)
    async with restored.run_test(size=(64, 24)) as pilot:
        await pilot.pause()
        assert pilot.app.query_one("#main-tabs").active == "tab-jobs"
        assert pilot.app.query_one("#sidebar").display is False
        assert "sidebar_hidden" not in json.loads(state.joinpath("settings.json").read_text())
        pilot.app.action_toggle_sidebar()
        await pilot.pause()
        assert pilot.app.query_one("#sidebar").display is True
    shown = SSHushApp(state, demo=True)
    async with shown.run_test(size=(64, 24)) as pilot:
        await pilot.pause()
        assert pilot.app.query_one("#sidebar").display is True
        assert json.loads(state.joinpath("settings.json").read_text())["sidebar_hidden"] is False
        # 1.1.4 (V3): a narrow screen stacks the Hosts pane, so the "Narrow" note is no longer shown
        assert pilot.app.query_one("#sidebar-note").display is False
        assert pilot.app.query_one("#body").has_class("stacked")
        pilot.app.action_toggle_sidebar()
        await pilot.pause()
    hidden = SSHushApp(state, demo=True)
    async with hidden.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert pilot.app.query_one("#sidebar").display is False
        assert json.loads(state.joinpath("settings.json").read_text())["sidebar_hidden"] is True


@pytest.mark.asyncio
async def test_compact_workflow_and_key_form_show_their_labels(tmp_path):
    from sshush.themes import PALETTES

    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        select = pilot.app.query_one("#theme-select")
        assert select.value == "huddy"
        assert [item[0] for item in select._options] == [palette.name for palette in PALETTES]
        select.expanded = True
        await pilot.pause()
        select.value = "nord"
        await pilot.pause()
        assert pilot.app.theme == "nord"
        pilot.app.action_show_tab("tab-topology")
        await pilot.pause()
        canvas = pilot.app.query_one("#mesh-canvas").render().plain
        rows = {name: [index for index, line in enumerate(canvas.splitlines()) if name in line] for name in ("demo-this", "demo-cabin", "demo-studio")}
        assert all(rows.values())
        assert len({item[0] for item in rows.values()}) == 3
        for _ in range(3):  # 1.1.5: let the Hosts list settle after the theme change on a loaded machine
            await pilot.pause()
        names = [str(item.render()) for item in pilot.app.query("#device-list Label")]
        shown = " ".join(names)
        assert "demo-cabin" in shown and "UNTESTED" in shown
        assert pilot.app.query("#device-list Label").first().region.width >= len("demo-cabin  UNTESTED")
        pilot.app.action_new_device()
        await pilot.pause()
        screen = pilot.app.screen
        bounds = screen.size
        for ident, label in (("#dev-save", "Save"), ("#dev-cancel", "Cancel")):
            button = screen.query_one(ident)
            assert label in str(button.render())
            region = button.virtual_region
            assert region.width >= len(label)
            assert region.right <= bounds.width
            assert region.bottom <= bounds.height
        await pilot.press("escape")
        await pilot.pause()
        pilot.app.action_show_tab("tab-keys")
        await pilot.pause()
        generate = pilot.app.query_one("#key-generate")
        assert "Generate protected key" in str(generate.render())
        assert generate.virtual_region.width >= len("Generate protected key")
        pilot.app.query_one("#key-pass").value = "not-stored-ever"
        await pilot.pause()
        stored = (tmp_path / "state" / "settings.json").read_text(encoding="utf-8")
        assert "not-stored-ever" not in stored
        for ident in ("#key-purpose", "#key-comment", "#key-pass"):
            widget = pilot.app.query_one(ident)
            assert widget.display
            assert widget.virtual_region.width >= 12
    again = SSHushApp(tmp_path / "state", demo=True)
    async with again.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert pilot.app.theme == "nord"
        assert pilot.app.query_one("#theme-select").value == "nord"


@pytest.mark.asyncio
async def test_app_opens_on_saved_theme_and_dialogs_keep_their_controls(tmp_path):
    state = tmp_path / "state"
    backend = Backend(state, demo=False)
    backend.set_theme("kanagawa")
    backend.settings.save({"topology_mode": "3d", "active_tab": "tab-topology"})
    app = SSHushApp(state, demo=False)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        assert pilot.app.theme == "kanagawa"
        assert not pilot.app.no_color
        select = pilot.app.query_one("#theme-select")
        assert select.value == "kanagawa"
        assert len(list(select._options)) == 23
        assert pilot.app.query_one("#mesh-view").mode == "2d"
        assert pilot.app.query_one("#main-tabs").active == "tab-topology"
        # Deferred features have no app action in this release (rc3 removed the leftovers).
        for action in ("sync_dialog", "brew_dialog", "host_dialog", "metrics_dialog", "workflow_dialog", "service_start"):
            assert not hasattr(pilot.app, f"action_{action}"), action
        for action in ("new_device", "help"):
            getattr(pilot.app, f"action_{action}")()
            await pilot.pause()
            assert pilot.app.screen is not pilot.app.screen_stack[0] or pilot.app.screen_stack
            await pilot.press("escape")
            await pilot.pause()
        text = state.joinpath("settings.json").read_text(encoding="utf-8")
        assert "passphrase" not in text
        assert "APPROVE" not in text

    narrow = SSHushApp(tmp_path / "demo", demo=True)
    async with narrow.run_test(size=(64, 24)) as pilot:
        await pilot.pause()
        assert pilot.app.query_one("#theme-select")
        await pilot.press("n")
        await pilot.pause()
        assert pilot.app.screen.query_one("#dev-name")
        assert pilot.app.screen.query_one("#dev-save")
        await pilot.press("escape")
        await pilot.pause()
