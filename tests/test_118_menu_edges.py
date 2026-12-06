"""1.1.10: menus sit on a solid band and never cut text mid-word.

At 80x24 the 1.1.9 View menu overlapped the host list and cut words at its edge ("addre╰─────╯ rusted pin=-"), and
at 120x40 a menu cut mid-word into the right pane. Every row the drop-down box covers, plus its shadow row, is now
painted opaque across the full width, with a one-cell shadow column right of the box. These tests read the final
composited picture (the app screen below plus the menu screen), every menu, 80x24 and 120x40, HUDdy and Slate.

1.1.11: the full-width band hid the Hosts list, the pane borders and the tabs at 120x40 and 160x45, so the patch is now
only the box, its shadow and a one-cell margin (`MenuVeil`). The geometry and cell checks below follow that patch; the
no-text-touches-the-border checks are unchanged. `test_119_menu_outside_unchanged.py` proves that everything more than
two cells from the box is identical to the render without the menu.
"""

from __future__ import annotations

import io

import pytest
from rich.console import Console
from textual.color import Color

from sshush.backend import Backend
from sshush.ui.app import SSHushApp
from sshush.ui.menubar import MenuVeil, shadow_colour

SIZES = [(80, 24), (120, 40), (160, 45)]
THEMES = ["huddy", "slate"]


async def _settle(pilot, n: int = 6) -> None:
    for _ in range(n):
        await pilot.pause()


def cells(app) -> list[list[tuple[str, str | None]]]:
    """The composited screen as rows of (character, background hex), exactly what the terminal shows."""
    width, height = app.size
    console = Console(width=width, height=height, file=io.StringIO(), force_terminal=True, color_system="truecolor",
                      record=True, legacy_windows=False, safe_box=False)
    console.print(app.screen._compositor.render_update(full=True, screen_stack=app._background_screens))
    rows: list[list[tuple[str, str | None]]] = [[]]
    for seg in console._record_buffer:
        if seg.control:
            continue
        bg = seg.style.bgcolor.get_truecolor().hex.lower() if seg.style and seg.style.bgcolor else None
        for ch in seg.text:
            if ch == "\n":
                rows.append([])
            else:
                rows[-1].append((ch, bg))
    return [r for r in rows[:height]]


def _text(row: list[tuple[str, str | None]]) -> str:
    return "".join(ch for ch, _ in row)


def _app(tmp_path, theme: str, size) -> SSHushApp:
    state = tmp_path / f"state-{theme}-{size[0]}"
    Backend(state, demo=True).set_theme(theme)
    return SSHushApp(state, demo=True)


@pytest.mark.asyncio
@pytest.mark.parametrize("theme", THEMES)
@pytest.mark.parametrize("size", SIZES, ids=lambda s: f"{s[0]}x{s[1]}")
async def test_no_partial_word_at_any_menu_edge(tmp_path, theme, size):
    app = _app(tmp_path, theme, size)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        width, height = size
        assert len(app.menus) == 7
        for index, menu in enumerate(app.menus):
            app.action_open_menu(index)
            await _settle(pilot)
            screen = app.screen
            assert screen.__class__.__name__ == "MenuScreen", menu.title
            box = screen.query_one("#dropdown").region
            veil = screen.query_one(MenuVeil)
            bg = Color.parse(app.current_theme.background).hex.lower()
            shade = Color.parse(shadow_colour(app.current_theme.background)).hex.lower()
            assert veil.styles.background.a == 1, (menu.title, veil.styles.background)
            band = range(box.y, min(height, box.bottom + 2))   # box rows, the shadow row and one margin row
            left, right = max(0, box.x - 1), min(width, box.right + 2)   # one margin cell left, shadow + one margin cell right
            assert (veil.region.x, veil.region.y) == (left, box.y), (menu.title, veil.region, box)
            assert veil.region.right == right and veil.region.bottom == band.stop, (menu.title, veil.region, box)
            assert veil.region.width < width or box.width + 3 >= width, (menu.title, "the patch is not the full width")
            rows = cells(app)
            label = f"{theme} {size} {menu.title}"
            for y in band:
                row = rows[y]
                assert len(row) == width, (label, y, len(row))
                # the cells right next to the border (left and right) are blank: no underlying text touches the box
                if box.x > 0 and y < box.bottom:
                    assert row[box.x - 1][0] == " ", (label, y, _text(row))
                if box.right < width:
                    assert row[box.right][0] == " ", (label, y, _text(row))
                for x in range(left, right):
                    ch, cell_bg = row[x]
                    inside = box.x <= x < box.right and y < box.bottom
                    if inside:
                        continue
                    # in the patch, outside the box: nothing from the screen below, only the solid margin or shadow
                    assert ch == " ", (label, y, x, _text(row))
                    assert cell_bg in (bg, shade), (label, y, x, cell_bg, bg, shade)
            # the shadow: one column right of the box and one row under it, drawn in the shadow colour
            if box.right < width:
                assert all(rows[y][box.right][1] == shade for y in range(box.y + 1, min(height, box.bottom + 1))), label
            if box.bottom < height:
                assert all(rows[box.bottom][x][1] == shade for x in range(box.x + 1, min(width, box.right + 1))), label
            # the box itself is opaque surface with its border, and the menu bar row stays visible above it
            assert _text(rows[box.y])[box.x] == "╭" and _text(rows[box.bottom - 1])[box.x] == "╰", label
            assert menu.title in _text(rows[0]), label
            await pilot.press("escape")
            await _settle(pilot, 4)
            assert app.screen.__class__.__name__ == "Screen", label


@pytest.mark.asyncio
@pytest.mark.parametrize("theme", THEMES)
async def test_rows_below_the_patch_still_show_the_app(tmp_path, theme):
    app = _app(tmp_path, theme, (120, 40))
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        app.action_open_menu(2)  # View
        await _settle(pilot)
        box = app.screen.query_one("#dropdown").region
        rows = cells(app)
        below = [_text(r) for r in rows[box.bottom + 2:-1]]
        assert any(line.strip() for line in below), "rows under the patch should still show the app"


@pytest.mark.asyncio
async def test_click_on_the_patch_closes_the_menu(tmp_path):
    app = _app(tmp_path, "huddy", (80, 24))
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        app.action_open_menu(2)
        await _settle(pilot)
        box = app.screen.query_one("#dropdown").region
        await pilot.click(offset=(min(79, box.right), box.y + 1))   # the shadow column belongs to the patch
        await _settle(pilot)
        assert app.screen.__class__.__name__ == "Screen"


def test_shadow_colour_is_opaque_and_never_white():
    for bg in ("#090e18", "#0d1117", "#f6f8fa", "#fdf6e3", ""):
        c = Color.parse(shadow_colour(bg))
        assert c.a == 1 and c.hex.lower() != "#ff" "ffff"
