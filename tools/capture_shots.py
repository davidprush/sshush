"""Capture real SSHush screens (real state, example inventory, simulated discovery) as SVG with Textual, then PNG with headless Chrome.

Usage: python tools/capture_shots.py OUTDIR [chrome-binary]
Each shot is the running application driven by key presses. Not a mockup.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.pop("NO_COLOR", None)

from sshush.ui.app import SSHushApp  # noqa: E402

SHOTS = [
    # name, size, sidebar_hidden, theme, keys
    ("inventory-120", (120, 40), None, "powerlevel10k", ["1"]),
    ("topology-120", (120, 40), None, "powerlevel10k", ["2"]),
    ("enroll-120", (120, 40), None, "powerlevel10k", ["3"]),
    ("keys-120", (120, 40), None, "powerlevel10k", ["4"]),
    ("jobs-120", (120, 40), None, "powerlevel10k", ["5"]),
    ("settings-120", (120, 40), None, "powerlevel10k", ["6"]),
    ("keys-100", (100, 30), None, "tokyo-night", ["4"]),
    ("topology-100", (100, 30), None, "tokyo-night", ["2"]),
    ("keys-80-sidebar", (80, 24), False, "dracula", ["4"]),
    ("topology-80-sidebar", (80, 24), False, "dracula", ["2"]),
    ("keys-70", (70, 24), None, "nord", ["4"]),
    ("topology-70", (70, 24), None, "nord", ["2"]),
    ("enroll-70-sidebar", (70, 24), False, "gruvbox-dark", ["3"]),
    ("overlay-discover-from-keys-120", (120, 40), None, "powerlevel10k", ["4", "f10", "right", "right", "right", "enter"]),
    ("overlay-discover-70", (70, 24), None, "nord", ["4", "f10", "right", "right", "right", "enter"]),
    # Simulated macOS 27 interface list (long), not a Mac capture.
    ("overlay-discover-long-darwin-sim-70", (70, 24), None, "powerlevel10k", ["4", "f10", "right", "right", "right", "enter"]),
    ("overlay-discover-long-darwin-sim-80", (80, 24), None, "powerlevel10k", ["4", "f10", "right", "right", "right", "enter"]),
    # rc7: fresh live state with simulated macOS discovery (not a Mac capture).
    ("fresh-discover-guided-darwin-sim-80", (80, 24), None, "powerlevel10k", ["4", "f10", "right", "right", "right", "enter", "set:#discover-index=4", "set:#discover-confirm=APPROVE iface cidr", "click:#discover-enable"]),
    ("fresh-discover-guided-darwin-sim-70", (70, 24), None, "powerlevel10k", ["4", "f10", "right", "right", "right", "enter", "set:#discover-index=4", "set:#discover-confirm=APPROVE iface cidr", "click:#discover-enable"]),
    ("fresh-discover-approved-darwin-sim-80", (80, 24), None, "powerlevel10k", ["4", "f10", "right", "right", "right", "enter", "set:#discover-index=4", "set:#discover-confirm=APPROVE en0 192.0.2.0/24", "click:#discover-enable", "set:#discover-check-addr=1.1.1.1", "click:#discover-check"]),
    ("fresh-discover-approved-darwin-sim-70", (70, 24), None, "nord", ["4", "f10", "right", "right", "right", "enter", "set:#discover-index=4", "set:#discover-confirm=APPROVE en0 192.0.2.0/24", "click:#discover-enable", "set:#discover-check-addr=1.1.1.1", "click:#discover-check"]),
    # 0.5.2: the reported loop. After approval an address typed in the approval field is checked, not refused.
    ("fresh-discover-address-in-approval-80", (80, 24), None, "powerlevel10k", ["4", "f10", "right", "right", "right", "enter", "set:#discover-index=4", "set:#discover-confirm=APPROVE en0 192.0.2.0/24", "click:#discover-enable", "set:#discover-confirm=192.0.2.214", "focus:#discover-confirm", "enter"]),
    ("fresh-discover-address-in-approval-70", (70, 24), None, "powerlevel10k", ["4", "f10", "right", "right", "right", "enter", "set:#discover-index=4", "set:#discover-confirm=APPROVE en0 192.0.2.0/24", "click:#discover-enable", "set:#discover-confirm=192.0.2.214", "focus:#discover-confirm", "enter"]),
    ("fresh-inventory-empty-80", (80, 24), None, "powerlevel10k", ["1"]),
    ("fresh-topology-empty-80", (80, 24), None, "powerlevel10k", ["2"]),
    ("fresh-keys-generated-80", (80, 24), None, "powerlevel10k", ["4", "set:#key-purpose=mesh", "set:#key-comment=me@mac", "set:#key-pass=shot fixture phrase", "set:#key-pass-again=shot fixture phrase", "click:#key-generate"]),
    ("overlay-add-device-120", (120, 40), None, "powerlevel10k", ["1", "n"]),
    ("overlay-add-device-70", (70, 24), None, "solarized-light", ["1", "n"]),
    ("overlay-remove-device-80", (80, 24), None, "catppuccin-mocha", ["1", "x"]),
    ("overlay-theme-list-100", (100, 30), None, "powerlevel10k", ["T"]),
    ("overlay-help-80", (80, 24), None, "powerlevel10k", ["question_mark"]),
    ("overlay-network-menu-120", (120, 40), None, "powerlevel10k", ["4", "f10", "right", "right", "right"]),
    ("overlay-theme-dropdown-120", (120, 40), None, "powerlevel10k", ["focus:#theme-select", "enter"]),
    # 0.5.2: every menu open, and the About pane.
    ("menu-file-80", (80, 24), None, "powerlevel10k", ["f10"]),
    ("menu-edit-80", (80, 24), None, "powerlevel10k", ["f10", "right"]),
    ("menu-view-80", (80, 24), None, "powerlevel10k", ["f10", "right", "right"]),
    ("menu-network-80", (80, 24), None, "powerlevel10k", ["f10", "right", "right", "right"]),
    ("menu-help-80", (80, 24), None, "powerlevel10k", ["f10", "right", "right", "right", "right"]),
    ("menu-file-70", (70, 24), None, "powerlevel10k", ["f10"]),
    ("menu-edit-70", (70, 24), None, "powerlevel10k", ["f10", "right"]),
    ("menu-view-70", (70, 24), None, "powerlevel10k", ["f10", "right", "right"]),
    ("menu-network-70", (70, 24), None, "powerlevel10k", ["f10", "right", "right", "right"]),
    ("menu-help-70", (70, 24), None, "powerlevel10k", ["f10", "right", "right", "right", "right"]),
    ("about-80", (80, 24), None, "powerlevel10k", ["6"]),
    ("about-70", (70, 24), None, "powerlevel10k", ["6"]),
]


async def shot(out: Path, name: str, size, side, theme: str, keys: list[str]) -> Path:
    state = Path(tempfile.mkdtemp()) / "state"
    state.mkdir(mode=0o700)
    from sshush.settings import Settings

    prefs = {"theme": theme}
    if side is not None:
        prefs["sidebar_hidden"] = side
    Settings(state / "settings.json").save(prefs)
    # Real (non-demo) state with simulated discovery; nothing is contacted.
    fresh = name.startswith("fresh-")
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tests.test_rc7_fresh_state import DISC

    import sshush.backend as backend_mod
    import sshush.policy as policy_mod

    saved = (backend_mod.discover_host, policy_mod.discover_host)
    backend_mod.discover_host = lambda: DISC  # type: ignore[assignment]
    policy_mod.discover_host = lambda: DISC  # type: ignore[assignment]
    app = SSHushApp(state, demo=False)
    if not fresh:
        _seed(app.backend)
    if "darwin-sim" in name and not fresh:
        from tests.test_rc3_acceptance import _darwin_like_discovery

        app.backend.discover = _darwin_like_discovery  # type: ignore[method-assign]
    async with app.run_test(size=size) as pilot:
        await pilot.pause()
        await pilot.pause()
        for key in keys:
            if key.startswith("focus:"):
                app.screen.query_one(key[6:]).focus()
            elif key.startswith("set:"):
                wid, value = key[4:].split("=", 1)
                app.screen.query_one(wid).value = value
            elif key.startswith("click:"):
                app.screen.query_one(key[6:]).press()
                for _ in range(20):
                    await pilot.pause()
            else:
                await pilot.press(key)
            await pilot.pause()
            await pilot.pause()
        await pilot.pause(0.3)
        svg = out / f"{name}.svg"
        svg.write_text(app.export_screenshot(title=f"SSHush {name}"), encoding="utf-8")
    backend_mod.discover_host, policy_mod.discover_host = saved  # type: ignore[assignment]
    return svg


def _seed(backend) -> None:
    """Example inventory on documentation addresses (RFC 5737). Not measured hosts."""
    backend.add_device(
        display="this-mac", origin_value="local", user="me",
        endpoints=[{"host": "192.0.2.214", "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
        notes="Example record for screenshots.",
    )
    for name, host in (("studio", "192.0.2.20"), ("loft", "192.0.2.21"), ("cabin", "192.0.2.22"),
                       ("dock", "192.0.2.23"), ("pier", "192.0.2.24")):
        backend.add_device(
            display=name, origin_value="remote", user="me",
            endpoints=[{"host": host, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
            notes="Example record for screenshots.",
        )


def to_png(svg: Path, size, chrome: str) -> Path:
    png = svg.with_suffix(".png")
    width = int(size[0] * 12.2 + 40)
    height = int(size[1] * 24.4 + 90)
    subprocess.run(
        [chrome, "--headless", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
         f"--window-size={width},{height}", f"--screenshot={png}", svg.as_uri()],
        check=True, capture_output=True, timeout=60,
    )
    return png


async def main() -> None:
    out = Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    chrome = sys.argv[2] if len(sys.argv) > 2 else (shutil.which("google-chrome") or "")
    only = set(sys.argv[3:])
    for name, size, side, theme, keys in SHOTS:
        if only and name not in only:
            continue
        svg = await shot(out, name, size, side, theme, keys)
        if chrome:
            print(to_png(svg, size, chrome))
        else:
            print(svg)


if __name__ == "__main__":
    asyncio.run(main())
