"""Pictures of every menu and every dialog at 80x24, 120x40 and 160x45, HUDdy and Slate, as .txt and .svg (1.1.11).

Usage: python3.13 qa/menu-overlap-1.1.11/menu_snapshots.py <outdir> [menus|dialogs|all]
sshush is imported from PYTHONPATH, so the same script pictures 1.1.10 (before) and 1.1.11 (after).
Each .txt starts with the box geometry, then the composited screen exactly as the terminal shows it.
The Tasks dialog is left out: it shows this machine's live LaunchAgent state (the test suite leaves it out too).
"""
from __future__ import annotations

import asyncio
import io
import shutil
import sys
from pathlib import Path

from rich.console import Console

import sshush
from sshush.backend import Backend
from sshush.ui.app import SSHushApp

SIZES = ((80, 24), (120, 40), (160, 45))
THEMES = ("huddy", "slate")
DIALOGS = (
    "new_device", "edit_device", "remove_device", "theme_modal", "help", "topo_help", "discover_dialog",
    "mesh_screen", "sync_screen", "config_screen", "github_screen", "changes_screen", "policy_screen",
)
STATE = Path("/tmp/sshush-qa-snapshots/state")   # shown in the Mesh and Config dialogs; a demo state, nothing real


def composite(app: SSHushApp) -> Console:
    width, height = app.size
    console = Console(width=width, height=height, file=io.StringIO(), force_terminal=True, color_system="truecolor",
                      record=True, legacy_windows=False, safe_box=False)
    console.print(app.screen._compositor.render_update(full=True, screen_stack=app._background_screens))
    return console


def write(out: Path, stem: str, head: str, app: SSHushApp) -> None:
    c = composite(app)
    (out / f"{stem}.txt").write_text(head + "\n" + c.export_text(clear=False, styles=False))
    (out / f"{stem}.svg").write_text(c.export_svg(title=f"SSHush {sshush.__version__} {stem}"))


async def settle(pilot, n: int = 6) -> None:
    for _ in range(n):
        await pilot.pause()


async def one(out: Path, theme: str, size: tuple[int, int], kind: str) -> None:
    shutil.rmtree(STATE.parent, ignore_errors=True)
    STATE.parent.mkdir(parents=True)
    Backend(STATE, demo=True).set_theme(theme)
    app = SSHushApp(STATE, demo=True)
    async with app.run_test(size=size) as pilot:
        await settle(pilot)
        tag = f"{theme}-{size[0]}x{size[1]}"
        if kind in ("menus", "all"):
            for i, menu in enumerate(app.menus):
                app.action_open_menu(i)
                await settle(pilot, 8)
                box = app.screen.query_one("#dropdown").region
                head = f"SSHush {sshush.__version__} {theme} {size[0]}x{size[1]} menu {menu.title}: box x={box.x} y={box.y} w={box.width} h={box.height}"
                write(out, f"{tag}-{i}-{menu.title.lower()}", head, app)
                await pilot.press("escape")
                await settle(pilot, 4)
        if kind in ("dialogs", "all"):
            for action in DIALOGS:
                getattr(app, f"action_{action}")()
                await settle(pilot, 8)
                head = f"SSHush {sshush.__version__} {theme} {size[0]}x{size[1]} dialog {action} ({app.screen.__class__.__name__})"
                write(out, f"{tag}-dialog-{action}", head, app)
                await pilot.press("escape")
                await settle(pilot, 6)
                assert len(app.screen_stack) == 1, action


async def main() -> None:
    out = Path(sys.argv[1])
    kind = sys.argv[2] if len(sys.argv) > 2 else "menus"
    out.mkdir(parents=True, exist_ok=True)
    for theme in THEMES:
        for size in SIZES:
            await one(out, theme, size, kind)
    print(f"sshush {sshush.__version__}: {len(list(out.glob('*.txt')))} pictures in {out}")


if __name__ == "__main__":
    asyncio.run(main())
