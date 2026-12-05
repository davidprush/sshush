"""1.1.5 polish round: the T dialog and Themes menu order (D1, D2), 4.5:1 for all drawn text in every theme with a
dimmer-but-3:1 disabled button (V1, V2), the STATE label (V3), the Hosts hint (V4), theme-coloured scrollbars (V5),
the Hosts list sized to its hosts and the Themes menu scroll cues (V6), and the release gitleaks config (D4).

Contrast is read from the composed screen (the colours Textual actually draws), not from the CSS. Border glyphs, the
tab underline (decorative half-blocks) and the dimmed screen behind a modal are not text and are not measured.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from textual.screen import ModalScreen
from textual.widgets import Button, OptionList, Static

from sshush.backend import Backend
from sshush.redact import _PRIVATE_MARKERS, redact_text
from sshush.themes import ALL_BY_ID, BY_ID, DEFAULT, PALETTES, contrast, picker_order
from sshush.ui.app import SSHushApp
from sshush.ui.dialogs import ThemeModal
from sshush.ui.dlayout import KEY_HINT, state_label

ROOT = Path(__file__).resolve().parents[1]
NOT_TEXT = set("─━│┃╭╮╰╯┌┐└┘┏┓┗┛▔▁▏▕▀▄█▐▌▊▎▍▋▉▆▅▃▂▇╸╺╹╻ ")
TEXT_MIN = 4.5
DISABLED_MIN = 3.0


async def _settle(pilot, n: int = 6) -> None:
    for _ in range(n):
        await pilot.pause()


def _app(tmp_path, theme_id: str = DEFAULT, name: str = "state") -> SSHushApp:
    state = tmp_path / f"{name}-{theme_id}"
    Backend(state, demo=True).set_theme(theme_id)
    return SSHushApp(state, demo=True)


def _low_runs(app) -> list[tuple[float, int, int, str, str, str]]:
    """Every drawn text run below 4.5:1 (below 3:1 on a disabled button), inside the open dialog when one is up."""
    screen = app.screen
    area = None
    if isinstance(screen, ModalScreen):
        for sel in (".dialog", "#dropdown"):
            found = list(screen.query(sel))
            if found:
                area = found[0].region
                break
    disabled = [b.region for b in screen.query(Button) if b.disabled and b.region.area]
    out = []
    for y, strip in enumerate(screen._compositor.render_strips()):
        x = 0
        for seg in strip:
            st, text = seg.style, seg.text
            inside = area is None or (area.y <= y < area.bottom and area.x <= x < area.right)
            words = "".join(ch for ch in text if ch not in NOT_TEXT)
            if inside and words and st and st.color and st.bgcolor:
                fg, bg = st.color.get_truecolor().hex.lower(), st.bgcolor.get_truecolor().hex.lower()
                floor = DISABLED_MIN if any(r.y <= y < r.bottom and r.x <= x < r.right for r in disabled) else TEXT_MIN
                c = contrast(fg, bg)
                if c < floor:
                    out.append((round(c, 2), y, x, fg, bg, words[:30]))
            x += len(text)
    return out


# ---- V1 / V2: all text 4.5:1, every theme, as drawn ----------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("theme_id", sorted(ALL_BY_ID))
async def test_all_text_reads_4_5_to_1_at_120x40(theme_id, tmp_path):
    app = _app(tmp_path, theme_id)
    seen: dict[str, list] = {}
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        seen["main, Hosts focused"] = _low_runs(app)
        app.set_focus(None)
        await _settle(pilot)
        seen["main, nothing focused"] = _low_runs(app)
        app.action_show_tab("tab-enroll")  # placeholders, the Select prompt and the disabled "Approve pin"
        await _settle(pilot)
        seen["Enroll"] = _low_runs(app)
        app.action_show_tab("tab-keys")
        await _settle(pilot)
        seen["Keys"] = _low_runs(app)
        app.action_new_device()
        await _settle(pilot)
        seen["New device dialog"] = _low_runs(app)
        await pilot.press("escape")
        await _settle(pilot)
        app.action_theme_modal()
        await _settle(pilot)
        seen["T dialog"] = _low_runs(app)
        await pilot.press("escape")
        await _settle(pilot)
        app.action_open_menu(5)
        await _settle(pilot)
        seen["Themes menu"] = _low_runs(app)
    assert not any(seen.values()), (theme_id, {k: v[:6] for k, v in seen.items() if v})


@pytest.mark.asyncio
@pytest.mark.parametrize("theme_id", sorted(ALL_BY_ID))
async def test_all_text_reads_4_5_to_1_at_80x24(theme_id, tmp_path):
    app = _app(tmp_path, theme_id)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        main = _low_runs(app)
        app.action_open_menu(5)
        await _settle(pilot)
        menu = _low_runs(app)
    assert not main and not menu, (theme_id, main[:6], menu[:6])


def test_text_tokens_meet_4_5_and_disabled_stays_dimmer():
    for p in ALL_BY_ID.values():
        v = p.textual().variables
        for name in ("text-muted", "text-placeholder", "text-disabled", "label-focus", "hud-value"):
            assert contrast(v[name], p.background) >= TEXT_MIN, (p.id, name, v[name])
        assert contrast(v["text-placeholder"], p.surface) >= TEXT_MIN, (p.id, v["text-placeholder"])
        off = v["btn-disabled-text"]
        assert DISABLED_MIN <= contrast(off, p.background) < contrast(v["btn-primary-text"], p.background), (p.id, off)
        assert contrast(off, p.surface) >= DISABLED_MIN, (p.id, off)


# ---- D1 / D2: the T dialog and the Themes menu -----------------------------------------------------
def test_picker_order_puts_huddy_first_then_enabled_slate():
    head, rest = picker_order()
    assert [p.id for p in head] == [DEFAULT]
    assert [p.id for p in rest] == [p.id for p in PALETTES if p.id != DEFAULT]
    head, _ = picker_order({"slate"})
    assert [p.id for p in head] == [DEFAULT, "slate"]


@pytest.mark.asyncio
@pytest.mark.parametrize("theme_id", [DEFAULT, "tokyo-night", "slate"])
async def test_t_dialog_opens_on_the_current_theme(theme_id, tmp_path):
    app = _app(tmp_path, theme_id)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        app.action_theme_modal()
        await _settle(pilot)
        assert isinstance(app.screen, ThemeModal)
        options = app.screen.query_one("#theme-options", OptionList)
        ids = [options.get_option_at_index(i).id for i in range(options.option_count)]
        prompts = [str(options.get_option_at_index(i).prompt) for i in range(options.option_count)]
        assert ids[0] == DEFAULT and "(default)" in prompts[0]
        if theme_id == "slate":
            assert ids[1] == "slate"
        assert ids[options.highlighted] == theme_id  # D1: Enter keeps the theme in use
        mark = prompts[options.highlighted]
        assert mark.startswith("\u2713 ") and mark.endswith("(current)") and BY_ID.get(theme_id, ALL_BY_ID[theme_id]).name in mark
        assert sum("(current)" in p for p in prompts) == 1
        close = app.screen.query_one("#theme-close", Button)
        box = app.screen.query_one("#theme-dialog").region
        assert close.region.area and close.region.bottom <= box.bottom - 1  # Close stays inside the box at 80x24
        await pilot.press("enter")
        await _settle(pilot)
        assert app.theme == theme_id


@pytest.mark.asyncio
async def test_themes_menu_lists_huddy_first_with_a_divider(tmp_path):
    app = _app(tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        app.action_open_menu(5)
        await _settle(pilot)
        options = app.screen.query_one("#menu-list", OptionList)
        rows = [str(options.get_option_at_index(i).prompt) for i in range(options.option_count)]
        assert "HUDdy (default)" in rows[0]
        names = [p.name for p in PALETTES if p.id != DEFAULT]
        assert names[0] in rows[1] or names[0] in rows[2]  # a divider (separator) sits between the two groups
        assert not any("HUDdy Slate" in r for r in rows)  # Slate only once it is enabled


# ---- V6: the Themes menu scrolls with cues at 80x24 ------------------------------------------------
@pytest.mark.asyncio
async def test_themes_menu_scroll_cues_at_80x24(tmp_path):
    app = _app(tmp_path)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        app.action_open_menu(5)
        await _settle(pilot)
        screen = app.screen
        ol = screen.query_one("#menu-list", OptionList)
        up, down = screen.query_one("#menu-up", Static), screen.query_one("#menu-down", Static)
        assert screen.query_one("#dropdown").region.bottom <= 24
        box = screen.query_one("#dropdown").region
        assert ol.max_scroll_y > 0 and down.has_class("-on") and not up.has_class("-on")
        assert down.region.area and down.region.bottom <= box.bottom - 1  # the cue is above the box border
        ol.scroll_end(animate=False)
        await _settle(pilot)
        assert up.has_class("-on") and not down.has_class("-on")
        assert up.region.area and up.region.y >= box.y + 1


# ---- V6: 120x40 Hosts list sized to its hosts --------------------------------------------------------
@pytest.mark.asyncio
async def test_hosts_list_fits_its_hosts_at_120x40(tmp_path):
    app = _app(tmp_path)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot, 8)
        count = len(app.query_one("#device-list").children)
        listing = app.query_one("#device-list")
        foot = app.query_one("#hosts-foot", Static)
        assert listing.region.height == count
        assert foot.display and str(foot.render()) == f"{count} hosts \u00b7 press n to add"
        assert foot.region.y == listing.region.bottom


# ---- V4 / V5 / V3 at 80x24 ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_80x24_hint_scrollbar_and_state_label(tmp_path):
    app = _app(tmp_path)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot, 8)
        rows = ["".join(s.text for s in strip) for strip in app.screen._compositor.render_strips()]
        assert any(" n  add \u00b7  Enter  select" in r for r in rows), rows[:6]
        assert not app.query_one("#hosts-foot", Static).display  # stacked: the list scrolls
        listing = app.query_one("#device-list")
        p = ALL_BY_ID[DEFAULT]
        assert listing.max_scroll_y > 0
        assert listing.styles.scrollbar_background.hex.lower() == p.panel.lower()
        assert listing.styles.scrollbar_color.hex.lower()[:7] == p.primary.lower()
        hud = app.query_one("#hud").region
        assert " STATE " in rows[hud.y] and " demo " in rows[hud.y]
        assert str(app.backend.paths.root) not in "".join(rows)


def test_state_label_is_short(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert state_label(tmp_path / "anything", demo=True) == "demo"
    assert state_label(tmp_path / "sshush") == "~/sshush"
    assert state_label(tmp_path / ".local" / "share" / "sshush") == "~/\u2026/sshush"
    assert state_label(tmp_path) == "~"
    assert state_label(Path("/private/var/folders/x/T/state-1")) == "state-1"


def test_key_hint_matches_the_status_bar_labels():
    assert KEY_HINT.format(key="n") == "[bold $hud-label on $primary] n [/]"


# ---- D4: the release zip's gitleaks config, and no literal key armour in the source ---------------
def test_release_gitleaks_config_and_redaction_markers():
    cfg = tomllib.loads((ROOT / "packaging" / "gitleaks-release.toml").read_text(encoding="utf-8"))
    assert cfg["extend"]["useDefault"] is True and len(cfg["allowlists"]) == 2
    for allow in cfg["allowlists"]:
        assert allow["condition"] == "AND" and allow["paths"] and allow["regexes"]  # narrow: path and value
    source = (ROOT / "src" / "sshush" / "redact.py").read_text(encoding="utf-8")
    assert "BEGIN OPENSSH" not in source and "-----BEGIN" not in source
    assert _PRIVATE_MARKERS[0] == "-" * 5 + "BEGIN OPENSSH PRIVATE KEY" + "-" * 5
    assert "[REDACTED" in redact_text("x " + _PRIVATE_MARKERS[1] + "\nabc\n")
