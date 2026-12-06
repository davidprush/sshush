"""1.1.11: every dialog, HUDdy and Slate, at 80x24, 120x40 and 160x45.

Dialogs (unlike menus) are meant to sit on a fully opaque theme background, so the rule that mirrors the menu rule is:
the dialog panel lies wholly inside the screen, and every cell outside the panel is a blank cell on the theme
background (nothing of the workspace leaks around a dialog). No cell anywhere is pure white. Esc closes the dialog.
"""

from __future__ import annotations

import pytest
from textual.color import Color

from sshush.ui.app import SSHushApp
from tests.test_119_menu_outside_unchanged import SIZES, THEMES, _app, _settle, grab

DIALOGS = (
    "new_device", "edit_device", "remove_device", "theme_modal", "help", "topo_help", "discover_dialog",
    "mesh_screen", "sync_screen", "tasks_screen", "config_screen", "github_screen", "changes_screen",
    "policy_screen",
)


@pytest.mark.asyncio
@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
async def test_every_dialog_is_opaque_inside_the_screen_and_leaks_nothing(tmp_path, theme, size):
    app: SSHushApp = _app(tmp_path, theme, size)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        width, height = size
        bg = Color.parse(app.current_theme.background).hex.lower()
        for action in DIALOGS:
            label = f"{theme} {size} {action}"
            getattr(app, f"action_{action}")()
            await _settle(pilot, 8)
            assert app.screen.__class__.__name__ != "Screen", label
            assert app.screen.styles.background.a == 1, label
            panel = app.screen.query_one(".dialog").region
            assert panel.area > 0, label
            assert panel.x >= 0 and panel.y >= 0 and panel.right <= width and panel.bottom <= height, (label, panel)
            rows = grab(app)
            assert len(rows) == height and all(len(r) == width for r in rows), label
            for y, row in enumerate(rows):
                for x, cell in enumerate(row):
                    ch, fg, cell_bg, _attrs = cell
                    if "#ffffff" in (str(fg).lower(), str(cell_bg).lower()):
                        raise AssertionError((label, "pure white cell", x, y))
                    if panel.x <= x < panel.right and panel.y <= y < panel.bottom:
                        continue
                    assert ch == " " and str(cell_bg).lower() == bg, (label, x, y, cell)
            await pilot.press("escape")
            await _settle(pilot, 6)
            assert len(app.screen_stack) == 1, label
