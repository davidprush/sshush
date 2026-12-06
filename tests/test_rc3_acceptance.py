"""0.5.0rc3 acceptance through the real interface: layout matrix, overlays,
focus restore, global menus from every pane, topology hit-testing, all
themes, saved preferences, NO_COLOR, and quiet startup."""

from __future__ import annotations

import json
import os
import stat

import pytest
from textual.color import Color
from textual.widgets import Button, Input, Select

from sshush.settings import Settings
from sshush.themes import BY_ID, DEFAULT, PALETTES, contrast, label_tokens
from sshush.ui.app import SSHushApp

LIFTED_MUTED = {"catppuccin-latte", "solarized-light", "dracula", "monokai", "kanagawa"}  # 1.1.4 (V1)
SIZES = [(120, 40), (100, 30), (80, 24), (70, 24)]
SIDEBAR = [None, False, True]  # unset (automatic), explicitly shown, explicitly hidden
PANES = ("tab-inventory", "tab-topology", "tab-enroll", "tab-keys", "tab-jobs", "tab-settings")
KEYS = {"tab-inventory": "1", "tab-topology": "2", "tab-enroll": "3", "tab-keys": "4", "tab-jobs": "5", "tab-settings": "6"}
PAD = 4  # label plus at most two cells on each side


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


def _label_len(button: Button) -> int:
    return len(str(button.label))


def _check_layout(app, where: str) -> None:
    """Every visible control stays inside its pane; buttons stay label-sized."""
    screen = app.screen
    if screen.__class__.__name__ == "Screen":
        pane = app.query_one("#main-tabs").region
        sidebar = app.query_one("#sidebar")
        if sidebar.display and app.query_one("#body").has_class("stacked"):  # 1.1.4 (V3): Hosts above the details
            assert pane.y >= sidebar.region.bottom, (where, pane, sidebar.region)
        elif sidebar.display:
            assert pane.x >= sidebar.region.right, (where, pane, sidebar.region)
    else:
        pane = screen.query_one(".dialog").region
        assert pane.width < app.size.width or pane.height < app.size.height, where
    assert pane.right <= app.size.width, (where, pane)
    rows: dict[int, list[Button]] = {}
    for widget in screen.query("Button, Input, Select, Checkbox, TextArea, DataTable"):
        if not widget.display or widget.region.width == 0 or widget.region.height == 0:
            continue
        region = widget.region
        assert region.x >= pane.x and region.right <= pane.right, (where, widget.id, region, pane)
        if isinstance(widget, Button):
            assert widget.size.width <= _label_len(widget) + PAD, (where, widget.id, widget.size.width)
            assert widget.size.width >= _label_len(widget), (where, widget.id, "label clipped")
            rows.setdefault(id(widget.parent), []).append(widget)
    for buttons in rows.values():
        parent = buttons[0].parent
        if "buttons" not in parent.classes or len(buttons) < 2:
            continue
        needed = sum(_label_len(b) + PAD for b in buttons)
        if needed <= parent.size.width - 2:
            assert len({b.region.y for b in buttons}) == 1, (where, [b.id for b in buttons], "fits but stacked")


async def _settle(pilot):
    await pilot.pause()
    await pilot.pause()


async def _open_menu_by_mouse(pilot, title: str):
    bar = pilot.app.query_one("#menubar")
    index = [m.title for m in bar.menus].index(title)
    start, _end = bar.spans[index]
    await pilot.click("#menubar", offset=(start + 1, 0))
    await _settle(pilot)
    assert pilot.app.screen.__class__.__name__ == "MenuScreen"


async def _choose_menu_item(pilot, label: str):
    listing = pilot.app.screen.query_one("#menu-list")
    for index in range(listing.option_count):
        option = listing.get_option_at_index(index)
        if label in str(option.prompt):
            listing.highlighted = index
            await pilot.press("enter")
            await _settle(pilot)
            return
    raise AssertionError(label)


@pytest.mark.asyncio
@pytest.mark.parametrize("size", SIZES)
@pytest.mark.parametrize("side", SIDEBAR)
async def test_layout_matrix_panes_dialogs_and_states(tmp_path, size, side):
    state = tmp_path / "state"
    if side is not None:
        state.mkdir(mode=0o700)
        Settings(state / "settings.json").save({"sidebar_hidden": side})
    app = SSHushApp(state, demo=True)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        sidebar = app.query_one("#sidebar")
        if side is None:
            assert sidebar.display is True  # 1.1.4 (V3): stacked below 88 columns, beside the details from 88 up
            assert app.query_one("#body").has_class("stacked") is (size[0] < 88)
        else:
            assert sidebar.display is (not side)
        for tab_id in PANES:
            await pilot.press(KEYS[tab_id])
            await _settle(pilot)
            assert app.query_one("#main-tabs").active == tab_id
            _check_layout(app, f"{size} {side} {tab_id}")
            for button in [b for b in app.screen.query(Button) if b.display and b.region.width]:
                before = button.size.width
                button.focus()
                await pilot.pause()
                assert button.size.width == before, (button.id, "focus changed width")
            _check_layout(app, f"{size} {side} {tab_id} focused")
        app.query_one("#check-run", Button).disabled = True
        await pilot.press("2")
        await _settle(pilot)
        _check_layout(app, f"{size} {side} disabled")
        await pilot.press("1")
        await _settle(pilot)
        openers = [("n", "DeviceForm"), ("e", "DeviceForm"), ("x", "RemoveDevice"), ("T", "ThemeModal"), ("question_mark", "HelpModal")]
        for key, name in openers:
            app.set_focus(None)
            await pilot.press(key)
            await _settle(pilot)
            assert app.screen.__class__.__name__ == name, (key, app.screen)
            _check_layout(app, f"{size} {side} {name}")
            # 1.1.6 design: an opaque backdrop, a smaller panel, the workspace still mounted beneath it.
            _assert_opaque_backdrop(app, f"{size} {side} {name}")
            dialog = app.screen.query_one(".dialog").region
            assert dialog.height < app.size.height - 1 or dialog.width < app.size.width, name
            await pilot.press("escape")
            await _settle(pilot)
            assert app.screen.__class__.__name__ == "Screen"
        for menu, label, name in (("Network", "Discover interfaces", "DiscoverDialog"), ("Help", "Topology controls", "TopologyHelp")):
            await _open_menu_by_mouse(pilot, menu)
            await _choose_menu_item(pilot, label)
            assert app.screen.__class__.__name__ == name
            _check_layout(app, f"{size} {side} {name}")
            await pilot.press("escape")
            await _settle(pilot)


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(120, 40), (70, 24)])
async def test_discover_from_every_pane_by_keyboard_and_mouse_restores_pane_and_focus(tmp_path, size):
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        for tab_id in PANES:
            await pilot.press(KEYS[tab_id])
            await _settle(pilot)
            focus_before = app.focused
            for route in ("keyboard", "mouse"):
                if route == "keyboard":
                    await pilot.press("f10")
                    await _settle(pilot)
                    for _ in range(3):
                        await pilot.press("right")
                        await _settle(pilot)
                    await _choose_menu_item(pilot, "Discover interfaces")
                else:
                    await _open_menu_by_mouse(pilot, "Network")
                    await _choose_menu_item(pilot, "Discover interfaces")
                assert app.screen.__class__.__name__ == "DiscoverDialog", (tab_id, route)
                assert app.query_one("#main-tabs").active == tab_id
                body = str(app.screen.query_one("#discover-body").render())
                assert "Source" in body or "failed closed" in body
                app.screen.query_one("#discover-close").focus()
                for key in ("1", "6", "n", "t", "b", "q"):
                    await pilot.press(key)
                    await pilot.pause()
                assert app.is_running and app.screen.__class__.__name__ == "DiscoverDialog"
                assert app.query_one("#main-tabs").active == tab_id
                if route == "keyboard":
                    await pilot.press("escape")
                else:
                    await pilot.click("#discover-close")
                await _settle(pilot)
                assert app.screen.__class__.__name__ == "Screen"
                assert app.query_one("#main-tabs").active == tab_id
                assert app.focused is focus_before, (tab_id, route, app.focused, focus_before)


@pytest.mark.asyncio
@pytest.mark.parametrize("size", SIZES)
async def test_topology_mouse_targets_match_drawn_labels_and_keyboard_selects(tmp_path, size):
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        await pilot.press("2")
        await _settle(pilot)
        view = app.query_one("#mesh-view")
        canvas = view.query_one("#mesh-canvas")
        lines = canvas.render().plain.splitlines()
        origin = canvas.content_region
        hits = 0
        for node in view.mesh.nodes:
            for y, line in enumerate(lines):
                x = line.find(node.label)
                if x < 0:
                    continue
                for dx in (0, len(node.label) - 1):
                    view.selected = None
                    await pilot.click(offset=(origin.x + x + dx, origin.y + y))
                    await pilot.pause()
                    assert view.selected == node.id, (size, node.label, dx)
                hits += 1
                break
        assert hits == len(view.mesh.nodes), (size, hits, lines)
        view.focus()
        seen = set()
        for _ in view.mesh.nodes:
            await pilot.press("right_square_bracket")
            seen.add(view.selected)
        assert seen == {n.id for n in view.mesh.nodes}
        assert "No node selected" not in str(view.query_one("#mesh-detail").render())


@pytest.mark.asyncio
async def test_all_22_themes_from_the_top_dropdown_persist_and_restore(tmp_path):
    state = tmp_path / "state"
    app = SSHushApp(state, demo=False)
    assert len(PALETTES) == 23  # 1.0.1: 22 Dirlume themes + HUDdy
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        assert app.theme == DEFAULT == "huddy"
        assert set(app.available_themes) == set(BY_ID)
        select = app.query_one("#theme-select", Select)
        for palette in PALETTES:
            select.focus()
            await pilot.press("enter")
            await _settle(pilot)
            overlay = select.query_one("SelectOverlay")
            target = [value for _label, value in select._options].index(palette.id)
            for _ in range(30):
                if overlay.highlighted == target:
                    break
                await pilot.press("down" if (overlay.highlighted or 0) < target else "up")
            await pilot.press("enter")
            await _settle(pilot)
            assert app.theme == palette.id
            assert json.loads((state / "settings.json").read_text())["theme"] == palette.id
            theme = app.current_theme
            assert theme.primary.lower() == palette.primary.lower()
            assert theme.background.lower() == palette.background.lower()
            # 1.1.4 (V1) muted text lifted where it was below 3:1; 1.1.5 (V2): every theme's muted text reads 4.5:1
            assert theme.variables["text-muted"] == label_tokens(palette)["text-muted"]
            assert contrast(label_tokens(palette)["text-muted"], palette.background) >= 4.5
    again = SSHushApp(state, demo=False)
    async with again.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        assert again.theme == PALETTES[-1].id
        assert again.query_one("#theme-select", Select).value == PALETTES[-1].id


@pytest.mark.asyncio
async def test_preferences_tabs_sidebar_secrets_corrupt_and_legacy(tmp_path):
    state = tmp_path / "state"
    path = state / "settings.json"
    app = SSHushApp(state, demo=False)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        assert "sidebar_hidden" not in (json.loads(path.read_text()) if path.exists() else {})
        await pilot.click("#--content-tab-tab-keys")
        await _settle(pilot)
        assert Settings(path).load()["active_tab"] == "tab-keys"
        for ident in ("#key-pass", "#key-pass-again"):
            app.query_one(ident).focus()
            for ch in "hunter2secret":
                await pilot.press(ch)
        app.set_focus(None)
        await pilot.press("5")
        await _settle(pilot)
        assert Settings(path).load()["active_tab"] == "tab-jobs"
        await pilot.press("b")
        await _settle(pilot)
        await pilot.press("6")
        await _settle(pilot)
        app.query_one("#ascii-toggle").value = True
        app.query_one("#color-mode", Input).value = "standard"
        await pilot.click("#save-appearance")
        await _settle(pilot)
        app.set_focus(None)
        await pilot.press("2")
        await _settle(pilot)
        await pilot.press("f10")
        await _settle(pilot)
        await pilot.press("right", "right")
        await _settle(pilot)
        await _choose_menu_item(pilot, "Text list")
    stored = json.loads(path.read_text())
    assert set(stored) <= {"theme", "ascii", "color_mode", "topology_mode", "sidebar_hidden", "active_tab",
                           "theme_migrated_101"}  # 1.0.1: the one-time HUDdy switch flag
    assert stored["sidebar_hidden"] is True and stored["ascii"] is True and stored["color_mode"] == "standard"
    assert stored["topology_mode"] == "text" and stored["active_tab"] == "tab-topology"
    assert "hunter2" not in path.read_text()
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    again = SSHushApp(state, demo=False)
    async with again.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        assert again.query_one("#sidebar").display is False
        assert again.query_one("#main-tabs").active == "tab-topology"
        assert again.query_one("#mesh-view").mode == "text"
    bad = json.dumps({"theme": "nope", "topology_mode": "3d", "active_tab": "tab-workflows", "sidebar_hidden": "yes",
                      "ascii": "1", "color_mode": "rainbow", "passphrase": "x"})
    for raw in ("{not json", bad):
        path.write_text(raw)
        loaded = Settings(path).load()
        assert loaded["theme"] == DEFAULT and loaded["topology_mode"] == "2d" and loaded["active_tab"] == "tab-inventory"
        assert loaded["sidebar_hidden"] is None and loaded["ascii"] is False and loaded["color_mode"] == "auto"
        legacy = SSHushApp(state, demo=False)
        async with legacy.run_test(size=(70, 24)) as pilot:
            await _settle(pilot)
            assert legacy.query_one("#main-tabs").active == "tab-inventory"
            assert legacy.query_one("#mesh-view").mode == "2d"
            assert legacy.query_one("#sidebar").display is True  # 1.1.4 (V3): stacked on Inventory
            assert legacy.query_one("#body").has_class("stacked")
    path.write_text("{}")
    demo = SSHushApp(tmp_path / "demo-state", demo=True)
    async with demo.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        await pilot.press("t")
        await _settle(pilot)
    assert json.loads((tmp_path / "demo-state" / "settings.json").read_text())["theme"] != DEFAULT
    assert json.loads(path.read_text()).get("theme", DEFAULT) == DEFAULT


@pytest.mark.asyncio
@pytest.mark.parametrize("env", ["1", None])
async def test_no_color_env_wins_over_saved_mode(tmp_path, monkeypatch, env):
    if env is None:
        monkeypatch.delenv("NO_COLOR", raising=False)
    else:
        monkeypatch.setenv("NO_COLOR", env)
    state = tmp_path / "state"
    state.mkdir(mode=0o700)
    Settings(state / "settings.json").save({"color_mode": "truecolor"})
    app = SSHushApp(state, demo=False)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        assert app.no_color is (env is not None)
        await pilot.press("6")
        await _settle(pilot)
        await pilot.click("#save-appearance")
        await _settle(pilot)
        assert app.no_color is (env is not None)


@pytest.mark.asyncio
async def test_startup_contacts_no_host_and_runs_no_stored_automation(tmp_path, monkeypatch):
    import socket
    import subprocess

    from sshush.backend import Backend

    state = tmp_path / "state"
    seed = Backend(state, demo=False)
    queued = seed.jobs.create_job(action="sync.apply", status="queued", payload={"action": "sync.apply"}, approval_id=None)
    calls: list[object] = []

    def refuse(*args, **kwargs):
        calls.append(args)
        raise AssertionError(f"startup contacted something: {args!r}")

    real_connect = socket.socket.connect

    def connect(sock, address):
        # The local Unix status socket of a leftover service is allowed; network sockets are not.
        if sock.family == socket.AF_UNIX:
            return real_connect(sock, address)
        return refuse(sock, address)

    monkeypatch.setattr(subprocess, "Popen", refuse)
    monkeypatch.setattr(socket.socket, "connect", connect)
    app = SSHushApp(state, demo=False)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        await pilot.pause(2.5)
        await pilot.press("5")
        await _settle(pilot)
        table = app.query_one("#job-table")
        assert all("sync" not in str(table.get_row_at(i)) for i in range(table.row_count))
        menus = " ".join(str(item.label) for menu in app.menus for item in menu.items())
        # 0.6 ships "Sync assignments" and LaunchAgent "Tasks" in the Mesh menu; opening the app still
        # runs none of them (asserted above). Deferred features stay out of the menus.
        for word in ("File sync", "Homebrew", "Metrics", "Workflow", "Schedule", "Trigger", "3D", "Service", "Keychain", "launchd"):
            assert word not in menus
    assert calls == []
    assert next(j for j in seed.jobs.list_jobs() if j["id"] == queued["id"])["status"] == "queued"


def _darwin_like_discovery() -> dict:
    """Simulated macOS 27 interface list (many utun/awdl/llw/bridge/anpi entries)."""
    names = ["lo0", "en0", "en1", "en2", "anpi0", "anpi1", "awdl0", "llw0", "bridge0", "ap1"]
    names += [f"utun{i}" for i in range(8)]
    prefixes = []
    for i, name in enumerate(names):
        prefixes.append({"interface": name, "cidr": "fe80::/64", "link_local": True, "address": f"fe80::{i + 1}"})
        if name.startswith("en") or name == "lo0":
            prefixes.append({"interface": name, "cidr": f"192.168.{80 + i}.0/24", "link_local": False,
                             "address": f"192.168.{80 + i}.214"})
    return {"ok": True, "source": "ifconfig (simulated macOS 27)", "prefixes": prefixes}


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(70, 24), (80, 24)])
async def test_long_darwin_discovery_keeps_actions_visible_and_close_clickable(tmp_path, size):
    app = SSHushApp(tmp_path / "state", demo=True)
    app.backend.discover = _darwin_like_discovery  # type: ignore[method-assign]
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        await _open_menu_by_mouse(pilot, "Network")
        await _choose_menu_item(pilot, "Discover interfaces")
        await _settle(pilot)
        screen = app.screen
        assert screen.__class__.__name__ == "DiscoverDialog"
        body = str(screen.query_one("#discover-body").render())
        assert body.count("\n") > 20  # longer than the space available
        scroll = screen.query_one("#discover-scroll")
        assert scroll.max_scroll_y > 0
        dialog = screen.query_one("#discover-dialog").region
        assert dialog.bottom <= app.size.height and dialog.right <= app.size.width
        for wid in ("#discover-enable", "#discover-close", "#discover-index", "#discover-confirm"):
            region = screen.query_one(wid).region
            assert region.height > 0 and region.y >= 0, wid
            assert region.bottom <= dialog.bottom and region.right <= dialog.right, (wid, region, dialog)
            assert screen.get_widget_at(region.x + 1, region.y + region.height // 2)[0] is screen.query_one(wid), wid
        scroll.scroll_end(animate=False)
        await _settle(pilot)
        assert screen.query_one("#discover-close").region.bottom <= dialog.bottom
        await pilot.click("#discover-close")
        await _settle(pilot)
        assert app.screen.__class__.__name__ == "Screen"
