"""Terminal mesh drawings. 2D and 3D are different projections, not a relabeled list.

2D is an orthographic plan: bracketed nodes on a ring and straight spokes.
3D rotates stacked coordinates and draws a perspective picture with Braille
dots, or ASCII marks when the theme asks for ASCII. Only a recorded verified
link is a solid spoke. Other recorded results stay labeled and dotted.
Illustrative spokes exist only in demo state and are named as such.

The Braille cell (2x4 dots) follows the technique in Dirlume's graph renderer,
MIT, Copyright (c) 2026 Dirlume contributors. The layout and the mesh meaning
are SSHush's.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from rich.text import Text

from sshush.themes import Palette, get, readable_on

_BRAILLE = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))


@dataclass(frozen=True)
class MeshNode:
    id: str
    label: str
    origin: str
    user: str
    endpoints: tuple[str, ...]
    pos: tuple[float, float, float]


@dataclass(frozen=True)
class MeshEdge:
    src: str
    dst: str
    status: str
    measured: bool
    detail: str


@dataclass(frozen=True)
class Mesh:
    nodes: tuple[MeshNode, ...]
    edges: tuple[MeshEdge, ...]
    demo: bool
    note: str

    def node(self, node_id: str) -> MeshNode | None:
        return next((item for item in self.nodes if item.id == node_id), None)


@dataclass
class Camera2D:
    pan_x: float = 0.0
    pan_y: float = 0.0
    zoom: float = 1.0
    user_adjusted: bool = False

    def pan(self, dx: float, dy: float) -> None:
        self.user_adjusted = True
        self.pan_x += dx
        self.pan_y += dy

    def zoom_by(self, factor: float) -> None:
        self.user_adjusted = True
        self.zoom = max(0.4, min(4.0, self.zoom * factor))

    def reset(self) -> None:
        self.pan_x = self.pan_y = 0.0
        self.zoom = 1.0
        self.user_adjusted = False


@dataclass
class Camera3D:
    yaw: float = 0.7
    pitch: float = -0.45
    zoom: float = 1.0
    pan_x: float = 0.0
    pan_y: float = 0.0
    user_adjusted: bool = False

    def rotate(self, dyaw: float, dpitch: float) -> None:
        self.yaw = (self.yaw + dyaw) % (2 * math.pi)
        self.pitch = max(-1.4, min(1.4, self.pitch + dpitch))

    def pan(self, dx: float, dy: float) -> None:
        self.user_adjusted = True
        self.pan_x += dx
        self.pan_y += dy

    def zoom_by(self, factor: float) -> None:
        self.user_adjusted = True
        self.zoom = max(0.4, min(4.0, self.zoom * factor))

    def reset(self) -> None:
        self.yaw, self.pitch, self.zoom = 0.7, -0.45, 1.0
        self.pan_x = self.pan_y = 0.0
        self.user_adjusted = False


def build_mesh(devices: list[dict[str, Any]], links: list[dict[str, Any]], *, demo: bool) -> Mesh:
    """Place the local machine at the origin and remotes on a rising ring."""
    ordered = sorted(devices, key=lambda item: (item.get("origin") != "local", str(item.get("display_name"))))
    locals_ = [item for item in ordered if item.get("origin") == "local"]
    remotes = [item for item in ordered if item.get("origin") != "local"]
    nodes: list[MeshNode] = []
    if locals_:
        host = locals_[0]
        nodes.append(_node(host, (0.0, 0.0, 0.0)))
    count = max(1, len(remotes))
    for index, host in enumerate(remotes):
        angle = (2 * math.pi * index) / count
        height = 0.55 + index * 0.35
        nodes.append(_node(host, (math.cos(angle) * 2.8, math.sin(angle) * 2.8, height)))
    by_id = {item.id: item for item in nodes}
    edges: list[MeshEdge] = []
    for link in links:
        src, dst = str(link.get("src_device_id")), str(link.get("dst_device_id"))
        if src not in by_id or dst not in by_id:
            continue
        status = str(link.get("status") or "untested")
        edges.append(
            MeshEdge(src, dst, status, True, str(link.get("detail") or ""))
        )
    note = "Measured spokes are the only verified connections."
    if demo and not edges and len(nodes) >= 2:
        origin = nodes[0].id
        for item in nodes[1:]:
            edges.append(MeshEdge(origin, item.id, "illustrative", False, "demo illustration"))
        note = "ILLUSTRATIVE spokes are not measurements."
    elif not edges:
        note = "No measured link. Unmeasured pairs are not connections."
    return Mesh(tuple(nodes), tuple(edges), demo, note)


def _node(host: dict[str, Any], pos: tuple[float, float, float]) -> MeshNode:
    ends = tuple(f"{ep.get('host')}:{ep.get('port')}" for ep in host.get("endpoints") or [])
    return MeshNode(
        str(host["id"]),
        str(host.get("display_name") or host["id"]),
        str(host.get("origin") or "remote"),
        str(host.get("ssh_username") or ""),
        ends,
        pos,
    )


def _project_2d(pos: tuple[float, float, float], cam: Camera2D, cols: int, rows: int) -> tuple[float, float]:
    scale = max(6.0, min(cols, rows) * 0.42) * cam.zoom
    x = cols / 2 + (pos[0] + cam.pan_x) * scale
    y = (rows - 2) / 2 + (pos[1] + cam.pan_y) * scale * 0.45
    return x, y + 1


def _project_3d(
    pos: tuple[float, float, float], cam: Camera3D, width: float, height: float
) -> tuple[float, float] | None:
    x, y, z = pos
    cy, sy = math.cos(cam.yaw), math.sin(cam.yaw)
    x, z = x * cy - z * sy, x * sy + z * cy
    cp, sp = math.cos(cam.pitch), math.sin(cam.pitch)
    y, z = y * cp - z * sp, y * sp + z * cp
    z += 3.0
    if z < 0.25:
        return None
    focal = min(width, height) * 0.72 * cam.zoom
    return width / 2 + (x / z + cam.pan_x * 0.15) * focal, height / 2 - (y / z + cam.pan_y * 0.15) * focal


def layout_points(mesh: Mesh, mode: str, cam: Camera2D | Camera3D, cols: int, rows: int) -> dict[str, tuple[float, float] | None]:
    """Project nodes. The initial view fits every node and a label. Pan and zoom may clip."""
    cols, rows = max(20, cols), max(6, rows)
    raw: dict[str, tuple[float, float] | None] = {}
    if mode == "2d":
        assert isinstance(cam, Camera2D)
        for node in mesh.nodes:
            raw[node.id] = _project_2d(node.pos, cam, cols, rows)
    else:
        assert isinstance(cam, Camera3D)
        body = max(4, rows - 2)
        for node in mesh.nodes:
            projected = _project_3d(node.pos, cam, cols, body)
            raw[node.id] = None if projected is None else (projected[0], projected[1] + 1)
    if not cam.user_adjusted:
        return _contain(raw, cols, rows)
    return raw


def _contain(
    raw: dict[str, tuple[float, float] | None], cols: int, rows: int
) -> dict[str, tuple[float, float] | None]:
    visible = [point for point in raw.values() if point is not None]
    if not visible:
        return raw
    label = min(12, max(4, cols // 5))
    minx = min(point[0] for point in visible)
    maxx = max(point[0] for point in visible) + label
    miny = min(point[1] for point in visible)
    maxy = max(point[1] for point in visible)
    spanx = max(maxx - minx, 1.0)
    spany = max(maxy - miny, 1.0)
    avail_w = max(1.0, cols - label - 2)
    avail_h = max(1.0, rows - 4)
    scale = min(avail_w / spanx, avail_h / spany)
    fitted: dict[str, tuple[float, float] | None] = {}
    for key, point in raw.items():
        if point is None:
            fitted[key] = None
            continue
        x = 1 + (point[0] - minx) * scale
        y = 1 + (point[1] - miny) * scale
        fitted[key] = (min(max(x, 0.0), cols - label - 1), min(max(y, 1.0), rows - 2.0))
    return fitted


def render_2d(
    mesh: Mesh,
    cam: Camera2D,
    cols: int,
    rows: int,
    *,
    selected: str | None = None,
    ascii_mode: bool = False,
    palette: Palette | None = None,
) -> Text:
    cols, rows = max(20, cols), max(6, rows)
    pal = palette or get(None)
    grid = [[" "] * cols for _ in range(rows)]
    styles = [[pal.muted] * cols for _ in range(rows)]
    points = display_points(mesh, "2d", cam, cols, rows)
    for edge in mesh.edges:
        if edge.src not in points or edge.dst not in points:
            continue
        left, right = points[edge.src], points[edge.dst]
        if left is None or right is None:
            continue
        glyph = "#" if edge.status == "verified" and not ascii_mode else ("+" if edge.status == "verified" else ("~" if edge.status == "illustrative" else "."))
        color = pal.success if edge.status == "verified" else (pal.warning if edge.status == "illustrative" else pal.muted)
        _stamp_line(grid, styles, left, right, glyph, color, cols, rows)
    for node in mesh.nodes:
        point = points[node.id]
        if point is None:
            continue
        x, y = point
        mark = node.label[:14]
        token = f"[{mark}]" if node.id != selected else f"<{mark}>"
        color = pal.accent if node.origin == "local" else pal.primary
        if node.id == selected:
            color = pal.warning
        start = min(max(int(round(x)), 0), max(0, cols - len(token)))
        _stamp_text(grid, styles, start, int(round(y)), token, color, cols, rows)
    header = f"2D plan  {mesh.note}"
    if len(header) > cols:
        # Cut at a word boundary, never mid-word; the full note is repeated in the detail pane.
        header = header[: max(cols - 1, 0)].rsplit(" ", 1)[0].rstrip()
    _stamp_text(grid, styles, 0, 0, _fit(header, cols), pal.foreground, cols, rows)
    verified = sum(1 for edge in mesh.edges if edge.status == "verified")
    _stamp_text(
        grid,
        styles,
        0,
        rows - 1,
        _fit(f"nodes {len(mesh.nodes)}  verified {verified}  zoom {cam.zoom:.1f}", cols),
        pal.muted,
        cols,
        rows,
    )
    return _text_from(grid, styles, pal)


def render_3d(
    mesh: Mesh,
    cam: Camera3D,
    cols: int,
    rows: int,
    *,
    selected: str | None = None,
    ascii_mode: bool = False,
    palette: Palette | None = None,
) -> Text:
    cols, rows = max(20, cols), max(6, rows)
    pal = palette or get(None)
    if ascii_mode:
        return _render_3d_ascii(mesh, cam, cols, rows, selected, pal)
    return _render_3d_braille(mesh, cam, cols, rows, selected, pal)


def _render_3d_ascii(mesh: Mesh, cam: Camera3D, cols: int, rows: int, selected: str | None, pal: Palette) -> Text:
    grid = [[" "] * cols for _ in range(rows)]
    styles = [[pal.muted] * cols for _ in range(rows)]
    points = layout_points(mesh, "3d", cam, cols, rows)
    for edge in mesh.edges:
        a, b = points.get(edge.src), points.get(edge.dst)
        if not a or not b:
            continue
        glyph = "*" if edge.status == "verified" else ("~" if edge.status == "illustrative" else ":")
        color = pal.success if edge.status == "verified" else pal.warning
        ay, by = a[1] + 1, b[1] + 1
        _stamp_line(grid, styles, (a[0], ay), (b[0], by), glyph, color, cols, rows)
    for node in mesh.nodes:
        point = points[node.id]
        if point is None:
            continue
        glyph = "O" if node.id == selected else ("@" if node.origin == "local" else "o")
        color = pal.warning if node.id == selected else pal.accent
        _stamp_text(grid, styles, int(round(point[0])), int(round(point[1])) + 1, glyph, color, cols, rows)
        _stamp_text(
            grid,
            styles,
            int(round(point[0])) + 1,
            int(round(point[1])) + 1,
            node.label[:6],
            color,
            cols,
            rows,
        )
    _stamp_text(grid, styles, 0, 0, _fit(f"3D ascii  yaw {cam.yaw:.2f}  {mesh.note}", cols), pal.foreground, cols, rows)
    _stamp_text(grid, styles, 0, rows - 1, _fit("rotate arrows  pan shift  zoom +-  select []", cols), pal.muted, cols, rows)
    return _text_from(grid, styles, pal)


def _render_3d_braille(mesh: Mesh, cam: Camera3D, cols: int, rows: int, selected: str | None, pal: Palette) -> Text:
    width, height = cols * 2, max(4, (rows - 2) * 4)
    body_rows = rows - 2
    bits = [0] * (cols * body_rows)
    colors = [pal.muted] * (cols * body_rows)
    cell_points = layout_points(mesh, "3d", cam, cols, rows)
    points = {
        key: None if point is None else (point[0] * 2, (point[1] - 1) * 4)
        for key, point in cell_points.items()
    }

    def dot(x: float, y: float, color: str) -> None:
        xi, yi = int(x), int(y)
        if not (0 <= xi < width and 0 <= yi < height):
            return
        cell = (yi // 4) * cols + (xi // 2)
        if cell < 0 or cell >= len(bits):
            return
        bits[cell] |= _BRAILLE[yi & 3][xi & 1]
        colors[cell] = color

    def line(a: tuple[float, float], b: tuple[float, float], color: str, style: str) -> None:
        steps = int(max(abs(b[0] - a[0]), abs(b[1] - a[1])))
        steps = min(max(steps, 1), 2000)
        for step in range(steps + 1):
            if style == "dotted" and step % 4:
                continue
            if style == "dashed" and (step // 2) % 2:
                continue
            t = step / steps
            dot(a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, color)

    for edge in mesh.edges:
        a, b = points.get(edge.src), points.get(edge.dst)
        if not a or not b:
            continue
        if edge.status == "verified":
            color, style = pal.success, "solid"
        elif edge.status == "illustrative":
            color, style = pal.warning, "dashed"
        else:
            color, style = pal.error, "dotted"
        line(a, b, color, style)
    labels: dict[int, tuple[str, str]] = {}
    for node in mesh.nodes:
        point = points[node.id]
        if point is None:
            continue
        color = pal.warning if node.id == selected else (pal.accent if node.origin == "local" else pal.primary)
        radius = 3.4 if node.id == selected else 2.4
        reach = int(math.ceil(radius))
        for oy in range(-reach, reach + 1):
            for ox in range(-reach, reach + 1):
                if ox * ox + oy * oy <= radius * radius + 0.2:
                    dot(point[0] + ox, point[1] + oy, color)
        cell_x = min(cols - 1, max(0, int(point[0] / 2)))
        cell_y = min(body_rows - 1, max(0, int(point[1] / 4)))
        room = max(1, cols - cell_x)
        labels[cell_y * cols + cell_x] = (node.label[:room], color)
    out = Text(no_wrap=True, overflow="crop")
    out.append(_fit(f"3D  solid=verified  dashed=illustrative  dotted=other  {mesh.note}", cols) + "\n", style=text_ink(pal.foreground, pal))
    for row in range(body_rows):
        col = 0
        while col < cols:
            cell = row * cols + col
            if cell in labels:
                text, color = labels[cell]
                for ch in text:
                    if col >= cols:
                        break
                    out.append(ch, style=f"bold {text_ink(color, pal)}")
                    col += 1
                continue
            if bits[cell]:
                out.append(chr(0x2800 + bits[cell]), style=edge_ink(colors[cell], pal))
            else:
                out.append(" ")
            col += 1
        out.append("\n")
    out.append(_fit("rotate arrows  pan shift-arrows  zoom +-  select []  0 reset", cols), style=text_ink(pal.muted, pal))
    return out


def display_points(
    mesh: Mesh, mode: str, cam: Camera2D | Camera3D, cols: int, rows: int
) -> dict[str, tuple[float, float] | None]:
    """The coordinates render_2d and pick both use."""
    points = layout_points(mesh, "2d" if mode == "2d" else "3d", cam, cols, rows)
    if mode == "2d" and isinstance(cam, Camera2D) and not cam.user_adjusted:
        return _separate_label_anchors(mesh, points, cols, rows)
    return points


def pick(mesh: Mesh, mode: str, cam: Camera2D | Camera3D, cols: int, rows: int, x: int, y: int) -> str | None:
    if mode == "text":
        return None
    cols, rows = max(20, cols), max(6, rows)
    points = display_points(mesh, "2d" if mode == "2d" else "3d", cam, cols, rows)
    if mode == "2d":
        for node in mesh.nodes:
            point = points.get(node.id)
            if point is None:
                continue
            start = int(round(point[0]))
            row = int(round(point[1]))
            token_len = min(len(node.label) + 2, max(1, cols - start))
            if y == row and start <= x < start + token_len:
                return node.id
        return None
    best: str | None = None
    best_d = 16.0
    for node_id, point in points.items():
        if point is None:
            continue
        dist = (point[0] - x) ** 2 + (point[1] - y) ** 2
        if dist < best_d:
            best, best_d = node_id, dist
    return best


def cycle_ids(mesh: Mesh, current: str | None, step: int) -> str | None:
    if not mesh.nodes:
        return None
    ids = [node.id for node in mesh.nodes]
    if current not in ids:
        return ids[0]
    return ids[(ids.index(current) + step) % len(ids)]


def describe(mesh: Mesh, node_id: str | None, metrics: dict[str, Any] | None = None) -> str:
    node = mesh.node(node_id) if node_id else None
    if node is None:
        return mesh.note + "\nSelect a node. Nothing is implied by an empty picture."
    related = [edge for edge in mesh.edges if edge.src == node.id or edge.dst == node.id]
    lines = [
        f"{node.label}",
        f"origin {node.origin}  user {node.user}",
        "endpoints " + (", ".join(node.endpoints) if node.endpoints else "none"),
    ]
    if not related:
        lines.append("links none recorded — untested, not connected")
    for edge in related:
        other = edge.dst if edge.src == node.id else edge.src
        peer = mesh.node(other)
        name = peer.label if peer else other
        kind = "MEASURED" if edge.measured else "ILLUSTRATIVE"
        lines.append(f"spoke {kind} {edge.status} → {name}  {edge.detail}".rstrip())
    sample = metrics or {}
    source = str(sample.get("source") or "unknown")
    freshness = str(sample.get("freshness") or "unknown")
    lines.append(
        f"metrics {source}  freshness {freshness}  collected {sample.get('collected_at') or 'unknown'}  age {sample.get('age_seconds', 'unknown')}"
    )
    for key in ("cpu_load_1m", "mem_used_mib", "mem_total_mib", "disk_used_pct", "net_rx_bytes", "net_tx_bytes"):
        value = sample.get(key)
        lines.append(f"  {key} {value if value is not None else 'unknown'}")
    if mesh.demo:
        lines.append("DEMO picture. It does not open a connection.")
    return "\n".join(lines)


def _separate_label_anchors(
    mesh: Mesh,
    points: dict[str, tuple[float, float] | None],
    cols: int,
    rows: int,
) -> dict[str, tuple[float, float] | None]:
    """Move fitted labels onto free rows so two names do not share cells."""
    nodes = [node for node in mesh.nodes if points.get(node.id) is not None]
    nodes.sort(key=lambda node: (points[node.id][1], points[node.id][0]))  # type: ignore[index]
    placed: dict[str, tuple[int, int]] = {}
    out = dict(points)
    for node in nodes:
        point = points[node.id]
        assert point is not None
        token_len = min(len(node.label) + 2, max(1, cols - 1))
        start = min(max(int(round(point[0])), 0), max(0, cols - token_len))
        row = min(max(int(round(point[1])), 1), max(1, rows - 2))
        candidate = row
        while candidate < rows - 1:
            blocked = False
            for other_id, (other_x, other_y) in placed.items():
                if other_y != candidate:
                    continue
                other = mesh.node(other_id)
                other_len = min((len(other.label) + 2) if other else 4, cols)
                if start < other_x + other_len and other_x < start + token_len:
                    blocked = True
                    break
            if not blocked:
                break
            candidate += 1
        if candidate >= rows - 1:
            candidate = min(row, rows - 2)
        placed[node.id] = (start, candidate)
        out[node.id] = (float(start), float(candidate))
    return out


def _stamp_line(
    grid: list[list[str]],
    styles: list[list[str]],
    a: tuple[float, float],
    b: tuple[float, float],
    glyph: str,
    color: str,
    cols: int,
    rows: int,
) -> None:
    steps = int(max(abs(b[0] - a[0]), abs(b[1] - a[1])))
    steps = min(max(steps, 1), max(cols * rows, 1))
    for step in range(steps + 1):
        t = step / steps
        x = int(round(a[0] + (b[0] - a[0]) * t))
        y = int(round(a[1] + (b[1] - a[1]) * t))
        if 0 <= x < cols and 0 <= y < rows and grid[y][x] == " ":
            grid[y][x] = glyph
            styles[y][x] = color


def _stamp_text(
    grid: list[list[str]],
    styles: list[list[str]],
    x: int,
    y: int,
    text: str,
    color: str,
    cols: int,
    rows: int,
) -> None:
    if not (0 <= y < rows):
        return
    for index, ch in enumerate(text):
        col = x + index
        if 0 <= col < cols:
            grid[y][col] = ch
            styles[y][col] = TEXT_MARK + color  # 1.1.5 (V2): text, lifted to 4.5:1 when drawn


def _fit(text: str, cols: int) -> str:
    return text[:cols]


TEXT_MARK = "T:"


@lru_cache(maxsize=256)
def _lift(colour: str, background: str, surface: str) -> str:
    return readable_on(colour, (background, surface), 4.5)


def text_ink(colour: str, pal: Palette) -> str:
    """1.1.5 (V2): a colour for words in the mesh view (labels, captions) that reads 4.5:1 on the view."""
    return _lift(colour, pal.background, pal.surface)


def edge_ink(colour: str, pal: Palette) -> str:
    """1.1.6: spokes (including the illustrative '~') are non-text graphics. They read at least 3:1 on the
    background and the surface, and 4.5:1 wherever a lift can reach it (readable_on always can)."""
    return _lift(colour, pal.background, pal.surface)


def _resolve(style: str, pal: Palette) -> str:
    if style.startswith(TEXT_MARK):
        return text_ink(style[len(TEXT_MARK):], pal)
    return edge_ink(style, pal) if style else pal.foreground


def _text_from(grid: list[list[str]], styles: list[list[str]], pal: Palette) -> Text:
    out = Text(no_wrap=True, overflow="crop")
    for y, row in enumerate(grid):
        run = ""
        color = ""
        for ch, style in zip(row, styles[y], strict=True):
            if style != color and run:
                out.append(run, style=_resolve(color, pal))
                run = ""
            color = style
            run += ch
        if run:
            out.append(run, style=_resolve(color, pal))
        if y < len(grid) - 1:
            out.append("\n")
    return out
