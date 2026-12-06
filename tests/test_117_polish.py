"""1.1.6 polish: opaque Themes and Help dialogs at 80x24 (no host-name bleed), a friendly demo Settings
label (no raw temp path on any demo screen), and topology '~' spokes at least 3:1 in every theme.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest
from textual.widgets import Input

from sshush.backend import Backend
from sshush.themes import ALL_BY_ID, contrast
from sshush.ui.app import SSHushApp
from sshush.ui.dlayout import state_label

FORBIDDEN_PATH_BITS = ("/tmp", "/var/folders", "/private", "TMPDIR")
GRAPHIC_MIN = 3.0


async def _settle(pilot, n: int = 6) -> None:
    for _ in range(n):
        await pilot.pause()


def _app(tmp_path, theme_id: str = "huddy", name: str = "state") -> SSHushApp:
    state = tmp_path / f"{name}-{theme_id}"
    Backend(state, demo=True).set_theme(theme_id)
    return SSHushApp(state, demo=True)


def _rows(app) -> list[str]:
    rows: list[str] = []
    for strip in app.screen._compositor.render_strips():
        rows.append("".join(seg.text for seg in strip))
    return rows


def _dialog_box(app):
    found = list(app.screen.query(".dialog"))
    assert found, "expected a .dialog on the screen"
    return found[0].region


def _text_in(app, region) -> str:
    """Characters drawn inside ``region`` (the dialog box, including its border and padding)."""
    lines = []
    for y, strip in enumerate(app.screen._compositor.render_strips()):
        if not (region.y <= y < region.bottom):
            continue
        x = 0
        chunk = []
        for seg in strip:
            for ch in seg.text:
                if region.x <= x < region.right:
                    chunk.append(ch)
                x += 1
        lines.append("".join(chunk))
    return "\n".join(lines)


def _host_names(app) -> list[str]:
    return [d["display_name"] for d in app.backend.inventory.list_devices() if d.get("display_name")]


def _assert_no_host_bleed(app) -> None:
    box = _dialog_box(app)
    text = _text_in(app, box)
    hosts = _host_names(app)
    assert hosts, "demo inventory should have host names to test against"
    hits = [h for h in hosts if h in text]
    assert not hits, (hits, text)
    # The 1-cell margin around the dialog (the original 80x24 leak: a 'd' from demo-* against the border).
    rows = _rows(app)
    initials = {h[0] for h in hosts if h}
    bleed = []
    for y, row in enumerate(rows):
        for x, ch in enumerate(row):
            if box.x <= x < box.right and box.y <= y < box.bottom:
                continue
            # ignore the status bar / menu bar, which may still name the selected host
            if y <= 0 or y >= len(rows) - 2:
                continue
            if ch in initials and any(h.startswith(ch) for h in hosts):
                # only flag if this looks like the old column of first letters next to the box
                if x in (box.x - 1, box.right) or y in (box.y - 1, box.bottom):
                    bleed.append((y, x, ch, row))
    assert not bleed, bleed[:6]


# ---- fix 1: opaque Themes and Help dialogs at 80x24 ---------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("theme_id", ["huddy", "slate", "github-light", "solarized-light", "catppuccin-latte"])
@pytest.mark.parametrize("action", ["theme_modal", "help"])
async def test_dialogs_are_opaque_at_80x24(theme_id, action, tmp_path):
    app = _app(tmp_path, theme_id, name=f"opaque-{action}")
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        getattr(app, f"action_{action}")()
        await _settle(pilot)
        _assert_no_host_bleed(app)


@pytest.mark.parametrize("action", ["theme_modal", "help"])
def test_snapshot_theme_and_help_dialogs_80x24(snap_compare, tmp_path, action):
    state = tmp_path / "snap-80"
    Backend(state, demo=True).set_theme("huddy")

    async def before(pilot):
        await _settle(pilot)
        getattr(pilot.app, f"action_{action}")()
        await _settle(pilot, 4)
        for field in pilot.app.screen.query(Input):
            field.cursor_blink = False
        await _settle(pilot, 2)
        _assert_no_host_bleed(pilot.app)

    assert snap_compare(SSHushApp(state, demo=True), terminal_size=(80, 24), run_before=before)


# ---- fix 2: no raw temp path on any demo screen -------------------------------------------------
def test_demo_state_label_is_friendly():
    assert state_label(Path("/var/folders/x/T/xyz"), demo=True) == "demo"
    assert state_label(Path("/private/tmp/sshush-demo"), demo=True) == "demo"


def _forbidden_in(text: str) -> list[str]:
    hits = [bit for bit in FORBIDDEN_PATH_BITS if bit in text]
    tmpdir = os.environ.get("TMPDIR") or ""
    if tmpdir and tmpdir.rstrip("/") and tmpdir.rstrip("/") in text:
        hits.append(tmpdir)
    return hits


@pytest.mark.asyncio
async def test_no_temp_path_on_any_demo_screen(tmp_path):
    app = _app(tmp_path, "huddy", name="nopath")
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        seen: dict[str, list[str]] = {}
        for tab in ("tab-inventory", "tab-topology", "tab-enroll", "tab-keys", "tab-jobs", "tab-settings"):
            app.action_show_tab(tab)
            await _settle(pilot)
            seen[tab] = _forbidden_in("\n".join(_rows(app)))
        for action in ("theme_modal", "help", "topo_help", "new_device"):
            getattr(app, f"action_{action}")()
            await _settle(pilot)
            seen[action] = _forbidden_in("\n".join(_rows(app)))
            await pilot.press("escape")
            await _settle(pilot)
        # 80x24 Settings is the original leak (About line used the raw root).
        async with SSHushApp(app.backend.paths.root, demo=True).run_test(size=(80, 24)) as small:
            await _settle(small)
            small.app.action_show_tab("tab-settings")
            await _settle(small)
            seen["settings-80x24"] = _forbidden_in("\n".join(_rows(small.app)))
            body = "\n".join(_rows(small.app))
            assert re.search(r"State:\s+demo\b", body), body
    leaks = {k: v for k, v in seen.items() if v}
    assert not leaks, leaks


# ---- fix 3: topology '~' at least 3:1 in every theme --------------------------------------------
def _tilde_contrasts(app) -> list[float]:
    out = []
    for strip in app.screen._compositor.render_strips():
        for seg in strip:
            if "~" not in seg.text:
                continue
            st = seg.style
            if not (st and st.color and st.bgcolor):
                continue
            out.append(contrast(st.color.get_truecolor().hex, st.bgcolor.get_truecolor().hex))
    return out


@pytest.mark.asyncio
@pytest.mark.parametrize("theme_id", sorted(ALL_BY_ID))
async def test_topology_tilde_lines_meet_graphic_floor(theme_id, tmp_path):
    app = _app(tmp_path, theme_id, name="tilde")
    async with app.run_test(size=(120, 40)) as pilot:
        app.action_show_tab("tab-topology")
        await _settle(pilot)
        values = _tilde_contrasts(app)
    assert values, f"{theme_id}: expected illustrative '~' spokes in the demo topology"
    low = min(values)
    assert low >= GRAPHIC_MIN, (theme_id, round(low, 2), values[:8])

# ---- 1.1.7: Help body 1-cell right gutter (longest line must not touch the scrollbar) -----------
def _assert_help_gutter(app) -> None:
    body = app.screen.query_one("#help-body")
    bar_x = body.region.right  # first column of the vertical scrollbar
    rows = _rows(app)
    x0, y0, y1 = body.region.x, body.region.y, min(body.region.bottom, len(rows))
    rightmost = -1
    which: tuple[int, int, str] | None = None
    for y in range(y0, y1):
        row = rows[y]
        if "Esc closes" in row:
            last = row.index("Esc closes") + len("Esc closes") - 1
            k = last + 1
            while k < min(len(row), bar_x) and (row[k].isalnum() or row[k] in " .,"):
                if row[k].strip():
                    last = k
                k += 1
            if last > rightmost:
                rightmost = last
                which = (y, last, row)
            continue
        for x in range(x0, min(bar_x, len(row))):
            ch = row[x]
            if ch.strip() and ch not in "─│┌┐└┘╭╮╰╯├┤┬┴┼║╔╗╚╝":
                if x > rightmost:
                    rightmost = x
                    which = (y, x, row)
    assert rightmost >= 0, "expected Help body text"
    gap = bar_x - rightmost - 1
    assert gap >= 1, (gap, "bar_x", bar_x, which, body.region)


@pytest.mark.asyncio
@pytest.mark.parametrize("theme_id", ["huddy", "slate"])
@pytest.mark.parametrize("size", [(80, 24), (120, 40)])
async def test_help_body_has_right_gutter(theme_id, size, tmp_path):
    """At 80x24 and at normal size (120x40), at least one blank cell sits between the longest
    Help line and the scrollbar, in HUDdy and Slate."""
    app = _app(tmp_path, theme_id, name=f"gutter-{size[0]}")
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        app.action_help()
        await _settle(pilot)
        _assert_help_gutter(app)
        if size == (80, 24):
            # The 80x24 wrap must still land after "Esc closes", not after "Esc".
            assert any("Esc closes" in row for row in _rows(app))
