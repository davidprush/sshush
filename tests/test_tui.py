from __future__ import annotations

import base64
import struct

import pytest

from sshush.themes import BY_ID, NAMES, PALETTES, contrast_ratio
from sshush.ui.app import SSHushApp


def _host_key() -> str:
    blob = struct.pack(">I", 11) + b"ssh-ed25519" + struct.pack(">I", 32) + (b"\x44" * 32)
    return f"ssh-ed25519 {base64.b64encode(blob).decode()} host"


@pytest.mark.asyncio
async def test_add_device_preview_modal_and_narrow(tmp_path):
    app = SSHushApp(tmp_path / "state", demo=False)
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        # 0.5.2: no banner row; real state shows no DEMO badge.
        assert not pilot.app.query("#banner")
        bar = str(pilot.app.query_one("#menubar").render())
        assert bar.startswith(" SSHush") and "DEMO" not in bar
        await pilot.press("n")
        await pilot.pause()
        assert pilot.app.screen.__class__.__name__ == "DeviceForm"
        await pilot.click("#dev-save")
        await pilot.pause()
        assert "validation" in str(pilot.app.screen.query_one("#dev-error").render())
        pilot.app.screen.query_one("#dev-name").value = "lab mac"
        pilot.app.screen.query_one("#dev-user").value = "alice"
        pilot.app.screen.query_one("#dev-origin").value = "remote"
        pilot.app.screen.query_one("#dev-endpoints").text = "192.0.2.10 22 ipv4 -"
        pilot.app.screen.query_one("#dev-save").press()
        await pilot.pause()
        if pilot.app.screen.__class__.__name__ == "DeviceForm":
            raise AssertionError(str(pilot.app.screen.query_one("#dev-error").render()))
        devices = pilot.app.backend.inventory.list_devices()
        assert len(devices) == 1
        assert devices[0]["display_name"] == "lab mac"
        assert devices[0]["id"].startswith("dev_")
        await pilot.press("3")
        await pilot.pause()
        from sshush.keys import parse_public_key

        key = _host_key()
        fingerprint = parse_public_key(key).fingerprint
        pilot.app.query_one("#fp-input").value = fingerprint
        await pilot.click("#fp-commit")
        pilot.app.query_one("#paste-key").text = key
        await pilot.click("#enroll-preview")
        await pilot.pause()
        body = str(pilot.app.query_one("#preview-body").render())
        assert (
            "not" in body.lower()
            or "refused" in body.lower()
            or "policy" in body.lower()
            or "pinned" in body.lower()
        )
        assert not (
            pilot.app.backend.paths.known_hosts.exists()
            and fingerprint in pilot.app.backend.paths.known_hosts.read_text()
        )
        await pilot.press("n")
        await pilot.pause()
        await pilot.press("q")
        await pilot.pause()
        assert pilot.app.screen.__class__.__name__ == "DeviceForm"
        await pilot.press("escape")
        await pilot.pause()
        assert pilot.app.screen.__class__.__name__ != "DeviceForm"
        await pilot.press("question_mark")
        await pilot.pause()
        help_body = str(pilot.app.screen.query_one("#help-body").render())
        assert __import__("sshush").__version__ in help_body and "core release" not in help_body.lower() and "not production" not in help_body.lower()
        assert "not in this release" in help_body.lower()
        assert "not verified" in help_body.lower()
        assert "llm" in help_body.lower()
        await pilot.press("escape")
        await pilot.pause()

    narrow = SSHushApp(tmp_path / "state", demo=False)
    async with narrow.run_test(size=(60, 24)) as pilot:
        await pilot.pause()
        pilot.app.action_show_tab("tab-inventory")  # the earlier session saved another tab
        await pilot.pause()
        assert pilot.app.query_one("#sidebar").display is True  # 1.1.4 (V3): stacked above the details
        assert pilot.app.query_one("#body").has_class("stacked")
        await pilot.press("b")
        await pilot.pause()
        assert pilot.app.query_one("#sidebar").display is False


@pytest.mark.asyncio
async def test_all_themes_and_settings_persist(tmp_path):
    app = SSHushApp(tmp_path / "state", demo=False)
    async with app.run_test(size=(110, 36)) as pilot:
        await pilot.pause()
        assert pilot.app.theme == "huddy"  # 1.0.1: HUDdy default
        seen = []
        for _palette in PALETTES:
            await pilot.press("t")
            await pilot.pause()
            seen.append(pilot.app.theme)
        assert set(seen) == set(NAMES)
        for theme_id in NAMES:
            pilot.app._apply_theme(theme_id)
            assert pilot.app.theme == theme_id
            assert pilot.app.get_theme(theme_id).background == BY_ID[theme_id].background
            assert contrast_ratio(BY_ID[theme_id].foreground, BY_ID[theme_id].background) >= 4.5
        await pilot.press("T")
        await pilot.pause()
        assert pilot.app.screen.__class__.__name__ == "ThemeModal"
        options = pilot.app.screen.query_one("#theme-options")
        options.highlighted = options.get_option_index("nord")  # 1.1.5 (D2): HUDdy first, so look the row up
        await pilot.press("enter")
        await pilot.pause()
        assert pilot.app.theme == "nord"
        await pilot.press("6")
        await pilot.pause()
        pilot.app.query_one("#color-mode").value = "standard"
        pilot.app.query_one("#ascii-toggle").value = True
        pilot.app.query_one("#save-appearance").press()
        await pilot.pause()
        assert pilot.app.ansi_color is True

    again = SSHushApp(tmp_path / "state", demo=False)
    async with again.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        assert pilot.app.theme == "nord"
        saved = pilot.app.backend.settings.load()
        assert saved["theme"] == "nord"
        assert saved["ascii"] is True
        assert saved["color_mode"] == "standard"


@pytest.mark.asyncio
async def test_demo_banner_stays_untested(tmp_path):
    app = SSHushApp(tmp_path / "demo", demo=True)
    async with app.run_test(size=(110, 36)) as pilot:
        await pilot.pause()
        assert not pilot.app.query("#banner")
        detail = str(pilot.app.query_one("#inventory-detail").render())
        assert "UNTRUSTED" in detail or "untrusted" in detail
        assert "VERIFIED" not in detail
        await pilot.press("4")
        await pilot.pause()
        pilot.app.query_one("#key-purpose").value = "mesh"
        pilot.app.query_one("#key-comment").value = "demo@example"
        await pilot.click("#key-generate-open")
        await pilot.pause()
        assert pilot.app.backend.inventory.list_user_keys() == []
        jobs = pilot.app.backend.jobs.list_jobs()
        assert jobs and jobs[-1]["status"] == "blocked"
        assert jobs[-1]["success"] is False
