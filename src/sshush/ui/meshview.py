"""Focusable 2D plan and 3D projection. Bindings apply only while this widget is focused."""

from __future__ import annotations

from typing import Any

from textual.binding import Binding
from textual.events import Click
from textual.widget import Widget
from textual.widgets import Static

from sshush.meshgraph import Camera2D, Camera3D, Mesh, cycle_ids, describe, pick, render_2d, render_3d
from sshush.themes import get


class MeshView(Widget, can_focus=True):
    DEFAULT_CSS = """
    MeshView { height: 17; min-height: 12; }
    #mesh-canvas { height: 11; }
    #mesh-detail { height: 4; }
    MeshView { border: round $panel; }
    MeshView:focus { border: round $accent; }
    """
    BINDINGS = [
        Binding("left", "nudge(-1, 0)", show=False),
        Binding("right", "nudge(1, 0)", show=False),
        Binding("up", "nudge(0, -1)", show=False),
        Binding("down", "nudge(0, 1)", show=False),
        Binding("shift+left", "pan(-1, 0)", show=False),
        Binding("shift+right", "pan(1, 0)", show=False),
        Binding("shift+up", "pan(0, 1)", show=False),
        Binding("shift+down", "pan(0, -1)", show=False),
        Binding("plus,equals_sign", "zoom(1.2)", show=False),
        Binding("minus", "zoom(0.8)", show=False),
        Binding("left_square_bracket", "cycle(-1)", show=False),
        Binding("right_square_bracket", "cycle(1)", show=False),
        Binding("0", "reset_view", show=False),
    ]

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.mode = "2d"
        self.cam2 = Camera2D()
        self.cam3 = Camera3D()
        self.mesh: Mesh | None = None
        self.selected: str | None = None
        self.ascii_mode = False
        self._canvas = Static("", id="mesh-canvas")
        self._detail = Static("No node selected.", id="mesh-detail")
        self._drawn = (80, 16)

    def compose(self) -> Any:
        yield self._canvas
        yield self._detail

    def set_mesh(self, mesh: Mesh, *, ascii_mode: bool, theme_id: str) -> None:
        self.mesh = mesh
        self.ascii_mode = ascii_mode
        self._theme = theme_id
        if self.selected and mesh.node(self.selected) is None:
            self.selected = None
        self._draw()

    def set_mode(self, mode: str) -> None:
        if mode not in {"2d", "text"}:
            return
        self.mode = mode
        self._draw()

    def on_resize(self, event: Any) -> None:
        del event
        self._draw()

    def on_click(self, event: Click) -> None:
        self.focus()
        if self.mesh is None:
            return
        if self.mode == "text":
            return
        if not self._canvas.content_region.contains_point(event.screen_offset):
            return
        origin = self._canvas.content_region.offset
        x = event.screen_x - origin.x
        y = event.screen_y - origin.y
        # Hit-test against the exact grid that is on screen, not a recomputed size.
        cols, rows = self._drawn
        if (cols, rows) != self._grid():
            self._draw()
            cols, rows = self._drawn
        hit = pick(self.mesh, "2d", self._camera(), cols, rows, x, y)
        if hit:
            self.selected = hit
            self._draw()

    def action_nudge(self, dx: int, dy: int) -> None:
        if self.mode == "3d":
            self.cam3.rotate(dx * 0.18, dy * 0.12)
        else:
            self.cam2.pan(dx * 0.2, dy * 0.2)
        self._draw()

    def action_pan(self, dx: int, dy: int) -> None:
        if self.mode == "3d":
            self.cam3.pan(dx * 0.2, dy * 0.2)
        else:
            self.cam2.pan(dx * 0.2, dy * 0.2)
        self._draw()

    def action_zoom(self, factor: float) -> None:
        self._camera().zoom_by(factor)
        self._draw()

    def action_cycle(self, step: int) -> None:
        if self.mesh is None:
            return
        self.selected = cycle_ids(self.mesh, self.selected, step)
        self._draw()

    def action_reset_view(self) -> None:
        self.cam2.reset()
        self.cam3.reset()
        self._draw()

    def _grid(self) -> tuple[int, int]:
        return max(20, self._canvas.size.width or self.size.width or 80), max(8, self._canvas.size.height or 16)

    def _camera(self) -> Any:
        return self.cam3 if self.mode == "3d" else self.cam2

    EMPTY = (
        "No devices yet.\n"
        "Add one in Inventory: press 1, then n (or File > New device).\n"
        "Devices and their pinned endpoints appear here. Nothing is scanned or contacted."
    )

    def on_mount(self) -> None:
        self._draw()

    def _draw(self) -> None:
        if not self.is_mounted:
            return
        if self.mesh is None or not self.mesh.nodes:
            self._canvas.update(self.EMPTY)
            self._detail.update("Empty inventory. Topology shows only devices you add.")
            return
        palette = get(getattr(self, "_theme", None))
        cols, rows = self._grid()
        self._drawn = (cols, rows)
        picture: object
        if self.mode == "text":
            picture = describe(self.mesh, self.selected)
        elif self.mode == "3d":
            picture = render_3d(
                self.mesh, self.cam3, cols, rows, selected=self.selected, ascii_mode=self.ascii_mode, palette=palette
            )
        else:
            picture = render_2d(
                self.mesh, self.cam2, cols, rows, selected=self.selected, ascii_mode=self.ascii_mode, palette=palette
            )
        self._canvas.update(picture)
        # Fleet metrics are deferred; stored samples are not shown.
        self._detail.update(describe(self.mesh, self.selected))
