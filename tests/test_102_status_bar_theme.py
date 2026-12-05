"""1.0.2: the status bar's THEME label and every chip follow the active theme, however it was changed.

Paths covered: startup with a saved theme, a settings file written directly (canonical id and the legacy
``gods-eye-hud`` alias), the alias through ``sshush themes set``/backend, the Themes menu action, the t hotkey, the
Settings dropdown and a direct ``app.theme`` assignment (what Textual's command palette does).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from rich.color import Color

from sshush.backend import Backend
from sshush.themes import get
from sshush.ui.app import SSHushApp

HUDDY_CYAN = Color.parse("#5ee1ff")


async def _settle(pilot, n: int = 4) -> None:
    for _ in range(n):
        await pilot.pause()


def _hex(colour) -> str:
    if hasattr(colour, "get_truecolor"):  # Rich colour
        return colour.get_truecolor().hex.lower()
    return str(colour.hex)[:7].lower()  # Textual colour


def _status(app: SSHushApp) -> tuple[str, set[str], set[str]]:
    """(plain text, chip background colours, chip foreground colours) of the two-row status bar."""
    rendered = app.query_one("#hud").render()  # a Textual Content (or a Rich Text) with styled spans
    backs: set[str] = set()
    fores: set[str] = set()
    for span in rendered.spans:
        style = span.style
        if isinstance(style, str):
            style = app.console.get_style(style)
        back = getattr(style, "background", None) or getattr(style, "bgcolor", None)
        fore = getattr(style, "foreground", None) or getattr(style, "color", None)
        if back is not None:
            backs.add(_hex(back))
            if fore is not None:
                fores.add(_hex(fore))
    return rendered.plain, backs, fores


def _assert_follows(app: SSHushApp, theme_id: str) -> None:
    assert app.theme == theme_id
    plain, backs, fores = _status(app)
    name = get(theme_id).name
    assert f" THEME  {name} " in plain, plain
    theme = app.current_theme
    assert backs == {_hex(Color.parse(theme.primary))}, (theme_id, backs)
    assert fores == {_hex(Color.parse(theme.background))}, (theme_id, fores)
    if theme_id != "huddy":
        assert _hex(HUDDY_CYAN) not in backs | fores, (theme_id, backs, fores)
        assert "HUDdy" not in plain


def _write_settings(state: Path, raw: dict) -> None:
    path = state / "settings.json"
    path.write_text(json.dumps(raw), encoding="utf-8")
    os.chmod(path, 0o600)


@pytest.mark.asyncio
async def test_status_bar_theme_label_and_chips_follow_active_theme(tmp_path):
    # 1. Startup with a saved theme (as written by the Settings dropdown or `sshush themes set github-dark`).
    state = tmp_path / "saved"
    Backend(state, demo=True).set_theme("github-dark")
    app = SSHushApp(state, demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        _assert_follows(app, "github-dark")
        assert app.backend.settings.load()["theme"] == "github-dark"  # never switched or overwritten at startup

        # 2. Themes menu (its radio items run this action).
        await app.run_action("set_theme('huddy')")
        await _settle(pilot)
        _assert_follows(app, "huddy")
        await app.run_action("set_theme('github-dark')")
        await _settle(pilot)
        _assert_follows(app, "github-dark")

        # 3. The t hotkey (next theme).
        await pilot.press("t")
        await _settle(pilot)
        assert app.theme != "github-dark"
        _assert_follows(app, app.theme)

        # 4. The Settings dropdown.
        app.query_one("#theme-select").value = "github-dark"
        await _settle(pilot)
        _assert_follows(app, "github-dark")
        assert app.backend.settings.load()["theme"] == "github-dark"

        # 5. A direct theme change, as Textual's command palette makes it.
        app.theme = "huddy"
        await _settle(pilot)
        _assert_follows(app, "huddy")
        app.theme = "github-dark"
        await _settle(pilot)
        _assert_follows(app, "github-dark")

    # 6. A settings file written directly: canonical id, then the legacy alias.
    direct = tmp_path / "direct"
    Backend(direct, demo=True)
    _write_settings(direct, {"theme": "github-dark", "theme_migrated_101": True})
    app = SSHushApp(direct, demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        _assert_follows(app, "github-dark")
    _write_settings(direct, {"theme": "gods-eye-hud", "theme_migrated_101": True})
    app = SSHushApp(direct, demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        _assert_follows(app, "huddy")

    # 7. The alias through the backend (`sshush themes set gods-eye-hud`), from a GitHub Dark state.
    alias = tmp_path / "alias"
    backend = Backend(alias, demo=True)
    backend.set_theme("github-dark")
    backend.set_theme("gods-eye-hud")
    app = SSHushApp(alias, demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        _assert_follows(app, "huddy")
