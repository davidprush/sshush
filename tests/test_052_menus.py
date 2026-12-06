"""0.5.2: every menubar item and every shortcut, driven by mouse AND keyboard, asserting the real effect.

Root cause found: App.run_menu_action called action methods directly. Async actions
(the inherited App.action_quit and action_refresh) returned a coroutine that was never
awaited, so File > Quit and File > Refresh did nothing.
"""

from __future__ import annotations

import pytest
from textual.widgets import OptionList

from sshush.ui.app import SSHushApp
from sshush.ui.dlayout import state_label
from sshush.ui.menubar import MenuBar
from tests.test_rc3_acceptance import _settle
from tests.test_rc7_fresh_state import fresh  # noqa: F401


def _items(app):
    out = []
    for mi, menu in enumerate(app.menus):
        for ii, item in enumerate(menu.items()):
            if not item.is_separator:
                out.append((mi, ii, menu.title, item.label, item.action, item.key))
    return out


def _seed(app):
    app.backend.add_device(
        display="lab", origin_value="remote", user="alice",
        endpoints=[{"host": "192.0.2.20", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )


async def _open_by_keyboard(pilot, mi, ii):
    await pilot.press("f10")
    await _settle(pilot)
    for _ in range(mi):
        await pilot.press("right")
        await _settle(pilot)
    listing = pilot.app.screen.query_one("#menu-list", OptionList)
    target = next(i for i in range(listing.option_count) if listing.get_option_at_index(i).id == f"m{ii}")
    for _ in range(40):
        if listing.highlighted == target:
            break
        await pilot.press("down")
        await pilot.pause()
    assert listing.highlighted == target
    await pilot.press("enter")


async def _open_by_mouse(pilot, mi, ii):
    bar = pilot.app.query_one(MenuBar)
    start, _end = bar.spans[mi]
    await pilot.click(MenuBar, offset=(start + 1, 0))
    await _settle(pilot)
    await pilot.click("#menu-list", offset=(3, ii))


TAB = {
    "show_tab('tab-inventory')": "tab-inventory", "show_tab('tab-topology')": "tab-topology",
    "show_tab('tab-enroll')": "tab-enroll", "show_tab('tab-keys')": "tab-keys",
    "show_tab('tab-jobs')": "tab-jobs", "show_tab('tab-settings')": "tab-settings",
    "about": "tab-settings", "directed_check": "tab-topology",
}
DIALOG = {
    "new_device": "DeviceForm", "edit_device": "DeviceForm", "remove_device": "RemoveDevice",
    "theme_modal": "ThemeModal", "help": "HelpModal", "topo_help": "TopologyHelp",
    "discover_dialog": "DiscoverDialog",
    "mesh_screen": "MeshScreen", "sync_screen": "SyncScreen", "tasks_screen": "TasksScreen",
    "config_screen": "ConfigScreen", "github_screen": "GitHubScreen", "changes_screen": "ChangesScreen", "policy_screen": "PolicyScreen",
}


def _cases():
    import tempfile
    from pathlib import Path

    app = SSHushApp(Path(tempfile.mkdtemp()) / "s", demo=False)
    return [pytest.param(*row, id=f"{row[2]}>{row[3]}") for row in _items(app)]


@pytest.mark.asyncio
@pytest.mark.parametrize("how", ["keyboard", "mouse"])
@pytest.mark.parametrize("mi,ii,menu,label,action,key", _cases())
async def test_every_menu_item_has_its_effect(fresh, how, mi, ii, menu, label, action, key):  # noqa: F811
    app = SSHushApp(fresh, demo=False)
    _seed(app)
    refreshed = []
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        app.selected_device_id = app.backend.inventory.list_devices()[0]["id"]
        if action == "topo_mode('2d')":
            app.action_topo_mode("text")
        if action == "show_tab('tab-inventory')":
            app.action_show_tab("tab-jobs")
        original_refresh = app.refresh_all

        async def counting():
            refreshed.append(1)
            await original_refresh()

        app.refresh_all = counting  # type: ignore[method-assign]
        theme = app.theme
        sidebar_shown = app.query_one("#sidebar").display
        activity_hidden = app.query_one("#activity").has_class("hidden")
        await _settle(pilot)
        await (_open_by_keyboard if how == "keyboard" else _open_by_mouse)(pilot, mi, ii)
        for _ in range(6):
            await _settle(pilot)
        name = type(app.screen).__name__
        if action == "quit":
            assert app._exit_renderables is not None or not app.is_running or app.return_code is not None
            assert app.return_code == 0, "File > Quit did not exit"
            return
        assert name != "MenuScreen", f"{label}: menu stayed open"
        if action == "refresh":
            assert refreshed, "Refresh did nothing"
        elif action in TAB:
            assert app.query_one("#main-tabs").active == TAB[action]
            if action == "directed_check":
                assert app.focused is app.query_one("#check-preview")
        elif action.startswith("topo_mode("):
            assert app._mesh_mode() == action.split("'")[1]
        elif action == "next_theme":
            assert app.theme != theme
        elif action in DIALOG:
            assert name == DIALOG[action], f"{label} opened {name}"
            await pilot.press("escape")
            await _settle(pilot)
            assert type(app.screen).__name__ == "Screen", f"{label} dialog did not close with Esc"
        # 0.7.0 (Dirlume layout): View > Hosts pane / Activity panel and the Themes menu.
        elif action == "toggle_sidebar":
            assert app.query_one("#sidebar").display != sidebar_shown
        elif action == "toggle_activity":
            assert app.query_one("#activity").has_class("hidden") != activity_hidden
        elif action.startswith("set_theme("):
            assert app.theme == action.split("'")[1]
            assert app.query_one("#theme-select").value == app.theme
        else:
            pytest.fail(f"untested menu action {action!r}: add an expected effect")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "key,check",
    [("1", "tab-inventory"), ("2", "tab-topology"), ("3", "tab-enroll"), ("4", "tab-keys"),
     ("5", "tab-jobs"), ("6", "tab-settings"), ("n", "DeviceForm"), ("e", "DeviceForm"), ("x", "RemoveDevice"),
     ("T", "ThemeModal"), ("question_mark", "HelpModal"), ("t", "theme"), ("b", "sidebar"), ("r", "refresh"),
     ("m", "MeshScreen"), ("s", "SyncScreen"), ("l", "TasksScreen"), ("c", "ConfigScreen"),
     ("g", "GitHubScreen"), ("u", "ChangesScreen"), ("q", "quit")],
)
async def test_every_shortcut(fresh, key, check):  # noqa: F811
    app = SSHushApp(fresh, demo=False)
    _seed(app)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        app.selected_device_id = app.backend.inventory.list_devices()[0]["id"]
        if key == "1":
            app.action_show_tab("tab-jobs")
        app.set_focus(None)
        theme, sidebar = app.theme, app.query_one("#sidebar").display
        calls = []
        orig = app.refresh_all

        async def counting():
            calls.append(1)
            await orig()

        app.refresh_all = counting  # type: ignore[method-assign]
        await _settle(pilot)
        await pilot.press(key)
        for _ in range(4):
            await _settle(pilot)
        if check == "quit":
            assert app.return_code == 0
        elif check.startswith("tab-"):
            assert app.query_one("#main-tabs").active == check
        elif check == "theme":
            assert app.theme != theme
        elif check == "sidebar":
            assert app.query_one("#sidebar").display != sidebar
        elif check == "refresh":
            assert calls
        else:
            assert type(app.screen).__name__ == check
            await pilot.press("escape")
            await _settle(pilot)
            assert type(app.screen).__name__ == "Screen"


def test_menu_has_no_dead_items(tmp_path):
    app = SSHushApp(tmp_path / "s", demo=False)
    for _mi, _ii, menu, label, action, _key in _items(app):
        assert action, f"{menu} > {label} has no action"
        base = action.split("(")[0]
        assert callable(getattr(app, f"action_{base}", None)), f"{menu} > {label}: no action_{base}"


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(80, 24), (70, 24)])
async def test_about_text_is_production(fresh, size):  # noqa: F811
    from textual.widgets import Static

    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        app.action_about()
        await _settle(pilot)
        assert app.query_one("#main-tabs").active == "tab-settings"
        about = str(app.query_one("#about-stages", Static).render())
        # 1.1.6: Settings uses the same friendly state_label as the status bar, never a raw temp path
        assert f"SSHush {__import__('sshush').__version__}" in about
        assert f"State: {state_label(app.backend.paths.root, demo=bool(app.backend.demo))}" in about
        assert "Respects NO_COLOR." in about and "github.com/davidprush/sshush" in about
        for gone in ("core release", "Manual-optional", "agent team", "LLM", "not in this release"):
            assert gone not in about
