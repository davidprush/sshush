"""Retained screens: menus, overlays, bounds, discovery, and key choices."""

from __future__ import annotations

import pytest
from textual.color import Color
from textual.widgets import Input

from sshush.meshgraph import Camera2D, build_mesh, pick, render_2d
from sshush.settings import Settings
from sshush.ui.app import SSHushApp

PANES = ("tab-inventory", "tab-topology", "tab-enroll", "tab-keys", "tab-jobs", "tab-settings")
FORBIDDEN = ("3D projection", "Workflows", "Homebrew", "File sync", "Metrics", "Start service")


def _assert_opaque_backdrop(app, where: str) -> None:
    """1.1.6 design (1.1.10 test): a dialog sits on a fully opaque theme-$background backdrop, nothing of the workspace
    shows anywhere around the dialog box, and the workspace screen is still mounted beneath it."""
    bg = app.screen.styles.background
    assert bg.a == 1, (where, bg)
    assert bg.hex.lower() == Color.parse(app.current_theme.background).hex.lower(), (where, bg)
    box = app.screen.query_one(".dialog").region
    for y, strip in enumerate(app.screen._compositor.render_strips()):
        row = "".join(seg.text for seg in strip)
        outside = "".join(ch for x, ch in enumerate(row) if not (box.x <= x < box.right and box.y <= y < box.bottom))
        assert not outside.strip(), (where, y, row)
    assert len(app.screen_stack) >= 2 and app.screen_stack[-2].query_one("#main-tabs") is not None, where


def _inside(app) -> None:
    width, height = app.size
    for widget in app.screen.query("Input, Button, Select"):
        if not widget.display or widget.region.width == 0 or widget.region.height == 0:
            continue
        region = widget.virtual_region
        assert region.x >= 0, widget.id
        assert region.y >= 0, widget.id
        assert region.right <= width, (widget.id, region, width)
        assert region.bottom <= height, (widget.id, region, height)


@pytest.mark.asyncio
async def test_menus_from_every_pane_and_discover_stays_put(tmp_path):
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        for tab_id in PANES:
            pilot.app.action_show_tab(tab_id)
            await pilot.pause()
            assert pilot.app.query_one("#main-tabs").active == tab_id
            for index in range(len(pilot.app.menus)):
                pilot.app.action_open_menu(index)
                await pilot.pause()
                assert pilot.app.screen.__class__.__name__ == "MenuScreen"
                listing = pilot.app.screen.query_one("#menu-list")
                rendered = " ".join(str(listing.get_option_at_index(i).prompt) for i in range(listing.option_count))
                for word in FORBIDDEN:
                    assert word not in rendered
                await pilot.press("escape")
                await pilot.pause()
                assert pilot.app.query_one("#main-tabs").active == tab_id
        pilot.app.action_show_tab("tab-keys")
        await pilot.pause()
        pilot.app.action_open_menu(3)
        await pilot.pause()
        listing = pilot.app.screen.query_one("#menu-list")
        rendered = " ".join(str(listing.get_option_at_index(i).prompt) for i in range(listing.option_count))
        assert "Discover interfaces" in rendered
        await pilot.press("enter")
        await pilot.pause()
        assert pilot.app.screen.__class__.__name__ == "DiscoverDialog"
        assert pilot.app.query_one("#main-tabs").active == "tab-keys"
        body = str(pilot.app.screen.query_one("#discover-body").render())
        assert "Source" in body or "failed" in body.lower() or "No interfaces" in body
        shot = pilot.app.export_screenshot()
        assert "Discover" in shot
        _assert_opaque_backdrop(pilot.app, "discover over tab-keys")  # 1.1.6: the Keys pane no longer shows through
        await pilot.press("escape")
        await pilot.pause()
        assert pilot.app.screen.__class__.__name__ != "DiscoverDialog"
        assert pilot.app.query_one("#main-tabs").active == "tab-keys"
        assert pilot.app.query_one("#key-purpose").display


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(120, 40), (100, 30), (80, 24)])
async def test_retained_controls_stay_inside_the_terminal(tmp_path, size):
    app = SSHushApp(tmp_path / f"state-{size[0]}", demo=True)
    async with app.run_test(size=size) as pilot:
        await pilot.pause()
        for tab_id in PANES:
            pilot.app.action_show_tab(tab_id)
            await pilot.pause()
            _inside(pilot.app)
        pilot.app.action_new_device()
        await pilot.pause()
        _inside(pilot.app)
        assert "Save" in str(pilot.app.screen.query_one("#dev-save").render())
        shot = pilot.app.export_screenshot()
        assert "Save" in shot
        _assert_opaque_backdrop(pilot.app, f"device form {size}")  # 1.1.6: the Inventory no longer shows through
        await pilot.press("escape")
        await pilot.pause()
        pilot.app.action_discover_dialog()
        await pilot.pause()
        _inside(pilot.app)
        for ident in ("#discover-enable", "#discover-close", "#discover-index"):
            assert pilot.app.screen.query_one(ident).virtual_region.width > 0
        await pilot.press("escape")


def test_drawn_label_is_the_mouse_target():
    devices = [
        {"id": f"dev_{index:032x}", "display_name": name, "origin": origin, "ssh_username": "demo", "endpoints": []}
        for index, (name, origin) in enumerate(
            (("demo-this", "local"), ("demo-cabin", "remote"), ("demo-pier", "remote"))
        )
    ]
    mesh = build_mesh(devices, [], demo=True)
    cols, rows = 70, 11
    drawn = render_2d(mesh, Camera2D(), cols, rows).plain.splitlines()
    cabin = devices[1]["id"]
    found = False
    for y, line in enumerate(drawn):
        token = "[demo-cabin]"
        if token not in line:
            continue
        x = line.index(token) + 2
        assert pick(mesh, "2d", Camera2D(), cols, rows, x, y) == cabin
        found = True
    assert found


@pytest.mark.asyncio
async def test_protected_key_rejects_a_mismatch_and_does_not_store_it(tmp_path):
    state = tmp_path / "state"
    app = SSHushApp(state, demo=False)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        pilot.app.action_show_tab("tab-keys")
        await pilot.pause()
        pilot.app.query_one("#key-purpose", Input).value = "mesh"
        pilot.app.query_one("#key-comment", Input).value = "alice@lab"
        pilot.app.query_one("#key-pass", Input).value = "alpha-pass-1"
        pilot.app.query_one("#key-pass-again", Input).value = "beta-pass-2"
        await pilot.click("#key-generate")
        await pilot.pause()
        assert pilot.app.backend.inventory.list_user_keys() == []
        assert "do not match" in str(pilot.app.query_one("#key-error").render())
        text = state.joinpath("settings.json").read_text(encoding="utf-8") if (state / "settings.json").exists() else ""
        assert "alpha-pass-1" not in text
        assert "beta-pass-2" not in text
        pilot.app.query_one("#key-pass", Input).value = ""
        pilot.app.query_one("#key-pass-again", Input).value = ""
        pilot.app.query_one("#key-generate").press()
        await pilot.pause()
        assert pilot.app.backend.inventory.list_user_keys() == []
        assert "both fields" in str(pilot.app.query_one("#key-error").render())


def test_legacy_topology_and_removed_commands(tmp_path):
    path = tmp_path / "settings.json"
    Settings(path).save({"topology_mode": "3d", "active_tab": "tab-nope"})
    loaded = Settings(path).load()
    assert loaded["topology_mode"] == "2d"
    assert loaded["active_tab"] == "tab-inventory"
    from sshush.cli import main

    with pytest.raises(SystemExit):
        main(["--state", str(tmp_path / "cli"), "--plain", "workflows", "list"])
    with pytest.raises(SystemExit):
        main(["--state", str(tmp_path / "cli"), "--plain", "schedules", "list"])
    with pytest.raises(SystemExit):
        main(["--state", str(tmp_path / "cli"), "--plain", "service", "start"])
