"""1.1.4 fix round: the backup file mode, ``tui --demo``, ``themes list``, the status-bar and pane-title contrast in
every theme (V1), GitHub Light without pure white (V2), 80x24 (V3), 120x40 (V4) and the status-bar fitter.

Contrast is read from the composed screen (the colours Textual actually draws), not from the CSS.
"""

from __future__ import annotations

import os
import sqlite3
import stat
from collections import Counter
from dataclasses import asdict

import pytest
from rich.cells import cell_len

from sshush import __version__, cli
from sshush.backend import Backend
from sshush.errors import SSHushError
from sshush.storage import sqlite_backup
from sshush.themes import ALL_BY_ID, DEFAULT, PALETTES, contrast
from sshush.ui.app import SSHushApp
from sshush.ui.hudfit import Pair, cut, fit

STRICT = {"huddy": 4.5, "slate": 4.5}  # 1.1.5 (V2): every theme now reads 4.5:1 (see test_116_polish)
BORDER = set("─━│┃╭╮╰╯┌┐└┘┏┓┗┛▔▁▏▕▀▄█▐▌ ")


async def _settle(pilot, n: int = 4) -> None:
    for _ in range(n):
        await pilot.pause()


def _row_pairs(app, y: int, x0: int, x1: int) -> Counter:
    """(text, fill) of every visible non-border character on screen row ``y`` between ``x0`` and ``x1``."""
    strip = app.screen._compositor.render_strips()[y]
    seen: Counter = Counter()
    x = 0
    for seg in strip:
        for i, ch in enumerate(seg.text):
            if x0 <= x + i < x1 and ch not in BORDER and seg.style and seg.style.color and seg.style.bgcolor:
                seen[(seg.style.color.get_truecolor().hex.lower(), seg.style.bgcolor.get_truecolor().hex.lower())] += 1
        x += len(seg.text)
    return seen


def _row_text(app, y: int) -> str:
    return "".join(seg.text for seg in app.screen._compositor.render_strips()[y])


async def measure(theme_id: str, tmp_path, size=(120, 40)) -> dict[str, float]:
    """The lowest contrast of the pane titles/subtitles and of the status-bar labels and values, as drawn."""
    state = tmp_path / f"state-{theme_id}"
    Backend(state, demo=True).set_theme(theme_id)
    app = SSHushApp(state, demo=True)
    out: dict[str, float] = {}
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        app.set_focus(None)
        await _settle(pilot)
        titles: Counter = Counter()
        for sel in ("#sidebar", "#main-tabs"):
            r = app.query_one(sel).region
            titles += _row_pairs(app, r.y, r.x, r.right) + _row_pairs(app, r.bottom - 1, r.x, r.right)
        hud = app.query_one("#hud").region
        bar: Counter = _row_pairs(app, hud.y, hud.x, hud.right) + _row_pairs(app, hud.y + 1, hud.x, hud.right)
        p = ALL_BY_ID[theme_id]
        labels = Counter({k: v for k, v in bar.items() if k[1] == p.primary.lower()})
        values = Counter({k: v for k, v in bar.items() if k[1] != p.primary.lower()})
        for name, seen in (("pane titles", titles), ("status labels", labels), ("status values", values)):
            assert seen, (theme_id, name)
            out[name] = min(contrast(fg, bg) for fg, bg in seen)
    return out


# ---- V1: every theme, as drawn --------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("theme_id", sorted(ALL_BY_ID))
async def test_status_bar_and_pane_title_contrast(theme_id, tmp_path):
    floor = STRICT.get(theme_id, 4.5)
    got = await measure(theme_id, tmp_path)
    assert all(v >= floor for v in got.values()), (theme_id, got)


def test_muted_text_is_at_least_4_5_to_1_everywhere():
    for p in ALL_BY_ID.values():
        muted = p.textual().variables["text-muted"]
        assert contrast(muted, p.background) >= 4.5, (p.id, muted)  # 1.1.5 (V2): was 3:1


# ---- V2: GitHub Light, no pure white in any theme -------------------------------------------------
def test_github_light_background_and_no_pure_white():
    gl = ALL_BY_ID["github-light"]
    assert gl.background == "#f6f8fa"
    for p in ALL_BY_ID.values():
        values = [v for v in asdict(p).values() if isinstance(v, str)] + list(p.branches)
        values += list(p.textual().variables.values())
        assert "#ffffff" not in [str(v).lower() for v in values], p.id


# ---- V3 / V4: 80x24 and 120x40 --------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("theme_id", ["huddy", "slate"])
async def test_80x24_keeps_version_hosts_help_and_cuts_state(theme_id, tmp_path):
    state = tmp_path / "state"
    Backend(state, demo=True).set_theme(theme_id)
    app = SSHushApp(state, demo=True)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        assert _row_text(app, 0).startswith(f" SSHush {__version__} ")
        assert app.query_one("#body").has_class("stacked")
        side = app.query_one("#sidebar")
        assert side.display and side.region.width == 80 and side.region.height >= 6
        listing = app.query_one("#device-list")
        assert listing.region.height >= 3  # at least three hosts visible, the rest scroll
        hud = app.query_one("#hud").region
        row1, row2 = _row_text(app, hud.y), _row_text(app, hud.y + 1)
        assert cell_len(row1.rstrip()) <= 80 and cell_len(row2.rstrip()) <= 80
        assert " HELP " in row2 and " SELECTED " in row2
        assert " STATE " in row1 and " demo " in row1  # 1.1.5 (V3): a short label, never the raw temp path
        assert str(state) not in row1


@pytest.mark.asyncio
async def test_120x40_has_no_blank_band(tmp_path):
    """V4: rows 32-37 belong to the panes (no empty band above the activity log), the log stays at most 8 rows."""
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        side, main = app.query_one("#sidebar").region, app.query_one("#main-tabs").region
        act, hud = app.query_one("#activity").region, app.query_one("#hud").region
        assert side.bottom == main.bottom == act.y and act.bottom == hud.y and hud.bottom == 40  # no gap anywhere
        assert act.height <= 8
        for y in range(32, 38):
            assert _row_text(app, y).strip(), y


# ---- the status-bar fitter ------------------------------------------------------------------------
def test_fit_keeps_help_and_cuts_state_tail():
    pairs = [Pair("MODE", "live"), Pair("STATE", "/Users/someone/.local/share/sshush", cut="tail"),
             Pair("LINKS", "0/0 verified", "0/0")]
    row = fit(pairs, 50, [("short", "LINKS"), ("drop", "STATE")])
    assert sum(cell_len(a) + cell_len(b) + 4 for a, b in row) <= 50
    state = dict(row)["STATE"]
    assert state.startswith("\u2026") and state.endswith("sshush")
    row = fit(pairs, 18, [("short", "LINKS"), ("drop", "STATE")])
    assert [a for a, _ in row] == ["MODE", "LINKS"] and dict(row)["LINKS"] == "0/0"
    assert cut("abcdefghij", 5, "head") == "abcd\u2026" and cut("abcdefghij", 5, "tail") == "\u2026ghij"


# ---- functional fixes ------------------------------------------------------------------------------
def test_sqlite_backup_is_mode_600(tmp_path):
    old = os.umask(0o022)
    try:
        src = tmp_path / "jobs.sqlite"
        with sqlite3.connect(src) as db:
            db.execute("create table t (x)")
            db.execute("insert into t values (1)")
        dest = tmp_path / "jobs.sqlite.bak-0.3.0-20261203"
        sqlite_backup(src, dest)
        assert stat.S_IMODE(dest.stat().st_mode) == 0o600
        with sqlite3.connect(dest) as db:
            assert db.execute("select x from t").fetchall() == [(1,)]
        with pytest.raises(SSHushError):
            sqlite_backup(src, dest)  # never overwrites an existing backup
        link = tmp_path / "jobs.sqlite.bak-link"
        link.symlink_to(tmp_path / "elsewhere")
        with pytest.raises(SSHushError):
            sqlite_backup(src, link)
        assert not (tmp_path / "elsewhere").exists()
    finally:
        os.umask(old)


def test_tui_accepts_demo(monkeypatch):
    assert cli.build_parser().parse_args(["tui", "--demo"]).demo is True
    assert cli.build_parser().parse_args(["tui"]).demo is False
    seen = {}
    import sshush.ui.app as app_mod

    monkeypatch.setattr(app_mod, "run_tui", lambda state, *, demo: seen.update(state=state, demo=demo))
    assert cli.main(["tui", "--demo"]) in (0, None)
    assert seen["demo"] is True


def test_themes_list_plain(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    assert cli.main(["--state", str(tmp_path / "s"), "themes", "list"]) in (0, None)
    lines = capsys.readouterr().out.splitlines()
    default = ALL_BY_ID[DEFAULT]
    assert lines[0] == f"SSHush themes  (default: {default.name}; * = in use)"
    assert lines[1].split()[:3] == ["*", "huddy", "HUDdy"] and lines[1].endswith("(default)")
    assert len(lines) == 1 + len(PALETTES) and "\x1b" not in "".join(lines) and "█" not in "".join(lines)


def test_themes_list_colour_swatches(capsys):
    cli.print_theme_list(DEFAULT, show_all=True, colour=True)
    out = capsys.readouterr().out
    assert out.splitlines()[0].startswith("SSHush themes") and "██" in out and "(opt-in)" in out


@pytest.mark.asyncio
async def test_80x24_stacked_hosts_fold_away_off_inventory(tmp_path):
    """V3: at 80x24 the stacked Hosts pane belongs to Inventory; other tabs keep their full height (no clipped map)."""
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        side = app.query_one("#sidebar")
        assert side.display
        await pilot.press("2")
        await _settle(pilot)
        assert not side.display
        view, tabs = app.query_one("#mesh-view").region, app.query_one("#main-tabs").region
        assert view.bottom <= tabs.bottom  # the whole topology map is on screen
        await pilot.press("1")
        await _settle(pilot)
        assert side.display
        await pilot.press("b")  # an explicit choice still wins
        await _settle(pilot)
        assert not side.display
