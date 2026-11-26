"""Action buttons stay as wide as their labels.

0.5.0rc1 set `.stack-fields .buttons > * { width: 100% }` once the tab strip
was under 78 columns. At 70x24 that made "Generate protected key" (22 cells of
text) a 66-cell bar. These checks fail on that rule and pass when width stays auto.
"""

from __future__ import annotations

import pytest
from textual.widgets import Button

from sshush.ui.app import SSHushApp

PANES = ("tab-topology", "tab-enroll", "tab-keys", "tab-jobs", "tab-settings")


def _visible_buttons(app):
    found = []
    for button in app.screen.query(Button):
        if button.display and button.size.width > 0 and button.region.height > 0:
            found.append(button)
    return found


def _assert_content_sized(app) -> None:
    width = app.size.width
    for button in _visible_buttons(app):
        label = str(button.label)
        # Padding is one cell on each side. A pane-wide bar is far above this.
        assert button.size.width <= len(label) + 6, (button.id, label, button.size.width, width)
        assert button.region.x >= 0
        assert button.region.x + button.region.width <= width, (button.id, button.region, width)
        assert str(button.styles.width) == "auto"


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(120, 40), (100, 30), (80, 24)])
async def test_action_buttons_match_their_labels(tmp_path, size):
    app = SSHushApp(tmp_path / f"s{size[0]}", demo=True)
    async with app.run_test(size=size) as pilot:
        await pilot.pause()
        tabs = pilot.app.query_one("#main-tabs")
        assert tabs.region.x + tabs.region.width <= size[0]
        for tab_id in PANES:
            pilot.app.action_show_tab(tab_id)
            await pilot.pause()
            _assert_content_sized(pilot.app)
        # Sidebar forced shown, including the narrow case that used to overflow.
        pilot.app._sidebar_choice = False
        pilot.app._apply_sidebar(size[0])
        pilot.app._fit_rows()
        await pilot.pause()
        assert pilot.app.query_one("#sidebar").display is True
        for tab_id in PANES:
            pilot.app.action_show_tab(tab_id)
            await pilot.pause()
            pilot.app._fit_rows()
            await pilot.pause()
            _assert_content_sized(pilot.app)
        pilot.app.action_show_tab("tab-keys")
        await pilot.pause()
        generate = pilot.app.query_one("#key-generate", Button)
        before = generate.size.width
        generate.focus()
        await pilot.pause()
        assert generate.size.width == before
        # 0.7.0: Dirlume 1.7.2 compact rounded button (role colour), not the borderless Textual compact form.
        assert not generate.has_class("-textual-compact") and generate.has_class("btn-primary")
        pilot.app.action_show_tab("tab-topology")
        await pilot.pause()
        disabled = pilot.app.query_one("#check-run", Button)
        assert disabled.disabled
        assert disabled.size.width <= len(str(disabled.label)) + 6
        pilot.app.action_discover_dialog()
        await pilot.pause()
        _assert_content_sized(pilot.app)
        await pilot.press("escape")
        await pilot.pause()
        pilot.app.action_new_device()
        await pilot.pause()
        save = pilot.app.screen.query_one("#dev-save", Button)
        assert save.size.width <= len("Save") + 6
        assert save.size.width < 20


@pytest.mark.asyncio
async def test_narrow_key_buttons_are_not_pane_wide(tmp_path):
    """The 0.5.0rc1 rule made this button 66 cells wide in a 70-column terminal."""
    app = SSHushApp(tmp_path / "narrow", demo=True)
    async with app.run_test(size=(70, 24)) as pilot:
        await pilot.pause()
        pilot.app.action_show_tab("tab-keys")
        await pilot.pause()
        button = pilot.app.query_one("#key-generate", Button)
        assert str(button.styles.width) == "auto"
        assert button.size.width <= len("Generate protected key") + 6
        assert button.size.width < 40
        opened = pilot.app.query_one("#key-generate-open", Button)
        assert opened.size.width <= len("Generate without a passphrase") + 6
        assert opened.region.x + opened.region.width <= 70
