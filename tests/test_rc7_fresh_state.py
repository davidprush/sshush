"""0.5.0rc7: fresh live (non-demo) state flows through the real UI.

Reproduces the rc5 Ghostty checklist report: Discover approval was unclear,
Topology was blank, and key generation was believed to need approval.
Discovery is injected (macOS-shaped); this is not a Mac run.
"""

from __future__ import annotations

import hashlib
import ipaddress
import stat
import sys
from pathlib import Path

import pytest
from textual.widgets import Button, Input, Static

from sshush.discover import Discovery, MainRoute, Prefix
from sshush.ui.app import SSHushApp
from sshush.ui.dialogs import DiscoverDialog
from tests.test_rc3_acceptance import _choose_menu_item, _open_menu_by_mouse, _settle

_ROWS = [
    ("lo0", "127.0.0.0/8", False, "127.0.0.1"),
    ("lo0", "::1/128", False, "::1"),
    ("lo0", "fe80::/64", True, "fe80::1"),
    ("en0", "fe80::/64", True, "fe80::2"),
    ("en0", "192.0.2.0/24", False, "192.0.2.214"),
    ("en0", "fd15:1fdf:5327:4d46::/64", False, "fd15:1fdf:5327:4d46::1"),
    ("utun0", "fe80::/64", True, "fe80::3"),
    ("utun1", "fe80::/64", True, "fe80::4"),
    ("awdl0", "fe80::/64", True, "fe80::5"),
    ("llw0", "fe80::/64", True, "fe80::6"),
    ("en0", "2600:1700:aaaa:bbbb::/64", False, "2600:1700:aaaa:bbbb::5"),
]
DISC = Discovery("ifconfig (simulated macOS 27)", tuple(Prefix(*row) for row in _ROWS))
EN0 = 4


@pytest.fixture
def fresh(tmp_path, monkeypatch):
    monkeypatch.setattr("sshush.backend.discover_host", lambda: DISC)
    monkeypatch.setattr("sshush.policy.discover_host", lambda: DISC)
    # Linux route evidence for the simulated LAN, so "allowed" can be shown too.
    monkeypatch.setattr(
        "sshush.policy.current_linux_routes",
        lambda: [MainRoute("en0", ipaddress.ip_network("192.0.2.0/24"), False, on_link=True)],
    )
    return tmp_path / "state"


def _text(screen, wid: str) -> str:
    return str(screen.query_one(wid, Static).render())


async def _open_discover(pilot):
    await _open_menu_by_mouse(pilot, "Network")
    await _choose_menu_item(pilot, "Discover interfaces")
    assert isinstance(pilot.app.screen, DiscoverDialog)
    return pilot.app.screen


async def _set(pilot, wid: str, text: str):
    box = pilot.app.screen.query_one(wid, Input)
    box.focus()
    box.value = ""
    for ch in text:
        await pilot.press("space" if ch == " " else ch)
    await _settle(pilot)


@pytest.mark.asyncio
@pytest.mark.parametrize("size", [(80, 24), (70, 24)])
async def test_users_discover_flow_reproduced_then_fixed(fresh, size):
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        screen = await _open_discover(pilot)
        listing = _text(screen, "#discover-body")
        assert "[10] en0 2600:1700:aaaa:bbbb::/64 IPv6" in listing
        assert "Approved: none yet" in listing
        # The user's flow: index 10, then the placeholder text typed literally.
        await _set(pilot, "#discover-index", "10")
        assert "type exactly: APPROVE en0 2600:1700:aaaa:bbbb::/64" in _text(screen, "#discover-required")
        await _set(pilot, "#discover-confirm", "APPROVE iface cidr")
        await pilot.click("#discover-enable")
        await _settle(pilot)
        # rc6 replaced the list with the error. Now the list stays and the error is inline.
        assert _text(screen, "#discover-body") == listing
        status = _text(screen, "#discover-status")
        assert "does not match" in status and "APPROVE en0 2600:1700:aaaa:bbbb::/64" in status
        assert app.backend.policy().enabled == ()
        # Index and confirmation typed into one field is refused clearly.
        await _set(pilot, "#discover-index", "10 APPROVE")
        assert "No prefix number" in _text(screen, "#discover-required")
        # Pick the IPv4 LAN, type the exact line shown, enable.
        await _set(pilot, "#discover-index", str(EN0))
        assert "type exactly: APPROVE en0 192.0.2.0/24" in _text(screen, "#discover-required")
        assert screen.query_one("#discover-pick").value == EN0
        await _set(pilot, "#discover-confirm", "APPROVE en0 192.0.2.0/24")
        await pilot.click("#discover-enable")
        await _settle(pilot)
        assert "Approved en0 192.0.2.0/24" in _text(screen, "#discover-status")
        after = _text(screen, "#discover-body")
        assert "[4] en0 192.0.2.0/24 IPv4  APPROVED" in after
        assert "Approved: en0 192.0.2.0/24" in after
        assert [(p.interface, p.cidr) for p in app.backend.policy().enabled] == [("en0", "192.0.2.0/24")]
        assert screen.query_one("#discover-confirm", Input).value == ""
        # 1.1.1.1 is denied with a reason; nothing is sent.
        await _set(pilot, "#discover-check-addr", "1.1.1.1")
        await pilot.click("#discover-check")
        await _settle(pilot)
        denied = _text(screen, "#discover-status")
        assert denied.startswith("1.1.1.1: DENIED") and "No packets were sent" in denied
        if sys.platform.startswith("linux"):
            await _set(pilot, "#discover-check-addr", "192.0.2.20")
            await pilot.click("#discover-check")
            await _settle(pilot)
            assert _text(screen, "#discover-status").startswith("192.0.2.20: ALLOWED via en0 192.0.2.0/24")
        # Controls stay inside the dialog and clickable at this size.
        dialog = screen.query_one("#discover-dialog").region
        for wid in ("#discover-index", "#discover-pick", "#discover-confirm", "#discover-check-addr",
                    "#discover-check", "#discover-revoke", "#discover-close"):
            region = screen.query_one(wid).region
            assert region.height > 0 and region.bottom <= dialog.bottom and region.right <= dialog.right, wid
        await pilot.click("#discover-close")
        await _settle(pilot)
        assert app.screen.__class__.__name__ == "Screen"


@pytest.mark.asyncio
async def test_dropdown_pick_shows_required_text_and_no_autofill(fresh):
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await _settle(pilot)
        screen = await _open_discover(pilot)
        screen.query_one("#discover-pick").value = 5
        await _settle(pilot)
        assert screen.query_one("#discover-index", Input).value == "5"
        assert "APPROVE en0 fd15:1fdf:5327:4d46::/64" in _text(screen, "#discover-required")
        assert screen.query_one("#discover-confirm", Input).value == ""  # never auto-filled
        await pilot.click("#discover-enable")
        await _settle(pilot)
        assert "Type the approval line" in _text(screen, "#discover-status")
        assert app.backend.policy().enabled == ()


@pytest.mark.asyncio
async def test_demo_discover_refuses_with_inline_reason(fresh):
    app = SSHushApp(fresh.parent / "demo", demo=True)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        screen = await _open_discover(pilot)
        await _set(pilot, "#discover-index", str(EN0))
        await _set(pilot, "#discover-confirm", "APPROVE en0 192.0.2.0/24")
        await pilot.click("#discover-enable")
        await _settle(pilot)
        assert "demo" in _text(screen, "#discover-status").lower()
        assert "[0] lo0" in _text(screen, "#discover-body")


@pytest.mark.asyncio
async def test_topology_empty_state_then_device(fresh):
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        await pilot.press("2")
        await _settle(pilot)
        canvas = str(app.query_one("#mesh-canvas", Static).render())
        assert "No devices yet" in canvas and "Inventory" in canvas
        app.backend.add_device(
            display="lab", origin_value="remote", user="alice",
            endpoints=[{"host": "192.0.2.20", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        )
        await app.refresh_all()
        await _settle(pilot)
        canvas = str(app.query_one("#mesh-canvas", Static).render())
        assert "No devices yet" not in canvas and "lab" in canvas


@pytest.mark.asyncio
async def test_protected_key_generation_needs_no_network_approval(fresh, tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(parents=True)
    (home / ".ssh" / "config").write_text("Host x\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(home))

    def digest() -> str:
        h = hashlib.sha256()
        for item in sorted((home / ".ssh").rglob("*")):
            h.update(str(item).encode())
            if item.is_file():
                h.update(item.read_bytes())
        return h.hexdigest()

    before = digest()
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        assert app.backend.policy().enabled == ()
        await pilot.press("4")
        await _settle(pilot)
        secret = "rc7 fixture phrase"
        for wid, value in (("#key-purpose", "mesh"), ("#key-comment", "me@mac"),
                           ("#key-pass", secret), ("#key-pass-again", secret)):
            app.query_one(wid, Input).value = value
        app.query_one("#key-generate", Button).press()
        for _ in range(40):
            await pilot.pause()
            if "Generated" in str(app.query_one("#key-error", Static).render()):
                break
        message = str(app.query_one("#key-error", Static).render())
        assert "Generated protected key SHA256:" in message, message
        assert "(mode 0600)" in message and "~/.ssh was not touched" in message
        assert secret not in message
        private = Path(app.backend.inventory.list_user_keys()[0]["private_path"])
        assert stat.S_IMODE(private.stat().st_mode) == 0o600
        assert str(private) in message and str(private).startswith(str(fresh))
        assert app.query_one("#key-pass", Input).value == ""
        assert app.backend.policy().enabled == ()
    assert digest() == before


@pytest.mark.asyncio
async def test_fresh_state_buttons_explain_instead_of_dead_ending(fresh):
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=(100, 30)) as pilot:
        await _settle(pilot)
        checks = [
            ("3", "#enroll-preview", "#preview-body"),
            ("2", "#check-preview", "#check-preview-body"),
            ("4", "#local-key-preview", "#key-error"),
        ]
        for key, button, out in checks:
            await pilot.press(key)
            await _settle(pilot)
            before = str(app.query_one(out, Static).render())
            app.query_one(button, Button).press()
            await _settle(pilot)
            after = str(app.query_one(out, Static).render())
            assert after and after != before, (button, after)
            assert app.is_running
