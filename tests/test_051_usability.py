"""0.5.2 usability audit: no dead ends, no loops. Real (non-demo) state, simulated discovery.

Not a Mac run: discovery is injected in a macOS shape.
"""

from __future__ import annotations

import pytest
from textual.widgets import Input, Static, TextArea

from sshush.ui.app import SSHushApp
from sshush.ui.dialogs import DeviceForm, DiscoverDialog, RemoveDevice
from tests.test_rc3_acceptance import _settle
from tests.test_rc7_fresh_state import EN0, _open_discover, _set, fresh  # noqa: F401

SIZES = [(120, 40), (80, 24), (70, 24)]


def _t(screen, wid: str) -> str:
    return str(screen.query_one(wid, Static).render())


def _visible(screen, wid: str) -> bool:
    w = screen.query_one(wid)
    return w.display and w.region.height > 0


async def _approve_en0(pilot, screen):
    await _set(pilot, "#discover-index", str(EN0))
    await _set(pilot, "#discover-confirm", "APPROVE en0 192.0.2.0/24")
    await pilot.click("#discover-enable")
    await _settle(pilot)


@pytest.mark.asyncio
@pytest.mark.parametrize("size", SIZES)
async def test_exact_user_sequence_no_loop(fresh, size):  # noqa: F811
    """User approved [4]/[5] en0, then typed 192.0.2.214 into the approval field."""
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        screen = await _open_discover(pilot)
        await _approve_en0(pilot, screen)
        assert screen.query_one("#discover-confirm", Input).value == ""
        assert "en0 192.0.2.0/24 is approved" in _t(screen, "#discover-required")
        assert screen.focused is screen.query_one("#discover-check-addr")
        assert _visible(screen, "#discover-revoke") and _visible(screen, "#discover-close")
        # The exact mistake: an address in the approval field.
        assert not screen.query_one("#discover-enable").display  # Revoke replaces Approve
        await _set(pilot, "#discover-confirm", "192.0.2.214")
        await pilot.press("enter")
        await _settle(pilot)
        status = _t(screen, "#discover-status")
        assert "does not match" not in status
        assert "Checked as an address" in status and "192.0.2.214" in status
        assert screen.query_one("#discover-check-addr", Input).value == "192.0.2.214"
        # Long wrapped messages must not push the action row off screen (found at 70x24).
        dialog = screen.query_one("#discover-dialog").region
        for wid in ("#discover-confirm", "#discover-check-addr", "#discover-revoke", "#discover-close"):
            region = screen.query_one(wid).region
            assert region.height > 0 and region.bottom <= dialog.bottom - 1, wid
        assert [(p.interface, p.cidr) for p in app.backend.policy().enabled] == [("en0", "192.0.2.0/24")]
        # Approving again is a no-op with a forward step, not an error.
        screen.query_one("#discover-confirm", Input).focus()
        await pilot.press("enter")
        await _settle(pilot)
        assert "already approved" in _t(screen, "#discover-status")
        # Done always closes.
        await pilot.click("#discover-close")
        await _settle(pilot)
        assert not isinstance(app.screen, DiscoverDialog)


@pytest.mark.asyncio
@pytest.mark.parametrize("size", SIZES)
async def test_revoke_and_escape(fresh, size):  # noqa: F811
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        screen = await _open_discover(pilot)
        assert not screen.query_one("#discover-revoke").display
        await _approve_en0(pilot, screen)
        await pilot.click("#discover-revoke")
        await _settle(pilot)
        assert "Revoked" in _t(screen, "#discover-status")
        assert app.backend.policy().enabled == ()
        assert not screen.query_one("#discover-revoke").display
        await pilot.press("escape")
        await _settle(pilot)
        assert not isinstance(app.screen, DiscoverDialog)


@pytest.mark.asyncio
async def test_repeated_mismatch_gets_new_guidance_and_enter_keys(fresh):  # noqa: F811
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        screen = await _open_discover(pilot)
        await pilot.click("#discover-enable")
        await _settle(pilot)
        assert "Pick a prefix first" in _t(screen, "#discover-status")
        await _set(pilot, "#discover-index", str(EN0))
        await pilot.press("enter")
        await _settle(pilot)
        assert screen.focused is screen.query_one("#discover-confirm")
        await pilot.press("enter")
        await _settle(pilot)
        assert "Type the approval line" in _t(screen, "#discover-status")
        await _set(pilot, "#discover-confirm", "approve en0 192.0.2.0/24")
        await pilot.press("enter")
        await _settle(pilot)
        first = _t(screen, "#discover-status")
        assert "Type exactly: APPROVE en0 192.0.2.0/24" in first
        await pilot.press("enter")
        await _settle(pilot)
        second = _t(screen, "#discover-status")
        assert second != first and "Same text as before" in second
        assert app.backend.policy().enabled == ()
        # An APPROVE line typed into Check address is moved, not evaluated as an address.
        await _set(pilot, "#discover-check-addr", "APPROVE en0 192.0.2.0/24")
        await pilot.press("enter")
        await _settle(pilot)
        assert screen.query_one("#discover-confirm", Input).value == "APPROVE en0 192.0.2.0/24"
        await _set(pilot, "#discover-check-addr", "")
        await pilot.click("#discover-check")
        await _settle(pilot)
        assert "address" in _t(screen, "#discover-status").lower()


@pytest.mark.asyncio
@pytest.mark.parametrize("size", SIZES)
async def test_device_form_error_keeps_data_and_success_advances(fresh, size):  # noqa: F811
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=size) as pilot:
        await _settle(pilot)
        app.action_new_device()
        await _settle(pilot)
        form = app.screen
        assert isinstance(form, DeviceForm)
        form.query_one("#dev-name", Input).value = "lab"
        form.query_one("#dev-user", Input).value = "alice"
        form.query_one("#dev-origin", Input).value = "sideways"
        form.query_one("#dev-endpoints", TextArea).text = "192.0.2.20 22 ipv4 -"
        form.query_one("#dev-save").press()
        await _settle(pilot)
        assert app.screen is form
        assert "Not saved." in _t(form, "#dev-error") and "origin" in _t(form, "#dev-error").lower()
        form.query_one("#dev-endpoints", TextArea).text = "192.0.2.20 22"
        form.query_one("#dev-save").press()
        await _settle(pilot)
        assert "for example 192.0.2.20 22 ipv4 -" in _t(form, "#dev-error")
        form.query_one("#dev-endpoints", TextArea).text = "192.0.2.20 22 ipv4 -"
        form.query_one("#dev-save").press()
        await _settle(pilot)
        assert "Not saved." in _t(form, "#dev-error") and "Fix it" in _t(form, "#dev-error")
        assert form.query_one("#dev-name", Input).value == "lab"
        form.query_one("#dev-origin", Input).value = "remote"
        form.query_one("#dev-save").press()
        await _settle(pilot)
        assert not isinstance(app.screen, DeviceForm)
        assert [d["display_name"] for d in app.backend.inventory.list_devices()] == ["lab"]
        assert "Enrollment" in _t(app.screen, "#inventory-detail")


@pytest.mark.asyncio
async def test_no_selection_and_remove_mismatch(fresh):  # noqa: F811
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=(80, 24)) as pilot:
        await _settle(pilot)
        app.action_edit_device()
        await _settle(pilot)
        assert "No device selected" in _t(app.screen, "#inventory-detail")
        app.action_remove_device()
        await _settle(pilot)
        assert "No device selected" in _t(app.screen, "#inventory-detail")
        app.backend.add_device(
            display="lab", origin_value="remote", user="alice",
            endpoints=[{"host": "192.0.2.20", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        )
        await app.refresh_all()
        app.action_remove_device()
        await _settle(pilot)
        dlg = app.screen
        assert isinstance(dlg, RemoveDevice)
        dlg.query_one("#remove-confirm", Input).value = "Lab"
        dlg.query_one("#remove-do").press()
        await _settle(pilot)
        assert "Type the display name exactly: lab" in _t(dlg, "#remove-error")
        await pilot.press("escape")
        await _settle(pilot)
        assert not isinstance(app.screen, RemoveDevice)
        assert len(app.backend.inventory.list_devices()) == 1


@pytest.mark.asyncio
async def test_no_banner_no_demo_marker(fresh):  # noqa: F811
    app = SSHushApp(fresh, demo=False)
    async with app.run_test(size=(70, 24)) as pilot:
        await _settle(pilot)
        assert not app.query("#banner")
        assert "DEMO" not in str(app.query_one("#menubar").render())
        assert app.sub_title == __import__("sshush").__version__


def test_cli_has_no_demo_flag(capsys):
    from sshush.cli import build_parser

    assert "--demo" not in build_parser().format_help()
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--demo", "tui"])
