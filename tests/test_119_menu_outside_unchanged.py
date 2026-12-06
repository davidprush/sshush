"""1.1.11: an open menu changes nothing farther than two cells from its box.

1.1.10 painted a full-width band from the menu bar down to the bottom of the open menu. At 120x40 and 160x45 that hid
the Hosts list, the top borders of both panes, the Inventory tabs and the selected host's details. The menu now
overlays only its own box, its shadow and a one-cell margin. These tests compare the composited screen (character and
colours and visible attributes of every cell, as the terminal shows them) with the screen rendered without the menu: every cell more
than two cells away from the box must be identical, for every menu, HUDdy and Slate, at 80x24, 120x40 and 160x45.
The open menu's own title in the menu bar is the one allowed change (it is shown as open). The theme drop-down on the
Settings tab (the other overlay) is held to the same rule around its own box, by characters only: opening it moves the
focus from the tab bar to the select, which restyles the tab bar (a focus colour, not an overlay).
"""

from __future__ import annotations

import io

import pytest
from rich.console import Console
from textual.geometry import Region

from sshush.backend import Backend
from sshush.ui.app import SSHushApp

SIZES = [(80, 24), (120, 40), (160, 45)]
THEMES = ["huddy", "slate"]
FAR = 2   # cells farther than this from the box (in either axis) must be identical to the render without the menu


async def _settle(pilot, n: int = 6) -> None:
    for _ in range(n):
        await pilot.pause()


def _key(ch: str, style) -> tuple:
    """What a terminal shows for one cell: the character, its colours and the attributes that are visible.

    A blank cell's foreground colour is not visible (nothing is drawn with it), so it is left out; the compositor adds a
    default foreground to the blank cells of a modal screen, which looks the same."""
    if style is None:
        return (ch, None, None, ())
    fg = style.color.name if style.color else None
    bg = style.bgcolor.name if style.bgcolor else None
    attrs = (style.bold, style.dim, style.italic, style.underline, style.reverse, style.strike)
    if ch == " " and not style.reverse:
        fg = None
        attrs = (False, False, False, style.underline, False, style.strike)
    return (ch, fg, bg, attrs)


def grab(app) -> list[list[tuple]]:
    """The composited screen as rows of cells (character, colours, visible attributes): what the terminal shows."""
    width, height = app.size
    console = Console(width=width, height=height, file=io.StringIO(), force_terminal=True, color_system="truecolor",
                      record=True, legacy_windows=False, safe_box=False)
    console.print(app.screen._compositor.render_update(full=True, screen_stack=app._background_screens))
    rows: list[list[tuple]] = [[]]
    for seg in console._record_buffer:
        if seg.control:
            continue
        for ch in seg.text:
            if ch == "\n":
                rows.append([])
            else:
                rows[-1].append(_key(ch, seg.style))
    return rows[:height]


def distance(x: int, y: int, box: Region) -> int:
    """How many cells the cell (x, y) lies outside the box, in the larger of the two axes (0 inside)."""
    dx = max(box.x - x, x - (box.right - 1), 0)
    dy = max(box.y - y, y - (box.bottom - 1), 0)
    return max(dx, dy)


def differences(before, after, box: Region, allowed=(), chars_only: bool = False) -> list[tuple[int, int]]:
    bad = []
    for y, (rb, ra) in enumerate(zip(before, after, strict=True)):
        assert len(rb) == len(ra), (y, len(rb), len(ra))
        for x, (cb, ca) in enumerate(zip(rb, ra, strict=True)):
            if chars_only:
                cb, ca = cb[0], ca[0]
            if distance(x, y, box) > FAR and cb != ca and (x, y) not in allowed:
                bad.append((x, y))
    return bad


def _app(tmp_path, theme: str, size) -> SSHushApp:
    state = tmp_path / f"state-{theme}-{size[0]}"
    Backend(state, demo=True).set_theme(theme)
    return SSHushApp(state, demo=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
async def test_every_menu_changes_nothing_outside_its_box(tmp_path, theme, size):
    app = _app(tmp_path, theme, size)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        base = grab(app)
        assert len(app.menus) == 7
        for index, menu in enumerate(app.menus):
            label = f"{theme} {size} {menu.title}"
            app.action_open_menu(index)
            await _settle(pilot)
            assert app.screen.__class__.__name__ == "MenuScreen", label
            box = app.screen.query_one("#dropdown").region
            a, b = app.screen.bar.spans[index]
            title = {(x, 0) for x in range(a, b)}   # the open menu's own title is shown as open
            now = grab(app)
            # guards: the menu really is open (its box shows, the screen changed) and the baseline is a real no-menu render
            # with workspace cells far from the box to compare (rows 1..height-1, full width), so a veil that blanks them is seen
            assert box.width >= 10 and box.height >= 3 and now != base, label
            far = [(x, y) for y in range(1, len(base)) for x in range(len(base[y]))
                   if distance(x, y, box) > FAR and base[y][x][0] != " "]
            assert len(far) >= 100, (label, "baseline has too little workspace to compare", len(far))
            bad = differences(base, now, box, title)
            assert not bad, (label, box, len(bad), bad[:6])
            await pilot.press("escape")
            await _settle(pilot, 4)
            assert grab(app) == base, label + ": closing the menu must restore the exact screen"


@pytest.mark.asyncio
@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
async def test_the_menu_keeps_the_workspace_visible(tmp_path, theme, size):
    """The defect in plain terms: the Hosts list, the pane borders and the Inventory tabs stay on screen."""
    app = _app(tmp_path, theme, size)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        base = grab(app)
        base_text = ["".join(cell[0] for cell in row) for row in base]
        for index, menu in enumerate(app.menus):
            app.action_open_menu(index)
            await _settle(pilot)
            box = app.screen.query_one("#dropdown").region
            now = ["".join(cell[0] for cell in row) for row in grab(app)]
            assert now != base_text, (theme, size, menu.title, "the menu is not open")
            # a whole screen row above the box is untouched except the menu bar, and the rows below the box margin too
            for y in range(2, size[1]):
                if y < box.y or y >= box.bottom + 2:
                    assert now[y] == base_text[y], (theme, size, menu.title, y)
            # on the rows beside the box, everything left and right of the margin is as before
            for y in range(box.y, min(size[1], box.bottom + 2)):
                assert now[y][:max(0, box.x - 1)] == base_text[y][:max(0, box.x - 1)], (theme, size, menu.title, y)
                assert now[y][box.right + 2:] == base_text[y][box.right + 2:], (theme, size, menu.title, y)
            await pilot.press("escape")
            await _settle(pilot, 4)


@pytest.mark.asyncio
@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
async def test_theme_dropdown_changes_nothing_outside_its_box(tmp_path, theme, size):
    app = _app(tmp_path, theme, size)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        app.action_show_tab("tab-settings")
        await _settle(pilot)
        select = app.query_one("#theme-select")
        for field in app.screen.query("Input"):
            field.cursor_blink = False
        await _settle(pilot, 2)
        base = grab(app)
        select.expanded = True
        await _settle(pilot)
        overlay = select.query_one("SelectOverlay")
        assert overlay.display
        box = overlay.region
        head = select.region
        union = Region.union(box, head)
        bad = differences(base, grab(app), union, chars_only=True)
        assert not bad, (theme, size, union, len(bad), bad[:6])
