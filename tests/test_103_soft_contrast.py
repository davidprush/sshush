"""1.0.3: HUDdy Soft Contrast and dark selected-item text (App Design Template 1.1 §2.1.1, §2.5, V14, V15;
HUDdy Soft Contrast Spec 1.0 §2.1 and §3)."""

from __future__ import annotations

import colorsys
from collections import Counter
from pathlib import Path

import pytest

from sshush import themes
from sshush.backend import Backend
from sshush.themes import BY_ID, FALLBACK_256, PALETTES, button_tokens, contrast
from sshush.ui.app import SSHushApp

# SSHush's own HUDdy variant: 1.0.2 value -> 1.0.3 value (Spec §2.1). Everything else stays byte-identical.
SOFT = {
    "background": ("#03060b", "#080e19"),
    "surface": ("#0a1322", "#0d192c"),
    "panel": ("#11223b", "#132643"),
    "foreground": ("#e2f4ff", "#c0d0da"),
    "secondary": ("#a5f3fc", "#94f1fb"),
}
FROZEN = {
    "muted": "#78a2be",
    "primary": "#5ee1ff",
    "accent": "#5ee1ff",
    "success": "#34d399",
    "warning": "#fbbf24",
    "error": "#fb7185",
    "branches": ("#5ee1ff", "#34d399", "#fbbf24", "#fb7185", "#a5f3fc", "#78a2be", "#3ef0ff", "#64d2ff"),
}
GITHUB_DARK = ("#0d1117", "#161b22", "#21262d", "#e6edf3", "#8b949e", "#4493f8")


def _hue(colour: str) -> float:
    r, g, b = (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return colorsys.rgb_to_hls(r, g, b)[0] * 360


def test_huddy_soft_tokens():
    h = BY_ID["huddy"]
    assert {token: getattr(h, token) for token in SOFT} == {token: new for token, (_old, new) in SOFT.items()}
    assert "#ffffff" not in str(h.to_dict()).lower()  # template 1.1 V14
    g = BY_ID["github-dark"]  # GitHub Dark tokens are not part of the soft pass
    assert (g.background, g.surface, g.panel, g.foreground, g.muted, g.primary) == GITHUB_DARK
    # The 256-colour map is unchanged from 1.0.1/1.0.2 (Spec §2.3).
    assert FALLBACK_256["huddy"] == dict(bg=16, surface=234, panel=236, pane=24, focus=81, text=189, muted=103,
                                         up=85, warn=215, down=203)


def test_huddy_soft_hue_guard():
    h = BY_ID["huddy"]
    for token, (old, new) in SOFT.items():
        delta = abs(_hue(old) - _hue(new))
        assert min(delta, 360 - delta) <= 2.0, (token, old, new, _hue(old), _hue(new))
    for token, value in FROZEN.items():
        assert getattr(h, token) == value, token


def test_huddy_soft_contrast():
    """Every Spec §2 pair, with SSHush's own values: text 4.5:1, steps keep the panes distinct."""
    h = BY_ID["huddy"]
    bg, sf, pn = h.background, h.surface, h.panel
    text_pairs = {
        "foreground on background": (h.foreground, bg),
        "foreground on surface": (h.foreground, sf),
        "foreground on panel": (h.foreground, pn),
        "muted on background": (h.muted, bg),
        "muted on surface": (h.muted, sf),
        "muted on panel": (h.muted, pn),
        "secondary on background": (h.secondary, bg),
        "secondary on panel": (h.secondary, pn),
        "accent on background": (h.primary, bg),
        "accent on surface": (h.primary, sf),
        "accent on panel": (h.primary, pn),
        "text on accent": (bg, h.primary),
        "text on success": (bg, h.success),
        "text on warning": (bg, h.warning),
        "text on error": (bg, h.error),
        "success on surface": (h.success, sf),
        "warning on surface": (h.warning, sf),
        "error on surface": (h.error, sf),
        "branch 7 on background": (h.branches[6], bg),
        "branch 8 on background": (h.branches[7], bg),
    }
    low = {name: round(contrast(a, b), 2) for name, (a, b) in text_pairs.items() if contrast(a, b) < 4.5}
    assert not low, low
    assert round(contrast(bg, h.primary), 2) == 12.59  # Spec §3: #080e19 on #5ee1ff
    assert contrast(h.foreground, bg) == pytest.approx(12.21, abs=0.01)  # Spec §2.1
    assert contrast(sf, bg) >= 1.09 and contrast(pn, bg) >= 1.25 and contrast(pn, sf) > 1.1  # distinct panes
    for name, value in button_tokens(h).items():
        if name == "btn-disabled-text":  # 1.1.5: disabled labels are exempt from 4.5:1 and held at 3.2:1
            assert contrast(value, sf) >= 3.2 and contrast(value, bg) >= 3.2, (name, value)
        elif name.endswith("-text") or name.endswith("-text-hover"):
            assert contrast(value, sf) >= 4.5 and contrast(value, bg) >= 4.5, (name, value)


def test_selection_tokens_follow_the_rule():
    selection_tokens = getattr(themes, "selection_tokens", None)
    assert selection_tokens is not None, "themes.selection_tokens (template 1.1 §2.5) is missing"
    for palette in PALETTES:
        tokens = selection_tokens(palette)
        if palette.dark and contrast(palette.background, palette.primary) >= 4.5:
            assert tokens == {"block-cursor-foreground": palette.background, "block-cursor-background": palette.primary}
        else:
            # 1.1.5 (V2): every theme gets explicit cursor ink that is readable on the cursor fill
            assert set(tokens) == {"block-cursor-foreground", "block-cursor-background"}
            assert contrast(tokens["block-cursor-foreground"], tokens["block-cursor-background"]) >= 4.5
    assert selection_tokens(BY_ID["huddy"]) and selection_tokens(BY_ID["github-dark"])


def _screen_colours(app: SSHushApp, widget, row: int = 0, width: int | None = None) -> tuple[str, str]:
    """The most common (text, fill) of the visible characters on ``row`` of ``widget``, read from the composed screen
    (the rendered style, not the CSS)."""
    region = widget.region
    strip = app.screen._compositor.render_strips()[region.y + row]
    right = region.x + width if width else region.right
    seen: Counter = Counter()
    x = 0
    for seg in strip:
        for i, ch in enumerate(seg.text):
            if region.x <= x + i < right and ch.strip() and seg.style and seg.style.color and seg.style.bgcolor:
                seen[(seg.style.color.get_truecolor().hex.lower(), seg.style.bgcolor.get_truecolor().hex.lower())] += 1
        x += len(seg.text)
    assert seen, (widget, row)
    return seen.most_common(1)[0][0]


async def _settle(pilot, n: int = 3) -> None:
    for _ in range(n):
        await pilot.pause()


@pytest.mark.asyncio
@pytest.mark.parametrize("theme_id", ["huddy", "github-dark"])
async def test_selected_text_dark_on_accent(theme_id, tmp_path: Path, monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    state = tmp_path / "state"
    Backend(state, demo=True).set_theme(theme_id)
    p = BY_ID[theme_id]
    want = (p.background, p.primary)
    app = SSHushApp(state, demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot, 4)
        tabs = app.query_one("#main-tabs Tabs")
        active = tabs.query_one("Tab.-active")
        # Unfocused, the active tab keeps $foreground on the background.
        assert _screen_colours(app, active) == (p.foreground, p.background)
        # Focused view tab: $background text on the accent fill.
        tabs.focus()
        await _settle(pilot)
        assert _screen_colours(app, active) == want
        assert not active.styles.text_style.bold  # 1.0.1: focus is never bold
        # Focused device list row.
        listing = app.query_one("#device-list")
        listing.focus()
        if listing.index is None:
            listing.index = 0
        await _settle(pilot)
        assert _screen_colours(app, listing.highlighted_child) == want
        # Focused table cursor (Jobs).
        app.action_show_tab("tab-jobs")
        await _settle(pilot)
        table = app.query_one("#job-table")
        if table.row_count == 0:
            table.add_row("job-1", "demo", "done", "-")
        table.focus()
        table.move_cursor(row=0, column=0)
        await _settle(pilot)
        assert _screen_colours(app, table, row=1, width=4) == want
        # Highlighted menu option.
        app.set_focus(None)
        app.action_open_menu(2)
        await _settle(pilot)
        menu = app.screen.query_one("OptionList")
        assert _screen_colours(app, menu, row=menu.highlighted or 0) == want
