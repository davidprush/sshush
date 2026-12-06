"""End-to-end through the real TUI against a disposable sshd. Skips if sshd is absent.

Everything is driven by key presses and clicks: menus, dialogs, typing,
Select choices via keyboard, and buttons. Outcomes are read from the state
directory, not from widget existence.
"""

from __future__ import annotations

import json
import os
import socket
import stat

import pytest
from textual.widgets import Input, Select, Static

from sshush.keys import parse_public_key
from sshush.ui.app import SSHushApp
from tests.sshd_fixture import Sshd, local_address, sshd_binary

pytestmark = pytest.mark.skipif(not sshd_binary(), reason="sshd is not available")


async def type_into(pilot, selector: str, text: str) -> None:
    widget = pilot.app.screen.query_one(selector)
    widget.focus()
    await pilot.pause()
    if isinstance(widget, Input):
        widget.value = ""
    for ch in text:
        await pilot.press(ch if ch != " " else "space")
    await pilot.pause()


async def choose(pilot, selector: str, value: str) -> None:
    """Pick a Select option with the keyboard: focus, Enter, arrows, Enter."""
    select = pilot.app.screen.query_one(selector, Select)
    select.focus()
    await pilot.pause()
    await pilot.press("enter")
    await pilot.pause()
    values = [opt[1] for opt in select._options]
    target = values.index(value)
    overlay = select.query_one("SelectOverlay")
    for _ in range(len(values) + 2):
        if overlay.highlighted == target:
            break
        await pilot.press("down")
        await pilot.pause()
    await pilot.press("enter")
    await pilot.pause()
    assert select.value == value


async def click(pilot, selector: str) -> None:
    await pilot.click(selector)
    await pilot.pause()


async def wait_for(pilot, predicate, seconds: float = 20.0) -> None:
    for _ in range(int(seconds * 10)):
        await pilot.pause(0.1)
        if predicate():
            return
    raise AssertionError("timed out waiting for the UI: " + " | ".join(str(w.render()) for w in pilot.app.screen.query("#key-error, #check-status, #preview-body, #dev-error, #discover-body")))


def status(app, selector: str) -> str:
    return str(app.screen.query_one(selector, Static).render())


@pytest.mark.asyncio
async def test_full_retained_flow_through_the_tui(tmp_path, monkeypatch):
    state = tmp_path / "state"
    app = SSHushApp(state, demo=False)
    target = local_address(app.backend)
    if target is None:
        pytest.skip("no bindable non-loopback IPv4 interface")
    index, iface, cidr, address = target
    server_root = tmp_path / "sshd"
    server_root.mkdir()
    server: Sshd | None = None
    try:
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            # Discovery from Keys through the real menu keys, then approve the prefix.
            await pilot.press("4")
            await pilot.pause()
            assert app.query_one("#main-tabs").active == "tab-keys"
            await click(pilot, "#key-purpose")
            await pilot.press("alt+k")
            await pilot.pause()
            assert app.screen.__class__.__name__ == "MenuScreen"
            await pilot.press("enter")
            await wait_for(pilot, lambda: app.screen.__class__.__name__ == "DiscoverDialog")
            assert app.query_one("#main-tabs").active == "tab-keys"
            await type_into(pilot, "#discover-index", str(index))
            await type_into(pilot, "#discover-confirm", f"APPROVE {iface} {cidr}")
            await click(pilot, "#discover-enable")
            policy = json.loads((state / "policy.json").read_text()) if (state / "policy.json").exists() else {}
            assert cidr in json.dumps(policy), status(app, "#discover-body")
            await pilot.press("escape")
            await pilot.pause()
            assert app.screen.__class__.__name__ != "DiscoverDialog"
            assert app.query_one("#main-tabs").active == "tab-keys"
            assert app.focused is not None and app.focused.id == "key-purpose"

            # Keys: empty protected passphrase refused without a record; then both kinds.
            await type_into(pilot, "#key-comment", "alice@lab")
            await type_into(pilot, "#key-purpose", "prot")
            await click(pilot, "#key-generate")
            assert "both fields" in status(app, "#key-error")
            assert app.backend.inventory.list_user_keys() == []
            await type_into(pilot, "#key-purpose", "prot")
            await type_into(pilot, "#key-pass", "correct horse 1")
            await type_into(pilot, "#key-pass-again", "different")
            await click(pilot, "#key-generate")
            assert "do not match" in status(app, "#key-error")
            assert app.backend.inventory.list_user_keys() == []
            assert not list((state / "keys").glob("prot*")) if (state / "keys").exists() else True
            await type_into(pilot, "#key-pass", "correct horse 1")
            await type_into(pilot, "#key-pass-again", "correct horse 1")
            await click(pilot, "#key-generate")
            await wait_for(pilot, lambda: len(app.backend.inventory.list_user_keys()) == 1)
            await type_into(pilot, "#key-purpose", "open")
            await click(pilot, "#key-generate-open")
            await wait_for(pilot, lambda: len(app.backend.inventory.list_user_keys()) == 2)
            await type_into(pilot, "#key-purpose", "open")
            await click(pilot, "#key-generate-open")
            await pilot.pause()
            assert len(app.backend.inventory.list_user_keys()) == 2, "duplicate purpose must be refused"
            keys = {item["purpose"]: item for item in app.backend.inventory.list_user_keys()}
            assert bool(keys["prot"]["has_passphrase"]) and not keys["open"]["has_passphrase"]
            for item in keys.values():
                private = app.backend.inventory.get_user_key(item["id"])["private_path"]
                assert stat.S_IMODE(os.lstat(private).st_mode) == 0o600
                assert str(state) in private
            server = Sshd(server_root, address, [k["public_text"] for k in keys.values()]).start()

            # Inventory: add this machine and the fixture through the form.
            import getpass

            account = getpass.getuser()
            for name, origin in (("here", "local"), ("fixture", "remote")):
                await pilot.press("1")
                await pilot.pause()
                await pilot.press("n")
                await wait_for(pilot, lambda: app.screen.__class__.__name__ == "DeviceForm")
                await type_into(pilot, "#dev-name", name)
                await type_into(pilot, "#dev-user", account)
                await type_into(pilot, "#dev-origin", origin)
                await type_into(pilot, "#dev-endpoints", f"{address} {server.port} ipv4 -")
                await click(pilot, "#dev-save")
                await wait_for(pilot, lambda: app.screen.__class__.__name__ == "Screen")
            devices = {item["display_name"]: item for item in app.backend.inventory.list_devices()}
            assert set(devices) == {"here", "fixture"}
            fixture = devices["fixture"]
            endpoint_id = fixture["endpoints"][0]["id"]

            # Select the fixture in the sidebar by mouse.
            listing = app.query_one("#device-list")
            row = next(i for i, item in enumerate(listing.children) if item.device_id == fixture["id"])
            await pilot.click("#device-list", offset=(2, row))
            await pilot.pause()
            assert app.selected_device_id == fixture["id"]

            # Enrollment: mismatch first, then match and approve.
            fingerprint = parse_public_key(server.public).fingerprint
            await pilot.press("3")
            await pilot.pause()
            await choose(pilot, "#enroll-endpoint", endpoint_id)
            await type_into(pilot, "#fp-input", "SHA256:" + "A" * 43)
            await click(pilot, "#fp-commit")
            app.screen.query_one("#paste-key").focus()
            app.screen.query_one("#paste-key").text = server.public
            await click(pilot, "#enroll-preview")
            assert "does not match" in status(app, "#preview-body")
            assert app.screen.query_one("#approve-enroll").disabled
            await type_into(pilot, "#fp-input", fingerprint)
            await click(pilot, "#fp-commit")
            await click(pilot, "#enroll-preview")
            assert not app.screen.query_one("#approve-enroll").disabled, status(app, "#preview-body")
            await type_into(pilot, "#approve-confirm", fingerprint)
            await click(pilot, "#approve-enroll")
            await wait_for(pilot, lambda: app.backend.inventory.get_device(fixture["id"]).get("identity") is not None)
            assert app.backend.inventory.get_device(fixture["id"])["identity"]["fingerprint"] == fingerprint

            # Directed check with the passphrase-free key.
            async def run_check(key_id: str, passphrase: str = "") -> str:
                await pilot.press("2")
                await pilot.pause()
                await choose(pilot, "#check-src", devices["here"]["id"])
                await choose(pilot, "#check-dst", fixture["id"])
                await choose(pilot, "#check-endpoint", endpoint_id)
                await choose(pilot, "#check-key", key_id)
                await click(pilot, "#check-preview")
                assert not app.screen.query_one("#check-run").disabled, status(app, "#check-preview-body")
                confirm = app.pending_check.confirmation
                await type_into(pilot, "#check-confirm", confirm)
                if passphrase:
                    await type_into(pilot, "#check-pass", passphrase)
                await click(pilot, "#check-run")
                await wait_for(pilot, lambda: status(app, "#check-status").startswith(("Job", "validation", "approval")), 40)
                return status(app, "#check-status")

            result = await run_check(keys["open"]["id"])
            assert ": SUCCEEDED. verified" in result, result
            result = await run_check(keys["prot"]["id"], "wrong passphrase")
            assert ": SUCCEEDED." not in result, result
            result = await run_check(keys["prot"]["id"], "correct horse 1")
            assert ": SUCCEEDED. verified" in result, result
            assert app.screen.query_one("#check-pass", Input).value == ""

            # Changed host key: same address and port, new key. The check must refuse.
            server.stop()
            server = Sshd(server_root, address, [k["public_text"] for k in keys.values()], host_key=server_root / "hostkey2")
            server.port = fixture["endpoints"][0]["port"]
            server.start()
            result = await run_check(keys["open"]["id"])
            assert ": SUCCEEDED." not in result, result
            new_fp = parse_public_key(server.public).fingerprint
            await pilot.press("3")
            await pilot.pause()
            await choose(pilot, "#enroll-endpoint", endpoint_id)
            await type_into(pilot, "#fp-input", new_fp)
            await click(pilot, "#fp-commit")
            app.screen.query_one("#paste-key").text = server.public
            await click(pilot, "#enroll-preview")
            assert app.screen.query_one("#approve-enroll").disabled
            assert "already pinned" in status(app, "#preview-body")
            assert app.backend.inventory.get_device(fixture["id"])["identity"]["fingerprint"] == fingerprint

            # Cancellation: a listener that accepts and never speaks.
            server.stop()
            server = None
            hang = socket.socket()
            hang.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            hang.bind((address, fixture["endpoints"][0]["port"]))
            hang.listen(4)
            await pilot.press("2")
            await pilot.pause()
            await click(pilot, "#check-preview")
            await type_into(pilot, "#check-confirm", app.pending_check.confirmation)
            await click(pilot, "#check-run")
            await pilot.pause(0.5)
            await click(pilot, "#check-cancel")
            await wait_for(pilot, lambda: status(app, "#check-status").startswith("Job"), 30)
            assert "CANCEL" in status(app, "#check-status").upper()
            hang.close()
        # Restart: inventory, keys, pin, and tab survive.
        again = SSHushApp(state, demo=False)
        async with again.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert {d["display_name"] for d in again.backend.inventory.list_devices()} == {"here", "fixture"}
            assert len(again.backend.inventory.list_user_keys()) == 2
            assert again.query_one("#main-tabs").active == "tab-topology"
        text = (state / "settings.json").read_text()
        for secret in ("correct horse", "wrong passphrase", "APPROVE"):
            assert secret not in text
        for path in state.rglob("*"):
            if path.is_file() and path.suffix in {".db", ".json", ".log", ""} and "keys" not in path.parts:
                data = path.read_bytes()
                assert b"correct horse" not in data and b"wrong passphrase" not in data, path
    finally:
        if server is not None:
            server.stop()
