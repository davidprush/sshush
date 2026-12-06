"""Before/after pictures of every menu at 80x24 and 120x40, HUDdy and Slate, as .txt and .svg (1.1.10 defect a).

Usage: python3.13 qa/menu-overlap-1.1.10/menu_snapshots.py <outdir>
sshush is imported from PYTHONPATH, so the same script pictures 1.1.9 (before) and 1.1.10 (after).
Each .txt starts with the box geometry, then the composited screen exactly as the terminal shows it.
"""
from __future__ import annotations

import asyncio
import io
import sys
import tempfile
from pathlib import Path

from rich.console import Console

import sshush
from sshush.backend import Backend
from sshush.ui.app import SSHushApp


def composite(app: SSHushApp) -> Console:
    width, height = app.size
    console = Console(width=width, height=height, file=io.StringIO(), force_terminal=True, color_system="truecolor",
                      record=True, legacy_windows=False, safe_box=False)
    console.print(app.screen._compositor.render_update(full=True, screen_stack=app._background_screens))
    return console


async def one(out: Path, theme: str, size: tuple[int, int]) -> None:
    state = Path(tempfile.mkdtemp(prefix="msnap-")) / "state"
    Backend(state, demo=True).set_theme(theme)
    app = SSHushApp(state, demo=True)
    async with app.run_test(size=size) as pilot:
        for _ in range(6):
            await pilot.pause()
        for i, menu in enumerate(app.menus):
            app.action_open_menu(i)
            for _ in range(8):
                await pilot.pause()
            c = composite(app)
            text = c.export_text(clear=False, styles=False)
            box = app.screen.query_one("#dropdown").region
            stem = f"{theme}-{size[0]}x{size[1]}-{i}-{menu.title.lower()}"
            head = f"SSHush {sshush.__version__} {theme} {size[0]}x{size[1]} menu {menu.title}: box x={box.x} y={box.y} w={box.width} h={box.height}\n"
            (out / f"{stem}.txt").write_text(head + text)
            (out / f"{stem}.svg").write_text(c.export_svg(title=f"SSHush {sshush.__version__} {stem}"))
            await pilot.press("escape")
            for _ in range(4):
                await pilot.pause()


async def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for theme in ("huddy", "slate"):
        for size in ((80, 24), (120, 40)):
            await one(out, theme, size)
    print(f"sshush {sshush.__version__}: {len(list(out.glob('*.txt')))} menu pictures in {out}")


if __name__ == "__main__":
    asyncio.run(main())
