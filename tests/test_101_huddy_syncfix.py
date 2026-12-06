"""1.0.1: SyncDialog cancel/unmount race fix and App Design Template 1.0 (HUDdy default, unified GitHub Dark,
◆◇■□ glyphs, see-through dimmed dialogs, WCAG 4.5:1, force_truecolor before the App, 256/16-colour maps)."""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
from pathlib import Path

import pytest

from sshush import __version__
from sshush.backend import Backend, Preview
from sshush.remote import force_truecolor, truecolor
from sshush.settings import Settings
from sshush.themes import (
    BY_ID,
    DEFAULT,
    FALLBACK_256,
    button_tokens,
    contrast,
    fallback_colours,
    fallback_palette,
    get,
    resolve,
)
from sshush.ui.app import SSHushApp
from sshush.ui.dialogs import SyncDialog, ThemeModal
from sshush.ui.dlayout import HudCheckbox, check_mark, radio_mark

SRC = Path(__file__).resolve().parents[1] / "src" / "sshush"


async def _settle(pilot, n: int = 3) -> None:
    for _ in range(n):
        await pilot.pause()


def _sync_fixture(app, tmp_path):
    local = app.backend.add_device(
        display="here", origin_value="local", user="alice",
        endpoints=[{"host": "192.0.2.20", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    remote = app.backend.add_device(
        display="there", origin_value="remote", user="alice",
        endpoints=[{"host": "192.0.2.21", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
    )
    key = app.backend.generate_key("mesh", "alice@lab", passphrase=None, confirm_empty=True)
    return local, remote, key


def _fill(dialog, local, remote, key, tmp_path):
    dialog.query_one("#sync-src").value = local["id"]
    dialog.query_one("#sync-dst").value = remote["id"]
    dialog.query_one("#sync-key").value = key["id"]
    dialog.query_one("#sync-local").value = str(tmp_path)
    dialog.query_one("#sync-remote").value = "/tmp/box"


# ---- 1. SyncDialog cancel / unmount race --------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_preview_finishing_after_dismiss_never_touches_the_gone_dialog(tmp_path, monkeypatch):
    """Deterministic version of the 1.0.0 flake: the dry run is held until the dialog is gone, then released.
    The worker's late result must be dropped (no WorkerFailed / NoMatches), and the cancel event must be set."""
    release = threading.Event()
    seen: dict[str, object] = {}

    def held(self, **kwargs):
        cancel = kwargs.get("cancel")
        release.wait(5)
        seen["cancel_set"] = bool(cancel is not None and cancel.is_set())
        return Preview({}, "late result", True, "late", confirmation="APPROVE SYNC late")

    monkeypatch.setattr(Backend, "preview_sync", held)
    app = SSHushApp(tmp_path / "state", demo=False)
    async with app.run_test(size=(100, 32)) as pilot:
        await pilot.pause()
        local, remote, key = _sync_fixture(app, tmp_path)
        dialog = SyncDialog()
        app.push_screen(dialog)
        await _settle(pilot)
        _fill(dialog, local, remote, key, tmp_path)
        dialog.query_one("#sync-preview-btn").press()
        await _settle(pilot)
        workers = list(dialog.workers)
        dialog.query_one("#sync-cancel").press()
        await _settle(pilot)
        assert app.screen.__class__.__name__ != "SyncDialog"
        assert dialog._dialog_gone and dialog._cancel.is_set()
        release.set()
        for _ in range(50):
            if "cancel_set" in seen:
                break
            await asyncio.sleep(0.05)
        await _settle(pilot, 5)
        assert seen.get("cancel_set") is True
        assert all(w.state.name in {"CANCELLED", "SUCCESS"} for w in workers), [w.state for w in workers]
        # the app is still responsive
        await pilot.press("question_mark")
        await _settle(pilot)
        assert app.screen.__class__.__name__ == "HelpModal"
        await pilot.press("escape")
        await _settle(pilot)


@pytest.mark.asyncio
async def test_late_ui_updates_after_unmount_are_ignored(tmp_path):
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(100, 32)) as pilot:
        await pilot.pause()
        dialog = SyncDialog()
        app.push_screen(dialog)
        await _settle(pilot)
        assert dialog._alive()
        dialog._guarded(dialog._set, "#sync-preview", "live update")
        assert "live update" in str(dialog.query_one("#sync-preview").render())
        await pilot.press("escape")
        await _settle(pilot)
        assert not dialog._alive()  # Textual may keep is_mounted True on a popped screen; the flag guards it
        # from a worker thread and directly: both are silently dropped
        await asyncio.to_thread(dialog._ui, dialog._set, "#sync-preview", "late")
        await asyncio.to_thread(dialog._ui, dialog._show_preview, Preview({}, "late", True, "x"))
        dialog._guarded(dialog._set, "#sync-preview", "late")
        dialog._guarded(dialog._show_apply, "late")
        await _settle(pilot)
        assert app.screen.__class__.__name__ == "Screen"


def test_no_worker_thread_queries_the_dom_directly():
    """Every worker thread in dialogs.py hands UI work to ``_ui`` (guarded); none calls ``call_from_thread`` with a
    ``query_one`` evaluated in the thread (the 1.0.0 bug)."""
    text = (SRC / "ui" / "dialogs.py").read_text()
    assert "call_from_thread(self.query_one" not in text
    assert text.count("call_from_thread(") == 1  # only inside SSHushModal._ui


# ---- 2. Themes: HUDdy default, alias, one-time migration -----------------------------------------------------------
def test_huddy_and_github_dark_tokens_are_exact():
    h = BY_ID["huddy"]
    assert DEFAULT == "huddy" and h.name == "HUDdy"
    assert (h.background, h.surface, h.panel, h.primary, h.accent, h.secondary, h.foreground, h.muted,
            h.success, h.warning, h.error) == ("#080e19", "#0d192c", "#132643", "#5ee1ff", "#5ee1ff", "#94f1fb",
                                               "#c0d0da", "#78a2be", "#34d399", "#fbbf24", "#fb7185")  # 1.0.3 soft
    g = BY_ID["github-dark"]
    assert (g.background, g.surface, g.panel, g.primary, g.muted) == ("#0d1117", "#161b22", "#21262d", "#4493f8", "#8b949e")
    assert len(BY_ID) == 23


def test_huddy_and_legacy_alias_are_accepted(tmp_path):
    for raw in ("huddy", "HUDdy", "gods-eye-hud"):
        assert resolve(raw) == "huddy" and get(raw).id == "huddy"
        path = tmp_path / f"{raw}.json"
        path.write_text(json.dumps({"theme": raw, "theme_migrated_101": True}))
        assert Settings(path).load()["theme"] == "huddy"
    backend = Backend(tmp_path / "state", demo=False)
    assert backend.theme_id() == "huddy"  # fresh install
    assert backend.set_theme("gods-eye-hud") == "huddy"
    assert json.loads(backend.paths.settings_json.read_text())["theme"] == "huddy"
    assert resolve("no-such-theme") is None


def test_migration_runs_once_and_keeps_every_later_pick(tmp_path):
    state = tmp_path / "state"
    backend = Backend(state, demo=False)
    # a 1.0.0 settings file: a saved theme and no migration flag
    backend.paths.settings_json.write_text(json.dumps({"theme": "nord", "active_tab": "tab-keys"}))
    settings = Settings(backend.paths.settings_json)
    assert settings.load()["theme_migrated_101"] is False
    assert settings.migrate_theme() is True
    saved = json.loads(backend.paths.settings_json.read_text())
    assert saved["theme"] == "huddy" and saved["theme_migrated_101"] is True and saved["active_tab"] == "tab-keys"
    assert settings.migrate_theme() is False
    backend.set_theme("nord")
    for _ in range(3):
        assert Settings(backend.paths.settings_json).migrate_theme() is False
        assert Backend(state, demo=False).theme_id() == "nord"
    # a fresh install has nothing to migrate and no file is created
    fresh = Settings(tmp_path / "fresh" / "settings.json")
    assert fresh.migrate_theme() is False and not fresh.path.exists()


@pytest.mark.asyncio
async def test_tui_migrates_a_100_config_once_with_one_note_then_keeps_the_pick(tmp_path):
    state = tmp_path / "state"
    Backend(state, demo=False).paths.settings_json.write_text(json.dumps({"theme": "dracula"}))
    app = SSHushApp(state, demo=False)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        assert app.theme == "huddy"
        notes = [line for line in app._activity if "HUDdy" in line]
        assert len(notes) == 1 and "Themes" in notes[0]
        app.action_set_theme("github-dark")
        await _settle(pilot)
    again = SSHushApp(state, demo=False)
    async with again.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        assert again.theme == "github-dark"
        assert not [line for line in again._activity if "HUDdy" in line]


@pytest.mark.asyncio
async def test_fresh_tui_starts_on_huddy_without_a_note(tmp_path):
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        assert app.theme == "huddy" and app.current_theme.background.lower() == "#080e19"  # 1.0.3 soft
        assert not [line for line in app._activity if "HUDdy" in line]
        assert app.sub_title == __version__


@pytest.mark.asyncio
async def test_headless_app_keeps_exact_tokens_whatever_term(tmp_path, monkeypatch):
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("COLORTERM", raising=False)
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        assert app.current_theme.background.lower() == "#080e19"  # 1.0.3 soft
        assert app.get_theme("github-dark").background.lower() == "#0d1117"


# ---- 3. WCAG >= 4.5:1 ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("theme_id", ["huddy", "github-dark"])
def test_template_themes_meet_wcag_aa(theme_id):
    p = BY_ID[theme_id]
    pairs = {
        "text on bg/surface/panel": [(p.foreground, b) for b in (p.background, p.surface, p.panel)],
        "muted on bg/surface/panel (labels, inactive tabs, hints)": [(p.muted, b) for b in (p.background, p.surface, p.panel)],
        "primary on bg/surface/panel": [(p.primary, b) for b in (p.background, p.surface, p.panel)],
        "accent titles on bg/surface/panel (active tab marks)": [(p.accent, b) for b in (p.background, p.surface, p.panel)],
        "ok/warn/error on surface": [(c, p.surface) for c in (p.success, p.warning, p.error)],
        "status pills (bg on primary/success/warning/error)": [(p.background, c) for c in (p.primary, p.success, p.warning, p.error)],
        "menu brand / open menu (bg on primary/accent)": [(p.background, p.primary), (p.background, p.accent)],
    }
    tokens = button_tokens(p)
    pairs["button labels on bg/surface"] = [
        (tokens[f"btn-{r}-text"], b) for r in ("primary", "neutral", "dismiss", "danger") for b in (p.background, p.surface)
    ]
    pairs["disabled button labels on bg/surface"] = [(tokens["btn-disabled-text"], b) for b in (p.background, p.surface)]
    # 1.1.5: a disabled button's label is exempt from the 4.5:1 text rule (WCAG 1.4.3) and is held at 3.2:1 or more
    # (tests/test_116_polish.py checks it as drawn); every other pair stays at 4.5:1
    failures = [
        (name, f, b, round(contrast(f, b), 2))
        for name, items in pairs.items()
        for f, b in items
        if contrast(f, b) < (3.2 if name.startswith("disabled") else 4.5)
    ]
    assert not failures, failures


@pytest.mark.parametrize("theme_id", ["huddy", "github-dark"])
def test_256_colour_map_keeps_hierarchy_and_contrast(theme_id):
    c = fallback_colours(theme_id, "256")
    assert c is not None
    assert len({c["bg"], c["surface"], c["panel"]}) == 3  # background, surface and panel stay distinct
    for role in ("text", "muted", "focus"):
        assert contrast(c[role], c["surface"]) >= 4.5, role
    s16 = fallback_colours(theme_id, "standard")
    assert s16 is not None and len({s16["bg"], s16["surface"], s16["panel"]}) == 3
    assert fallback_palette(BY_ID[theme_id], "truecolor") == BY_ID[theme_id]
    assert fallback_palette(BY_ID["nord"], "256") == BY_ID["nord"]  # other themes keep nearest-colour
    assert set(FALLBACK_256) == {"huddy", "github-dark"}


# ---- 4. force_truecolor --------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "env,expect",
    [
        ({"TERM": "xterm-ghostty"}, True),  # Ghostty over ssh: TERM forwarded, COLORTERM stripped
        ({"TERM": "xterm-kitty"}, True),
        ({"TERM": "xterm-256color", "TERM_PROGRAM": "iTerm.app"}, True),
        ({"TERM": "xterm-256color", "TERM_PROGRAM": "WezTerm"}, True),
        ({"TERM": "xterm-truecolor"}, True),
        ({"TERM": "xterm-direct"}, True),
        ({"TERM": "xterm-256color"}, False),
        ({"TERM": "xterm-ghostty", "NO_COLOR": "1"}, False),
        ({"TERM": "dumb"}, False),
    ],
)
def test_force_truecolor_sets_colorterm_only_with_a_signal(env, expect):
    env = dict(env)
    assert force_truecolor(env) is expect
    assert (env.get("COLORTERM") == "truecolor") is expect


def test_force_truecolor_keeps_an_existing_value():
    env = {"TERM": "xterm-256color", "COLORTERM": "24bit"}
    assert force_truecolor(env) and env["COLORTERM"] == "24bit" and truecolor(env)


def test_run_tui_forces_truecolor_before_the_app_exists(monkeypatch, tmp_path):
    import sshush.ui.app as app_module

    monkeypatch.delenv("COLORTERM", raising=False)
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-ghostty")
    monkeypatch.setenv("SSH_CONNECTION", "127.0.0.1 50000 127.0.0.1 22")
    seen = {}

    class Probe:
        def __init__(self, state_dir, *, demo):
            from rich.console import Console

            seen["colorterm"] = os.environ.get("COLORTERM")
            seen["system"] = Console(force_terminal=True).color_system

        def run(self):
            seen["ran"] = True

    monkeypatch.setattr(app_module, "SSHushApp", Probe)
    app_module.run_tui(tmp_path / "state", demo=True)
    assert seen == {"colorterm": "truecolor", "system": "truecolor", "ran": True}


# ---- 5. Shared visual grammar ------------------------------------------------------------------------------------
def test_glyphs():
    assert (radio_mark(True), radio_mark(False), check_mark(True), check_mark(False)) == ("◆", "◇", "■", "□")


@pytest.mark.asyncio
async def test_menus_dialogs_and_checkboxes_use_template_glyphs(tmp_path):
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        themes_menu = next(i for i, m in enumerate(app.menus) if m.title == "Themes")
        app.action_open_menu(themes_menu)
        await _settle(pilot)
        rows = [str(r) for r in app.screen.rows() if r is not None]
        assert sum(r.lstrip().startswith("◆") for r in rows) == 1 and any("◆ HUDdy" in r for r in rows)
        assert sum(r.lstrip().startswith("◇") for r in rows) == 22
        await pilot.press("escape")
        await _settle(pilot)
        view = next(i for i, m in enumerate(app.menus) if m.title == "View")
        app.action_open_menu(view)
        await _settle(pilot)
        rows = [str(r) for r in app.screen.rows() if r is not None]
        assert any(r.lstrip().startswith(("■", "□")) for r in rows)
        assert not any(g in r for r in rows for g in ("✓", "●"))
        await pilot.press("escape")
        await _settle(pilot)
        app.push_screen(ThemeModal())
        await _settle(pilot)
        options = app.screen.query_one("#theme-options")
        prompts = [str(options.get_option_at_index(i).prompt) for i in range(options.option_count)]
        # 1.1.5 (D1, D2): HUDdy first and marked (default); the theme in use carries the tick; a blank row separates the groups
        named = [p for p in prompts if p.strip()]
        assert named[0].split()[0] == "✓" and "HUDdy (default) (current)" in named[0]
        assert sum("(current)" in p for p in named) == 1
        await pilot.press("escape")
        await _settle(pilot)
        boxes = list(app.query(HudCheckbox))
        assert boxes and all(str(b._button) in {"■", "□"} for b in boxes)
        box = boxes[0]
        before = str(box._button)
        box.toggle()
        await _settle(pilot)
        assert str(box._button) != before


@pytest.mark.asyncio
async def test_focus_is_never_bold(tmp_path):
    app = SSHushApp(tmp_path / "state", demo=True)
    async with app.run_test(size=(120, 40)) as pilot:
        await _settle(pilot)
        app.action_show_tab("tab-settings")
        await _settle(pilot)
        box = app.query_one("#ascii-toggle", HudCheckbox)
        box.focus()
        await _settle(pilot)
        assert not box.styles.text_style.bold
        for tab in app.query("#main-tabs Tabs Tab"):
            assert not tab.styles.text_style.bold


# ---- 6. Strict feature boundary ------------------------------------------------------------------------------------
def test_no_bloat_features_were_added():
    banned = re.compile(r"\b(news|markets?|globe|wikipedia|ticker|nuzehub)\b", re.IGNORECASE)
    hits = []
    for path in SRC.rglob("*.py"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if banned.search(line):
                hits.append(f"{path.name}:{n}: {line.strip()}")
    assert not hits, hits
