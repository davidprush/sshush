"""SSHush 0.7.0: Dirlume 1.7.3 restyle checks.

* snapshots (pytest-textual-snapshot) of every main-screen tab, every menu and every dialog;
* a border-fit check: every rounded box (panes, dialogs, buttons, menus) has its four corners exactly
  where its region says, so no bordered row is wider or narrower than its border;
* mapping parity: every 0.6.0 menu action, shortcut and main-screen button is still reachable;
* every menu item run by keyboard and by mouse, every shortcut pressed.

Synthetic demo state only; nothing here touches the network or ~/.ssh.
"""

from __future__ import annotations

import itertools
import uuid
from pathlib import Path

import pytest
from textual.widgets import Button, Input, OptionList

from sshush import backend as backend_module
from sshush.discover import Discovery, Prefix
from sshush.ui import app as app_module
from sshush.ui.app import SSHushApp
from sshush.ui.menubar import MenuBar, MenuScreen

# Pinned host-interface list matching the existing discover_dialog snapshot.
# discover_host() returns interfaces in OS/ifconfig order, which changed after
# a reboot (en5 moved earlier). Do not refresh the golden; stub the list.
_SNAPSHOT_DISCOVERY = Discovery(
    source="darwin-ifconfig",
    prefixes=(
        Prefix("lo0", "127.0.0.0/8", False, "127.0.0.1"),
        Prefix("lo0", "::1/128", False, "::1"),
        Prefix("lo0", "fe80::/64", True, "fe80::1"),
        Prefix("utun0", "fe80::/64", True, "fe80::2"),
        Prefix("llw0", "fe80::/64", True, "fe80::3"),
        Prefix("utun1", "fe80::/64", True, "fe80::4"),
        Prefix("utun2", "fe80::/64", True, "fe80::5"),
        Prefix("utun3", "fe80::/64", True, "fe80::6"),
        Prefix("utun4", "fe80::/64", True, "fe80::7"),
        Prefix("en5", "fe80::/64", True, "fe80::8"),
        Prefix("en5", "fd15:1fdf:5327:4d46::/64", False, "fd15:1fdf:5327:4d46::1"),
        Prefix("en5", "192.168.86.0/24", False, "192.168.86.1"),
    ),
)

TABS = ("tab-inventory", "tab-topology", "tab-enroll", "tab-keys", "tab-jobs", "tab-settings")
DIALOG_ACTIONS = (
    "new_device", "edit_device", "remove_device", "theme_modal", "help", "topo_help", "discover_dialog",
    "mesh_screen", "sync_screen", "tasks_screen", "config_screen", "github_screen", "changes_screen",
    "policy_screen",
)

# ---- the 0.6.0 surface (from sshush 0.6.0 ui/app.py, HEAD 6d9ad00) --------------------------------
V060_MENU_ACTIONS = {
    "refresh", "quit", "new_device", "edit_device", "remove_device",
    *(f"show_tab('{tab}')" for tab in TABS), "topo_mode('2d')", "topo_mode('text')", "next_theme",
    "theme_modal", "discover_dialog", "policy_screen", "directed_check", "mesh_screen", "sync_screen",
    "tasks_screen", "config_screen", "github_screen", "changes_screen", "help", "topo_help", "about",
}
V060_BINDINGS = {
    "f10": "open_menu(0)", "q": "quit", "n": "new_device", "e": "edit_device", "x": "remove_device",
    "t": "next_theme", "T": "theme_modal", "b": "toggle_sidebar", "r": "refresh", "question_mark": "help",
    **{str(n): f"show_tab('{tab}')" for n, tab in enumerate(TABS, start=1)},
    "m": "mesh_screen", "s": "sync_screen", "l": "tasks_screen", "c": "config_screen", "g": "github_screen",
    "u": "changes_screen", "p": "policy_screen",
}
V060_BUTTONS = {
    "tab-topology": ("check-preview", "check-run", "check-cancel"),
    "tab-enroll": ("fp-commit", "enroll-preview", "approve-enroll"),
    "tab-keys": ("key-generate", "key-generate-open", "local-key-preview"),
    "tab-jobs": ("job-refresh", "job-cancel"),
    "tab-settings": ("save-appearance", "theme-open"),
}
V060_MENUS_ALT = {"f": "File", "e": "Edit", "v": "View", "k": "Network", "m": "Mesh", "h": "Help"}

@pytest.fixture
def stable(monkeypatch, tmp_path):
    """Deterministic ids and clock, so snapshots do not change from run to run.

    1.1.10: the state lives in this test's own tmp_path (it was one fixed /tmp folder, which parallel snapshot runs
    shared and deleted under each other). A demo state shows as "demo", so the path never reaches a snapshot."""
    counter = itertools.count(1)
    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID(int=next(counter)))

    class _Clock:
        @staticmethod
        def strftime(_fmt: str) -> str:
            return "00:00:00"

    monkeypatch.setattr(app_module, "time", _Clock)
    monkeypatch.setattr(backend_module, "discover_host", lambda: _SNAPSHOT_DISCOVERY)
    state = tmp_path / "snapshots" / "state"
    state.parent.mkdir(parents=True)
    # The Mesh and Config dialogs print paths under the state folder. The pictures were taken with the state at one
    # fixed folder, so show that text whatever this test's own folder is (display only; nothing is written there).
    from sshush.mesh import appconfig, meshplan

    shown = "/tmp/sshush-070-snapshots/state"

    def _as_shown(fn):
        return lambda *a, **k: Path(str(fn(*a, **k)).replace(str(state), shown))

    monkeypatch.setattr(meshplan, "fragment_path", _as_shown(meshplan.fragment_path))
    monkeypatch.setattr(appconfig, "export_dir", _as_shown(appconfig.export_dir))
    yield state


async def _settle(pilot, n: int = 3) -> None:
    for _ in range(n):
        await pilot.pause()


# ---- snapshots ----------------------------------------------------------------------------------
@pytest.mark.parametrize("tab", TABS)
def test_snapshot_main_tabs(snap_compare, stable, tab, monkeypatch):
    # 1.1.5: the Jobs tab line is rewritten when the background service poll lands, which depends on machine load; the
    # picture is taken before any poll (the 1.1.4 snapshot), so it is the same on a fast and a slow machine
    async def _no_poll(self):
        return None

    monkeypatch.setattr(SSHushApp, "_poll_service", _no_poll)

    async def before(pilot):
        await _settle(pilot)
        pilot.app.action_show_tab(tab)
        await _settle(pilot)

    assert snap_compare(SSHushApp(stable, demo=True), terminal_size=(120, 40), run_before=before)


def test_snapshot_main_80x24(snap_compare, stable):
    async def before(pilot):
        await _settle(pilot)

    assert snap_compare(SSHushApp(stable, demo=True), terminal_size=(80, 24), run_before=before)


@pytest.mark.parametrize("index", range(7))
def test_snapshot_menus(snap_compare, stable, index):
    async def before(pilot):
        await _settle(pilot)
        pilot.app.action_open_menu(index)
        await _settle(pilot)

    assert snap_compare(SSHushApp(stable, demo=True), terminal_size=(120, 40), run_before=before)


# TasksScreen shows live LaunchAgent state of the machine, so its picture is not stable across runs.
@pytest.mark.parametrize("action", [a for a in DIALOG_ACTIONS if a != "tasks_screen"])
def test_snapshot_dialogs(snap_compare, stable, action):
    async def before(pilot):
        await _settle(pilot)
        getattr(pilot.app, f"action_{action}")()
        await _settle(pilot, 4)
        # 1.1.5: pin every text cursor on (no blink phase), so a slow machine cannot catch it in the off half of the blink
        for field in pilot.app.screen.query(Input):
            field.cursor_blink = False
        await _settle(pilot, 2)

    assert snap_compare(SSHushApp(stable, demo=True), terminal_size=(120, 40), run_before=before)


def test_snapshot_theme_dropdown(snap_compare, stable):
    async def before(pilot):
        await _settle(pilot)
        pilot.app.action_show_tab("tab-settings")
        await _settle(pilot)
        pilot.app.query_one("#theme-select").expanded = True
        await _settle(pilot)

    assert snap_compare(SSHushApp(stable, demo=True), terminal_size=(120, 40), run_before=before)


# ---- border fit ---------------------------------------------------------------------------------
CORNERS = ("╭", "╮", "╰", "╯")


def _screen_text(app) -> list[str]:
    strips = app.screen._compositor.render_strips()
    return ["".join(segment.text for segment in strip) for strip in strips]


def _check_borders(app) -> int:
    """Every visible round border has its corners exactly at its region's corners; returns boxes checked."""
    screen = app.screen
    lines = _screen_text(app)
    width, height = app.size
    assert all(len(line) == width for line in lines), "a row is wider or narrower than the screen"
    checked = 0
    for widget in screen.query("*"):
        if not widget.display or widget.styles.border_top[0] != "round":
            continue
        region = widget.region
        if region.width < 2 or region.height < 2:
            continue
        corners = (
            (region.x, region.y), (region.right - 1, region.y),
            (region.x, region.bottom - 1), (region.right - 1, region.bottom - 1),
        )
        for glyph, (x, y) in zip(CORNERS, corners, strict=True):
            if not (0 <= x < width and 0 <= y < height):
                continue
            try:
                top, _ = screen.get_widget_at(x, y)
            except Exception:  # noqa: BLE001 - nothing there (clipped by a scroll view)
                continue
            if top is not widget:
                continue  # covered by an overlay or clipped by a scrolling parent
            assert lines[y][x] == glyph, (widget, glyph, x, y, lines[y])
        checked += 1
    return checked


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(80, 24), (120, 40), (200, 50)])
async def test_every_bordered_row_fits_its_border(tmp_path, size):
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        total = 0
        for tab in TABS:
            app.action_show_tab(tab)
            await _settle(pilot)
            total += _check_borders(app)
        for index in range(len(app.menus)):
            app.action_open_menu(index)
            await _settle(pilot)
            assert isinstance(app.screen, MenuScreen)
            total += _check_borders(app)
            await pilot.press("escape")
            await _settle(pilot)
        for action in DIALOG_ACTIONS:
            getattr(app, f"action_{action}")()
            await _settle(pilot, 4)
            assert len(app.screen_stack) == 2, action
            total += _check_borders(app)
            await pilot.press("escape")
            await _settle(pilot)
            assert len(app.screen_stack) == 1, action
        assert total > 20  # short screens (80x24) use frameless one-row buttons


@pytest.mark.asyncio
async def test_overlays_are_see_through(tmp_path):
    """Menus stay transparent around the box; 1.1.6 dialogs use a fully opaque $background."""
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        base = _screen_text(app)
        for opener in [lambda: app.action_open_menu(0), *[(lambda a=a: getattr(app, f"action_{a}")()) for a in DIALOG_ACTIONS]]:
            opener()
            await _settle(pilot, 4)
            alpha = app.screen.styles.background.a
            if app.screen.__class__.__name__ == "MenuScreen":
                assert alpha == 0, app.screen
                now = _screen_text(app)
                # the status bar rows (bottom two) stay visible under a transparent menu
                assert now[-1] == base[-1] and now[-2] == base[-2]
            else:
                # 1.1.6: SSHushModal beats Textual's ModalScreen 60% default
                assert alpha == 1, (app.screen, alpha)
            await pilot.press("escape")
            await _settle(pilot)


@pytest.mark.asyncio
async def test_buttons_are_compact_rounded_and_not_bold(tmp_path):
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        for tab in TABS:
            app.action_show_tab(tab)
            await _settle(pilot)
            for button in app.screen.query(Button):
                if not button.display or button.region.height == 0:
                    continue
                assert button.styles.border_top[0] == "round", button
                assert button.region.height == 3, button  # border + one label row + border, no blank rows
                assert button.region.width == len(str(button.label)) + 4, button  # 1 cell padding each side
                assert not button.styles.text_style.bold, button
                assert any(button.has_class(f"btn-{role}") for role in ("primary", "neutral", "dismiss", "danger"))


# ---- mapping parity -----------------------------------------------------------------------------
def _menu_actions(app) -> set[str]:
    return {item.action for menu in app.menus for item in menu.items() if not item.is_separator}


@pytest.mark.asyncio
async def test_every_060_action_is_reachable(tmp_path):
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        actions = _menu_actions(app)
        missing = V060_MENU_ACTIONS - actions
        assert not missing, missing
        bindings = {binding.key: binding.action for binding in app.BINDINGS}
        for key, action in V060_BINDINGS.items():
            assert bindings.get(key) == action, (key, action)
        for menu_hotkey, title in V060_MENUS_ALT.items():
            assert any(menu.title == title and menu.hotkey == menu_hotkey for menu in app.menus), title
        for tab, buttons in V060_BUTTONS.items():
            assert f"show_tab('{tab}')" in actions
            for ident in buttons:
                assert isinstance(app.query_one(f"#{ident}"), Button), ident
        # every theme can be chosen from the Themes menu (Dirlume) and from the Settings dropdown (0.6.0)
        from sshush.themes import PALETTES

        assert {f"set_theme('{p.id}')" for p in PALETTES} <= actions
        assert len(app.query_one("#theme-select")._options) == len(PALETTES)
        # every menu action names a real handler (no stubs)
        for action in actions:
            name = action.split("(")[0]
            assert name in {"show_tab", "topo_mode", "set_theme"} or hasattr(app, f"action_{name}"), action


# ---- every menu item by keyboard and by mouse, every shortcut -----------------------------------
def _navigable(items) -> list[int]:
    return [n for n, item in enumerate(items) if not item.is_separator]


@pytest.mark.timeout(360)
@pytest.mark.asyncio
async def test_every_menu_item_by_keyboard_and_mouse(tmp_path):
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(140, 50)) as pilot:
        await _settle(pilot)
        ran: list[str] = []
        app.run_menu_action = ran.append  # type: ignore[method-assign]
        expected: list[str] = []
        for index in range(len(app.menus)):
            from sshush.ui.menubar import tidy_separators

            items = tidy_separators(app.menus[index].items())
            for n in _navigable(items):
                item = items[n]
                if item.enabled is not None and not item.enabled():
                    continue
                # keyboard: F10, right to the menu, down to the item, Enter
                await pilot.press("f10")
                await _settle(pilot, 2)
                for _ in range(index):
                    await pilot.press("right")
                    await _settle(pilot, 2)
                screen = app.screen
                assert isinstance(screen, MenuScreen) and screen.index == index
                listing = screen.query_one(OptionList)
                target = _navigable(items).index(n)  # OptionList indices skip separators
                for _ in range(len(items) + 1):
                    if listing.highlighted == target:
                        break
                    await pilot.press("down")
                    await pilot.pause()
                assert listing.highlighted == target, (index, item.label)
                await pilot.press("enter")
                await _settle(pilot, 2)
                expected.append(item.action)
                assert ran[-1] == item.action, (item.label, ran[-3:])
                # mouse: click the title, then the item row
                bar = app.query_one(MenuBar)
                await pilot.click(MenuBar, offset=(bar.spans[index][0] + 1, 0))
                await _settle(pilot, 2)
                assert isinstance(app.screen, MenuScreen) and app.screen.index == index
                await pilot.click("#menu-list", offset=(3, n))
                await _settle(pilot, 2)
                expected.append(item.action)
                assert ran[-1] == item.action, (item.label, ran[-3:])
        assert ran == expected
        assert len(ran) >= 2 * 45


@pytest.mark.asyncio
async def test_every_shortcut_by_keyboard_and_tabs_by_mouse(tmp_path):
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        calls: list[tuple[str, tuple]] = []
        for binding in app.BINDINGS:
            name = binding.action.split("(")[0]
            if name == "open_menu":
                continue

            def record(*args, _name=name):
                calls.append((_name, args))

            setattr(app, f"action_{name}", record)
        for binding in app.BINDINGS:
            name = binding.action.split("(")[0]
            if name == "open_menu":
                continue
            before = len(calls)
            await pilot.press(binding.key)
            await _settle(pilot, 2)
            assert len(calls) == before + 1 and calls[-1][0] == name, (binding.key, calls[-2:])
        # F10 opens the first menu; alt+letter opens each menu
        await pilot.press("f10")
        await _settle(pilot, 2)
        assert isinstance(app.screen, MenuScreen) and app.screen.index == 0
        await pilot.press("escape")
        await _settle(pilot, 2)
        for index, menu in enumerate(app.menus):
            await pilot.press(f"alt+{menu.hotkey}")
            await _settle(pilot, 2)
            assert isinstance(app.screen, MenuScreen) and app.screen.index == index, menu.title
            await pilot.press("escape")
            await _settle(pilot, 2)
    real = SSHushApp(tmp_path / "state2", demo=True)
    async with real.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        for tab in TABS:
            await pilot.click(f"#--content-tab-{tab}")
            await _settle(pilot, 2)
            assert real.query_one("#main-tabs").active == tab
        # the Dirlume activity toggle (A) hides and shows the activity lines; the status bar stays
        assert not real.query_one("#activity").has_class("hidden")  # 40 rows: shown by default
        await pilot.press("A")
        await _settle(pilot)
        assert real.query_one("#activity").has_class("hidden") and real.query_one("#hud").display
        await pilot.press("A")
        await _settle(pilot)
        assert not real.query_one("#activity").has_class("hidden")
