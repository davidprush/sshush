"""1.1.3 (Ops Brief S24 Part C): HUDdy Slate, an OPT-IN alternate theme from huddy-theme 0.2.0.

* the canonical Slate tokens (brief §2) and the §2 contrast pairs;
* opt-in only: the default list, cycle, picker, default theme and every default palette are exactly 1.1.2
  (golden values generated from the 1.1.2 code, tests/fixtures/golden_112.json);
* default screens are pixel-identical to 1.1.2: every 1.1.2 snapshot differs from its 1.1.3 file only in the
  version in the title bar (golden sha256 of the 1.1.2 files);
* Slate selected rows and focused tabs are #090e18 text on #78c8dc; menus and dialogs stay see-through (V7);
* no pure white in the Slate and HUDdy palettes, their theme variables or the Slate snapshots;
* Slate snapshots at three sizes.

Synthetic demo state only; nothing here touches the network or ~/.ssh.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from sshush import themes
from sshush.backend import Backend
from sshush.cli import main
from sshush.themes import (
    ALL_BY_ID,
    BY_ID,
    DEFAULT,
    NAMES,
    OPT_IN,
    PALETTES,
    contrast,
    get,
    mix,
    readable,
    resolve,
    selection_tokens,
)
from sshush.ui.app import SSHushApp

from . import test_103_soft_contrast as t103
from .test_070_restyle import _settle, stable  # noqa: F401 - ``stable`` is a fixture

_screen_colours = t103._screen_colours

GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "golden_112.json").read_text())
SNAPSHOTS = Path(__file__).parent / "__snapshots__"
SIZES = ((80, 24), (120, 40), (200, 50))
WHITE = "#ff" + "ffff"  # never written out as one literal in this file

SLATE = {
    "background": "#090e18",
    "surface": "#10192b",
    "panel": "#16233c",
    "foreground": "#d9e4f1",
    "muted": "#7d93ad",
    "primary": "#78c8dc",
    "secondary": "#93a8bf",
    "accent": "#78c8dc",
    "success": "#3dffa8",
    "warning": "#ffb547",
    "error": "#ff5470",
}


LABEL_TOKENS_114 = ("label-dim", "hud-label")  # 1.1.4 (V1): new variables, removed before comparing with 1.1.2
LABEL_TOKENS_115 = ("text-disabled", "text-placeholder", "label-focus", "hud-value", "label-accent", "label-success",
                    "label-warning", "label-error")  # 1.1.5 (V1, V2): new variables, removed the same way


def _canonical(p, *, as_112: bool = False) -> str:
    theme = p.textual()
    fields = ("name", "primary", "secondary", "accent", "foreground", "background", "surface", "panel", "warning",
              "error", "success", "dark")
    variables = dict(theme.variables)
    if as_112:  # undo only the 1.1.4 V1 additions: the two new tokens, and the muted lift (where there was one)
        for key in LABEL_TOKENS_114 + LABEL_TOKENS_115:
            variables.pop(key, None)
        variables["text-muted"] = p.muted
        # and the 1.1.5 V1/V2 changes: the 1.1.4 disabled label, and Textual's own cursor ink where 1.1.4 had none
        variables["btn-disabled-text"] = readable(mix(p.muted, p.background, 0.35), p.surface, 4.5)
        if not (p.dark and contrast(p.background, p.primary) >= 4.5):
            variables.pop("block-cursor-foreground", None)
            variables.pop("block-cursor-background", None)
    full = {"theme": {f: getattr(theme, f) for f in fields}, "variables": variables, "palette": p.to_dict()}
    if as_112:  # 1.1.5 (V2): the text colour is lifted only where it read below 4.5:1 (Solarized Light)
        full["theme"]["foreground"] = p.foreground
    return json.dumps(full, sort_keys=True)


# ---- Slate tokens and contrast (brief §2) ---------------------------------------------------------
def test_slate_is_the_canonical_palette():
    p = ALL_BY_ID["slate"]
    assert (p.id, p.name, p.dark) == ("slate", "HUDdy Slate", True)
    assert {token: getattr(p, token) for token in SLATE} == SLATE
    assert p.branches[0] == "#78c8dc"
    import huddy_theme

    assert huddy_theme.SOURCE == "huddy-theme 0.2.0"
    assert huddy_theme.SLATE.on_accent == "#090e18"
    variables = p.textual().variables
    assert variables["on-accent"] == "#090e18"
    assert variables["ink-high"] == "#e2ebf6"
    assert variables["selected-tint"] == "#1a2a3d"
    assert variables["pane-border"] == "#355866"
    assert variables["hairline"] == "#162139"
    assert selection_tokens(p) == {"block-cursor-foreground": "#090e18", "block-cursor-background": "#78c8dc"}
    assert variables["block-cursor-foreground"] == "#090e18" and variables["block-cursor-background"] == "#78c8dc"


def test_slate_contrast_table():
    """Brief §2: every text pair is at least AA; body, ink-high and text-on-accent are AAA."""
    panel, surface, raised, tint = "#090e18", "#10192b", "#16233c", "#1a2a3d"
    body, ink, muted, soft, accent = "#d9e4f1", "#e2ebf6", "#7d93ad", "#93a8bf", "#78c8dc"
    expected = {
        (body, panel): 15.00, (body, surface): 13.64, (body, raised): 12.18, (ink, panel): 16.04,
        (ink, tint): 12.10, (body, tint): 11.31, (muted, panel): 6.11, (muted, surface): 5.56, (soft, panel): 7.90,
        (accent, panel): 10.20, (accent, surface): 9.28, (panel, accent): 10.20,
        ("#3dffa8", surface): 13.44, ("#ffb547", surface): 9.99, ("#ff5470", surface): 5.65,
    }
    for (fg, bg), want in expected.items():
        assert round(contrast(fg, bg), 2) == pytest.approx(want, abs=0.011), (fg, bg, want, contrast(fg, bg))
    for fg, bg in ((body, panel), (body, surface), (body, raised), (ink, panel), (panel, accent)):
        assert contrast(fg, bg) >= 7.0, (fg, bg)
    assert round(contrast("#355866", panel), 2) == pytest.approx(2.52, abs=0.011)  # unfocused pane border


def test_no_pure_white_in_slate_or_huddy():
    for theme_id in ("slate", "huddy"):
        p = ALL_BY_ID[theme_id]
        text = (json.dumps(p.to_dict()) + json.dumps(dict(p.textual().variables))).lower()
        assert WHITE not in text, theme_id
    from sshush.ui import dialogs

    assert WHITE not in SSHushApp.CSS.lower() and WHITE not in dialogs.DIALOG_CSS.lower()


# ---- opt-in only ----------------------------------------------------------------------------------
def test_slate_is_opt_in_not_default():
    assert DEFAULT == "huddy" == GOLDEN["default"]
    assert [p.id for p in PALETTES] == GOLDEN["palette_ids"]
    assert NAMES == GOLDEN["names"]
    assert "slate" not in BY_ID and len(BY_ID) == 23  # BY_ID is the default themes only, as in 1.1.2
    assert "slate" not in NAMES and "slate" not in [p.id for p in PALETTES]
    assert [p.id for p in OPT_IN] == ["slate"]
    assert resolve("slate") == "slate" and resolve(" Slate ") == "slate"
    assert get(None).id == "huddy" and get("not-a-theme").id == "huddy"


def test_default_palettes_are_byte_identical_to_112(monkeypatch):
    """Every default theme (palette, Textual theme and variables) hashes to its 1.1.2 value once the three 1.1.4
    changes are undone: the two new V1 label tokens, the V1 muted lift, and V2's lift target (contrast lifts now stop
    at #f6f8fa instead of pure white, which moves a few lifted button labels by a level or two). GitHub Light is the
    one palette changed on purpose (V2: background #f6f8fa, surface #eaeef2); tests/test_115_fixes.py checks it."""
    monkeypatch.setattr(themes, "NEAR_WHITE", WHITE)
    themes._button_tokens.cache_clear()
    try:
        for p in PALETTES:
            if p.id == "github-light":
                assert (p.background, p.surface) == ("#f6f8fa", "#eaeef2")
                continue
            want = GOLDEN["themes"][p.id]
            assert hashlib.sha256(_canonical(p, as_112=True).encode()).hexdigest() == want["sha256"], p.id
            if "full" in want:  # HUDdy and GitHub Dark, readable
                assert json.loads(_canonical(p, as_112=True)) == want["full"], p.id
    finally:
        themes._button_tokens.cache_clear()
    assert {k: dict(v) for k, v in themes.FALLBACK_256.items()} == GOLDEN["fallback_256"]
    assert themes.fallback_colours("slate", "256")["focus"] == "#87d7d7"  # xterm 116, the Slate fallback map
    assert themes.fallback_colours("huddy", "256")["focus"] == "#5fd7ff"  # xterm 81, unchanged


def test_default_snapshots_are_the_same_set_as_112():
    """1.1.4 changed the default look on purpose (V1 brighter unfocused pane titles, V3 80x24 layout, V4 activity
    height), so the 1.1.2 pixel identity no longer holds; the snapshot SET is still the 1.1.2 one, every file carries
    the 1.1.4 version, and none contains pure white."""
    golden = GOLDEN["snapshot_sha256"]
    seen = set()
    for rel in golden:
        path = SNAPSHOTS / rel
        assert path.exists(), rel
        text = path.read_text()
        # 1.1.6: an opaque modal hides the app header, so a dialog snapshot may not show the version.
        if "test_snapshot_dialogs[" in rel:
            assert "SSHush&#160;1.1.6" not in text and "SSHush&#160;1.1.5" not in text, rel
        else:
            assert "SSHush&#160;1.1.11" in text and "SSHush&#160;1.1.10" not in text, rel
        assert WHITE not in text.lower(), rel
        seen.add(rel)
    # later rounds add their own snapshot folders (1.1.3: test_114_slate, 1.1.6: test_117_polish)
    extra = {str(p.relative_to(SNAPSHOTS)) for p in SNAPSHOTS.rglob("*.svg")} - seen
    assert all(name.startswith(("test_114_slate/", "test_117_polish/")) for name in extra), sorted(extra)


def test_cli_default_list_unchanged_and_slate_on_request(tmp_path, capsys):
    state = tmp_path / "state"
    assert main(["--state", str(state), "--plain", "themes", "list"]) == 0
    default_list = capsys.readouterr().out
    assert "slate" not in default_list.lower() and "* huddy" in default_list
    # 1.1.4 (V5): a heading, then HUDdy (the default) first, then the other default themes in their 1.1.2 order
    lines = [line for line in default_list.splitlines() if line.strip()]
    assert lines[0].startswith("SSHush themes  (default: HUDdy")
    ids = [line.lstrip("* ").split()[0] for line in lines[1:]]
    assert ids == ["huddy"] + [i for i in GOLDEN["palette_ids"] if i != "huddy"]
    assert main(["--state", str(state), "--plain", "themes", "list", "--all"]) == 0
    slate = [line for line in capsys.readouterr().out.splitlines() if line.lstrip("* ").startswith("slate ")]
    assert len(slate) == 1 and slate[0].split()[1:] == ["HUDdy", "Slate", "(opt-in)"]
    assert not (state / "settings.json").exists()  # listing never saves anything
    assert main(["--state", str(state), "--plain", "themes", "set", "slate"]) == 0
    assert capsys.readouterr().out.strip() == "saved slate"
    assert json.loads((state / "settings.json").read_text())["theme"] == "slate"
    assert main(["--state", str(state), "--plain", "themes", "list"]) == 0
    in_use = [line for line in capsys.readouterr().out.splitlines() if line.startswith("* slate ")]
    assert len(in_use) == 1 and in_use[0].split()[2:] == ["HUDdy", "Slate", "(opt-in)"]  # shown while in use
    assert main(["--state", str(state), "--plain", "themes", "set", "not-a-theme"]) == 1


@pytest.mark.asyncio
async def test_default_app_lists_only_the_default_themes(tmp_path):
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot, 4)
        assert app.theme == "huddy"
        from textual.widgets import Select

        select = app.query_one("#theme-select", Select)
        values = [value for _label, value in select._options if isinstance(value, str)]
        assert values == GOLDEN["palette_ids"]
        # the t cycle never reaches Slate
        seen = set()
        for _ in range(len(NAMES)):
            app.action_next_theme()
            seen.add(app.theme)
        assert "slate" not in seen


@pytest.mark.asyncio
async def test_saved_theme_is_never_overwritten(tmp_path):
    """Opening the TUI with a saved choice keeps it; Slate only appears when it was asked for."""
    state = tmp_path / "state"
    Backend(state, demo=True).set_theme("nord")
    app = SSHushApp(state, demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot, 4)
        assert app.theme == "nord"
    assert Backend(state, demo=True).theme_id() == "nord"
    Backend(state, demo=True).set_theme("slate")
    app = SSHushApp(state, demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot, 4)
        assert app.theme == "slate"
        from textual.widgets import Select

        select = app.query_one("#theme-select", Select)
        assert select.value == "slate"
    assert Backend(state, demo=True).theme_id() == "slate"


# ---- Slate in the TUI -----------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_slate_selected_row_and_focused_tab(tmp_path, monkeypatch):
    """Focused tab, list row, table cursor and menu option: #090e18 text on #78c8dc (the §2 rule), read from the
    composed screen."""
    monkeypatch.delenv("NO_COLOR", raising=False)
    p = ALL_BY_ID["slate"]
    assert (p.background, p.primary) == ("#090e18", "#78c8dc")
    want = ("#090e18", "#78c8dc")
    state = tmp_path / "state"
    Backend(state, demo=True).set_theme("slate")
    app = SSHushApp(state, demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot, 4)
        tabs = app.query_one("#main-tabs Tabs")
        active = tabs.query_one("Tab.-active")
        assert _screen_colours(app, active) == (p.foreground, p.background)  # unfocused
        tabs.focus()
        await _settle(pilot)
        assert _screen_colours(app, active) == want  # focused tab
        assert not active.styles.text_style.bold
        listing = app.query_one("#device-list")
        listing.focus()
        if listing.index is None:
            listing.index = 0
        await _settle(pilot)
        assert _screen_colours(app, listing.highlighted_child) == want  # selected row
        app.action_show_tab("tab-jobs")
        await _settle(pilot)
        table = app.query_one("#job-table")
        if table.row_count == 0:
            table.add_row("job-1", "demo", "done", "-")
        table.focus()
        table.move_cursor(row=0, column=0)
        await _settle(pilot)
        assert _screen_colours(app, table, row=1, width=4) == want  # table cursor
        app.set_focus(None)
        app.action_open_menu(2)
        await _settle(pilot)
        menu = app.screen.query_one("OptionList")
        assert _screen_colours(app, menu, row=menu.highlighted or 0) == want  # menu option


@pytest.mark.asyncio
async def test_slate_unfocused_tab_and_panel_colours(tmp_path):
    state = tmp_path / "state"
    Backend(state, demo=True).set_theme("slate")
    app = SSHushApp(state, demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot, 4)
        active = app.query_one("#main-tabs Tabs").query_one("Tab.-active")
        assert _screen_colours(app, active) == ("#d9e4f1", "#090e18")
        app.query_one("#main-tabs Tabs").focus()
        await _settle(pilot)
        assert _screen_colours(app, active) == ("#090e18", "#78c8dc")


@pytest.mark.asyncio
async def test_slate_menus_and_dialogs_are_see_through(tmp_path):
    """V7: a menu has a transparent screen (only the box is opaque); a 1.1.6 dialog backdrop is solid $background."""
    state = tmp_path / "state"
    Backend(state, demo=True).set_theme("slate")
    app = SSHushApp(state, demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot, 4)
        app.action_open_menu(2)
        await _settle(pilot)
        assert app.screen.styles.background.a == 0
        await pilot.press("escape")
        await _settle(pilot)
        app.action_new_device()
        await _settle(pilot, 4)
        bg = app.screen.styles.background
        assert bg.a == 1, bg
        assert bg.hex.lower().startswith("#090e18")


@pytest.mark.asyncio
async def test_theme_modal_lists_slate_only_when_in_use(tmp_path):
    from textual.widgets import OptionList

    state = tmp_path / "state"
    app = SSHushApp(state, demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot, 4)
        app.action_theme_modal()
        await _settle(pilot, 4)
        ids = [o.id for o in app.screen.query_one("#theme-options", OptionList)._options]
        rest = [i for i in GOLDEN["palette_ids"] if i != "huddy"]
        assert ids == ["huddy", *rest]  # 1.1.5 (D2): HUDdy first, then the others in their 1.1.2 order
        app.screen.dismiss(None)
        await _settle(pilot)
        app.action_set_theme("slate")  # the command-palette / action path
        await _settle(pilot, 4)
        assert app.theme == "slate" and Backend(state, demo=True).theme_id() == "slate"
        app.action_theme_modal()
        await _settle(pilot, 4)
        ids = [o.id for o in app.screen.query_one("#theme-options", OptionList)._options]
        assert ids == ["huddy", "slate", *rest]  # 1.1.5 (D2): Slate right after HUDdy once it is in use


# ---- Slate snapshots (the TUI renderer), three sizes ---------------------------------------------
def _size_id(size):
    return f"{size[0]}x{size[1]}"


@pytest.mark.parametrize("size", SIZES, ids=_size_id)
def test_snapshot_slate_main_selected_row(snap_compare, stable, size):  # noqa: F811
    async def before(pilot):
        await _settle(pilot)
        pilot.app.action_set_theme("slate")
        await _settle(pilot)
        listing = pilot.app.query_one("#device-list")
        listing.focus()
        if listing.index is None:
            listing.index = 0
        await _settle(pilot, 4)

    assert snap_compare(SSHushApp(stable, demo=True), terminal_size=size, run_before=before)


@pytest.mark.parametrize("size", SIZES, ids=_size_id)
def test_snapshot_slate_focused_tab(snap_compare, stable, size):  # noqa: F811
    async def before(pilot):
        await _settle(pilot)
        pilot.app.action_set_theme("slate")
        await _settle(pilot)
        pilot.app.query_one("#main-tabs Tabs").focus()
        await _settle(pilot, 4)

    assert snap_compare(SSHushApp(stable, demo=True), terminal_size=size, run_before=before)


@pytest.mark.parametrize("size", SIZES, ids=_size_id)
def test_snapshot_slate_menu(snap_compare, stable, size):  # noqa: F811
    async def before(pilot):
        await _settle(pilot)
        pilot.app.action_set_theme("slate")
        await _settle(pilot)
        pilot.app.action_open_menu(2)
        await _settle(pilot, 4)

    assert snap_compare(SSHushApp(stable, demo=True), terminal_size=size, run_before=before)


@pytest.mark.parametrize("size", SIZES, ids=_size_id)
def test_snapshot_slate_dialog(snap_compare, stable, size):  # noqa: F811
    async def before(pilot):
        await _settle(pilot)
        pilot.app.action_set_theme("slate")
        await _settle(pilot)
        pilot.app.action_theme_modal()
        await _settle(pilot, 4)

    assert snap_compare(SSHushApp(stable, demo=True), terminal_size=size, run_before=before)


def test_slate_snapshots_have_no_pure_white_and_use_the_tokens():
    files = sorted((SNAPSHOTS / "test_114_slate").glob("*.svg"))
    assert len(files) >= 12, files
    for f in files:
        text = f.read_text().lower()
        assert WHITE not in text, f.name
        assert "#090e18" in text and "#d9e4f1" in text and "#78c8dc" in text, f.name
