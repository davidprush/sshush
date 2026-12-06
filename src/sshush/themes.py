"""Theme palettes from Dirlume 1.1.1, reused under its MIT license.

Copyright (c) 2026 Dirlume contributors.

Established themes use their published palettes. Pride, Lux Marble, Koi,
Starship, and Powerlevel10k are Dirlume originals. Names and semantic colors
are unchanged. See NOTICE and docs/THEMES.md.

1.0.1 (App Design Template 1.0): the default is HUDdy, the God's Eye HUD palette under David's name for it
(23rd theme). ``gods-eye-hud`` is accepted as an alias. A 1.0.0 settings file is switched to HUDdy once
(``Settings.migrate_theme``, flag ``theme_migrated_101``); after that a saved theme is never overridden.
GitHub Dark is unified on the template values: primary #4493f8, muted #8b949e, panel #21262d.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from functools import cache
from typing import Any

DEFAULT = "huddy"
# Legacy and alternative ids that load as a palette id (template 1.0: settings keep ``gods-eye-hud`` working).
ALIASES = {"gods-eye-hud": "huddy"}


# 0.7.0: Dirlume 1.7.x outline buttons. The ``btn-*`` theme variables come from
# each palette (Dirlume layout.button_tokens, MIT). Colour helpers below are the
# same small functions Dirlume uses.
BUTTON_ROLES = ("primary", "neutral", "dismiss", "danger")


def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def mix(a: str, b: str, t: float) -> str:
    """``a`` moved ``t`` (0..1) of the way towards ``b``, as #rrggbb."""
    (r1, g1, b1), (r2, g2, b2) = _hex(a), _hex(b)
    return "#{:02x}{:02x}{:02x}".format(*(round(x + (y - x) * t) for x, y in ((r1, r2), (g1, g2), (b1, b2))))


def _lum(c: str) -> float:
    def ch(v: int) -> float:
        s = v / 255
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4

    r, g, b = _hex(c)
    return 0.2126 * ch(r) + 0.7152 * ch(g) + 0.0722 * ch(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


# 1.1.4 (V2, house no-pure-white rule): the lightest colour SSHush ever computes (GitHub's canvas-subtle).
NEAR_WHITE = "#f6f8fa"
# 1.1.4 (V1): every label (pane titles, status-bar labels) reads at least 4.5:1.
# 1.1.5 (V2): all text reads at least 4.5:1 in every theme (muted text, placeholders, the active tab, the focused pane
# title, status values, menu titles). A disabled button keeps a dimmer label on purpose, at least 3:1 (V1).
LABEL_MIN = 4.5
MUTED_MIN = 4.5
DISABLED_MIN = 3.2


def readable_on(colour: str, grounds: tuple[str, ...], minimum: float = 4.5) -> str:
    """``colour`` lifted (``readable``) until it reads ``minimum`` on every one of ``grounds``."""
    c = colour
    for _ in range(6):
        low = [g for g in grounds if contrast(c, g) < minimum]
        if not low:
            return c
        c = readable(c, min(low, key=lambda g: contrast(c, g)), minimum + 0.05)
    return c


def readable(colour: str, on: str, minimum: float = 3.0) -> str:
    """``colour`` moved towards black or white (away from ``on``) until it has ``minimum`` contrast on ``on``."""
    target = "#000000" if _lum(on) > 0.18 else NEAR_WHITE
    for i in range(21):
        c = mix(colour, target, i / 20)
        if contrast(c, on) >= minimum:
            return c
    return target


def button_tokens(p: Any) -> dict[str, str]:
    """Cached: Textual asks for a theme's variables often, and the contrast search is not free."""
    return dict(_button_tokens(p))


@cache
def _button_tokens(p: Any) -> tuple[tuple[str, str], ...]:
    return tuple(_compute_button_tokens(p).items())


def _compute_button_tokens(p: Any) -> dict[str, str]:
    """The ``btn-*`` theme variables for palette ``p`` (Dirlume 1.7.x): accept = success, danger = error,
    neutral = foreground/background grey, dismiss = muted, focus = primary. Labels read 4.5:1."""
    fg, bg, sf = p.foreground, p.background, p.surface
    hues = {"primary": p.success, "neutral": mix(fg, bg, 0.3), "dismiss": p.muted, "danger": p.error}
    out: dict[str, str] = {}
    for role, hue in hues.items():
        out[f"btn-{role}-border"] = mix(hue, bg, 0.45)
        out[f"btn-{role}-hover"] = hue
        out[f"btn-{role}-pressed"] = mix(hue, fg, 0.25)
        out[f"btn-{role}-pressed-bg"] = mix(hue, bg, 0.86)
        base = mix(hue, fg, 0.15) if role in ("primary", "danger") else hue
        text = readable(base, bg, 4.5)
        if contrast(text, sf) < 4.5:
            text = readable(text, sf, 4.5)
        out[f"btn-{role}-text"] = text
        out[f"btn-{role}-text-hover"] = readable(mix(text, fg, 0.4), sf, 4.5)
        out[f"btn-{role}-focus"] = p.primary
    # 1.0.1: disabled labels keep 4.5:1 on the surface too (template 1.0 V11); the dim border marks them disabled.
    # 1.1.5 (V1): a disabled label is deliberately dimmer than every enabled one, but still 3:1 or better.
    out["btn-disabled-text"] = readable_on(mix(p.muted, bg, 0.45), (sf, bg), DISABLED_MIN)
    out["btn-disabled-border"] = mix(p.muted, bg, 0.65)
    return out


def label_tokens(p: Any) -> dict[str, str]:
    """1.1.4 (V1) label colours, cached like the button tokens.

    * ``label-dim``: the title and subtitle of an unfocused pane (Hosts, Selected, '6 hosts'). Textual draws them in
      the 40% border colour (HUDdy #2a6275 on #080e19, 2.85:1); now the muted hue lifted to 4.5:1 on the background.
    * ``hud-label``: the text of a status-bar label (MODE, HOSTS, ... HELP) and the brand on the primary fill: the
      background colour when it reads 4.5:1 (HUDdy, Slate, most dark themes), else lifted to 4.5:1.
    * ``text-muted``: unchanged unless it is under 3:1 on the background or the surface (then lifted to 3:1).
    """
    return dict(_label_tokens(p))


@cache
def _label_tokens(p: Any) -> tuple[tuple[str, str], ...]:
    dim = readable(p.muted, p.background, LABEL_MIN)
    hud = p.background if contrast(p.background, p.primary) >= LABEL_MIN else readable(p.background, p.primary, LABEL_MIN)
    grounds = (p.background, p.surface, _boost(p))
    muted = readable_on(p.muted, grounds, MUTED_MIN)
    # 1.1.5 (V1): placeholders, Select prompts and their arrow read 4.5:1 on an input (surface, focused or not)
    placeholder = readable_on(mix(p.muted, p.surface, 0.15), (p.surface, _focus_ground(p), p.background), LABEL_MIN)
    return (
        ("label-dim", dim), ("hud-label", hud), ("text-muted", muted), ("text-disabled", placeholder),
        ("text-placeholder", placeholder),
        # 1.1.5 (V2): the focused pane title, the status-bar values and the menu titles read 4.5:1
        ("label-focus", readable_on(p.primary, (p.background, p.surface), LABEL_MIN)),
        ("hud-value", readable_on(p.foreground, (p.panel,), LABEL_MIN)),
        # dialog titles and field labels, status words and tool notes: the hue, lifted to 4.5:1 where it is not
        *((f"label-{name}", readable_on(getattr(p, name), (p.background, p.surface), LABEL_MIN))
          for name in ("accent", "success", "warning", "error")),
    )


def text_foreground(p: Any) -> str:
    """1.1.5 (V2): the theme's text colour, lifted only where it reads below 4.5:1 on the background, the surface or
    a focused input (Solarized Light, 4.39:1 on its surface); every other theme keeps its foreground unchanged."""
    grounds = (p.background, p.surface, _focus_ground(p))
    if all(contrast(p.foreground, g) >= LABEL_MIN for g in grounds):
        return str(p.foreground)
    return readable_on(p.foreground, grounds, LABEL_MIN)


def _boost(p: Any) -> str:
    """Textual's $boost over the background (foreground at 4%), as drawn under the Hosts pane hint."""
    return mix(p.background, p.foreground, 0.04)


def _focus_ground(p: Any) -> str:
    """The fill of a focused Input (surface lightened a little), where a placeholder is still shown."""
    return mix(p.surface, p.foreground, 0.08)


def selection_tokens(p: Any) -> dict[str, str]:
    """1.0.3 (App Design Template 1.1 §2.5): a focused accent-filled item (tab, list row, table cursor, menu option)
    shows the theme's background as its text on the primary fill, for every dark theme whose background reaches
    4.5:1 on its primary (HUDdy #080e19 on #5ee1ff, GitHub Dark #0d1117 on #4493f8). Light themes and dark themes
    that fail the check keep Textual's automatic contrast."""
    if p.dark and contrast(p.background, p.primary) >= 4.5:
        return {"block-cursor-foreground": p.background, "block-cursor-background": p.primary}
    # 1.1.5 (V2): every other theme also gets an explicit ink on the primary fill that reads 4.5:1 (the active tab,
    # a highlighted row), instead of Textual's automatic text colour (Solarized 3.15:1, GitHub Light 4.30:1).
    ink = p.background if contrast(p.background, p.primary) >= 4.5 else readable(p.background, p.primary, 4.55)
    return {"block-cursor-foreground": ink, "block-cursor-background": p.primary}


@dataclass(frozen=True)
class Palette:
    id: str
    name: str
    dark: bool
    background: str
    surface: str
    panel: str
    foreground: str
    muted: str
    primary: str
    secondary: str
    accent: str
    success: str
    warning: str
    error: str
    branches: tuple[str, ...]

    def to_dict(self) -> dict[str, object]:
        data = asdict(self)
        data["branches"] = list(self.branches)
        return data

    def textual(self) -> Any:
        from textual.theme import Theme

        return Theme(
            name=self.id,
            primary=self.primary,
            secondary=self.secondary,
            accent=self.accent,
            foreground=text_foreground(self),
            background=self.background,
            surface=self.surface,
            panel=self.panel,
            warning=self.warning,
            error=self.error,
            success=self.success,
            dark=self.dark,
            variables={"text-muted": self.muted, "footer-key-foreground": self.accent, **button_tokens(self),
                       **selection_tokens(self), **opt_in_variables(self.id), **label_tokens(self)},
        )


# 1.1.0 (Ops Centre S4, brief Default 4): HUDdy Soft Contrast and GitHub Dark are built from huddy-theme 0.1.0, the
# single source of the shared tokens. SSHush 1.0.3 shipped its own variant of a few roles (SSHush's HUDdy Soft Contrast
# panel/foreground/secondary and status hues, and the template 1.0 GitHub Dark panel); those stay as explicit,
# reviewed overrides below so the rendered look is byte-identical to 1.0.3 (tests/test_103_soft_contrast.py and every
# snapshot). Every other role (background, surface, primary, accent, ...) comes from huddy-theme unchanged.
SSHUSH_VARIANT: dict[str, dict[str, Any]] = {
    "huddy": {
        "panel": "#132643",
        "foreground": "#c0d0da",
        "muted": "#78a2be",
        "secondary": "#94f1fb",
        "success": "#34d399",
        "warning": "#fbbf24",
        "error": "#fb7185",
        "branches": ("#5ee1ff", "#34d399", "#fbbf24", "#fb7185", "#a5f3fc", "#78a2be", "#3ef0ff", "#64d2ff"),
    },
    "github-dark": {
        "panel": "#21262d",  # 1.0.1: template 1.0 unified GitHub Dark panel
    },
}
_PALETTE_FIELDS = ("id", "name", "dark", "background", "surface", "panel", "foreground", "muted", "primary",
                   "secondary", "accent", "success", "warning", "error", "branches")


def _from_huddy_theme(theme_id: str) -> Palette:
    """SSHush's palette for a huddy-theme id: the huddy-theme tokens, then SSHush's 1.0.3 variant overrides."""
    import huddy_theme

    source = huddy_theme.ALL_BY_ID[theme_id]
    values: dict[str, Any] = {name: getattr(source, name) for name in _PALETTE_FIELDS}
    values.update(SSHUSH_VARIANT.get(theme_id, {}))
    values["branches"] = tuple(values["branches"])
    return Palette(**values)


PALETTES: tuple[Palette, ...] = (
    Palette(
        "tokyo-night",
        "Tokyo Night",
        True,
        "#1a1b26",
        "#24283b",
        "#414868",
        "#c0caf5",
        "#787c99",
        "#7aa2f7",
        "#bb9af7",
        "#7dcfff",
        "#9ece6a",
        "#e0af68",
        "#f7768e",
        ("#7aa2f7", "#bb9af7", "#7dcfff", "#9ece6a", "#e0af68", "#f7768e", "#73daca", "#ff9e64"),
    ),
    Palette(
        "solarized-dark",
        "Solarized Dark",
        True,
        "#002b36",
        "#073642",
        "#0d4a58",
        "#93a1a1",
        "#839496",
        "#268bd2",
        "#6c71c4",
        "#2aa198",
        "#859900",
        "#b58900",
        "#dc322f",
        ("#268bd2", "#2aa198", "#859900", "#b58900", "#cb4b16", "#d33682", "#6c71c4", "#dc322f"),
    ),
    Palette(
        "solarized-light",
        "Solarized Light",
        False,
        "#fdf6e3",
        "#eee8d5",
        "#e4dcc4",
        "#586e75",
        "#7d8f95",
        "#268bd2",
        "#6c71c4",
        "#2aa198",
        "#859900",
        "#b58900",
        "#dc322f",
        ("#268bd2", "#2aa198", "#859900", "#b58900", "#cb4b16", "#d33682", "#6c71c4", "#dc322f"),
    ),
    Palette(
        "gruvbox",
        "Gruvbox",
        True,
        "#282828",
        "#3c3836",
        "#504945",
        "#ebdbb2",
        "#a89984",
        "#83a598",
        "#d3869b",
        "#8ec07c",
        "#b8bb26",
        "#fabd2f",
        "#fb4934",
        ("#83a598", "#d3869b", "#8ec07c", "#b8bb26", "#fabd2f", "#fe8019", "#fb4934", "#458588"),
    ),
    Palette(
        "dracula",
        "Dracula",
        True,
        "#282a36",
        "#343746",
        "#44475a",
        "#f8f8f2",
        "#6272a4",
        "#bd93f9",
        "#ff79c6",
        "#8be9fd",
        "#50fa7b",
        "#f1fa8c",
        "#ff5555",
        ("#bd93f9", "#ff79c6", "#8be9fd", "#50fa7b", "#f1fa8c", "#ffb86c", "#ff5555", "#6272a4"),
    ),
    Palette(
        "monokai",
        "Monokai",
        True,
        "#272822",
        "#33342c",
        "#49483e",
        "#f8f8f2",
        "#75715e",
        "#66d9ef",
        "#ae81ff",
        "#a6e22e",
        "#a6e22e",
        "#e6db74",
        "#f92672",
        ("#66d9ef", "#a6e22e", "#e6db74", "#fd971f", "#f92672", "#ae81ff", "#78dce8", "#ab9df2"),
    ),
    Palette(
        "tomorrow-night",
        "Tomorrow Night",
        True,
        "#1d1f21",
        "#282a2e",
        "#373b41",
        "#c5c8c6",
        "#969896",
        "#81a2be",
        "#b294bb",
        "#8abeb7",
        "#b5bd68",
        "#f0c674",
        "#cc6666",
        ("#81a2be", "#b294bb", "#8abeb7", "#b5bd68", "#f0c674", "#de935f", "#cc6666", "#c5c8c6"),
    ),
    Palette(
        "material-dark",
        "Material Dark",
        True,
        "#212121",
        "#292929",
        "#3a3a3a",
        "#eeffff",
        "#808080",
        "#82aaff",
        "#c792ea",
        "#89ddff",
        "#c3e88d",
        "#ffcb6b",
        "#f07178",
        ("#82aaff", "#c792ea", "#89ddff", "#c3e88d", "#ffcb6b", "#f78c6c", "#f07178", "#80cbc4"),
    ),
    _from_huddy_theme("github-dark"),  # 1.1.0: tokens from huddy-theme 0.1.0 (+ SSHUSH_VARIANT)
    Palette(
        "github-light",
        "GitHub Light",
        False,
        "#f6f8fa",  # 1.1.4 (V2): was pure white; primer canvas-subtle (house no-pure-white rule)
        "#eaeef2",  # 1.1.4: was #f6f8fa (now the background); primer neutral-subtle keeps the surface step
        "#d0d7de",
        "#1f2328",
        "#656d76",
        "#0969da",
        "#8250df",
        "#1b7c83",
        "#1a7f37",
        "#9a6700",
        "#cf222e",
        ("#0969da", "#8250df", "#1b7c83", "#1a7f37", "#9a6700", "#bc4c00", "#cf222e", "#bf3989"),
    ),
    Palette(
        "pride",
        "Pride",
        True,
        "#1b1a22",
        "#24222e",
        "#353244",
        "#f5f3ff",
        "#a19cb8",
        "#4d7cff",
        "#b25cff",
        "#5bcefa",
        "#3ccf6e",
        "#ffe14d",
        "#ff4d4d",
        ("#ff4d4d", "#ff9f1c", "#ffe14d", "#3ccf6e", "#4d7cff", "#b25cff", "#5bcefa", "#f5a9b8"),
    ),
    Palette(
        "lux-marble",
        "Lux Marble",
        False,
        "#f4f1ea",
        "#ebe6dc",
        "#d6cfc2",
        "#2b2622",
        "#7d7468",
        "#9c7a2c",
        "#5c6b73",
        "#8a6f4d",
        "#4f7a5a",
        "#b07d1f",
        "#a23b3b",
        ("#9c7a2c", "#5c6b73", "#8a6f4d", "#4f7a5a", "#b07a85", "#3e5170", "#4a4a4a", "#4f7c7a"),
    ),
    Palette(
        "koi",
        "Koi",
        True,
        "#0e1b22",
        "#142833",
        "#1f3a47",
        "#e8efe9",
        "#86a3a6",
        "#ff7a3d",
        "#e8473f",
        "#f2c14e",
        "#7fbf7f",
        "#f2c14e",
        "#ff5a4f",
        ("#ff7a3d", "#f2c14e", "#e8473f", "#f4f1e8", "#6fc3df", "#7fbf7f", "#c9a0dc", "#ffb3a7"),
    ),
    Palette(
        "starship",
        "Starship",
        True,
        "#0b0e1a",
        "#121729",
        "#1e2540",
        "#e6e9f5",
        "#7e86a8",
        "#5fd7ff",
        "#c678dd",
        "#ff6ac1",
        "#3ad97f",
        "#ffd166",
        "#ff5f6d",
        ("#5fd7ff", "#c678dd", "#ff6ac1", "#ffd166", "#3ad97f", "#ff8c42", "#7aa2ff", "#f8f8f2"),
    ),
    Palette(
        "powerlevel10k",
        "Powerlevel10k",
        True,
        "#121212",
        "#1c1c1c",
        "#303030",
        "#d0d0d0",
        "#8a8a8a",
        "#00afff",
        "#af5fff",
        "#ffaf00",
        "#5fd700",
        "#ffaf00",
        "#ff3030",
        ("#00afff", "#5fd700", "#ffaf00", "#af5fff", "#00d7d7", "#ff8700", "#ff5fd7", "#87afff"),
    ),
    Palette(
        "catppuccin",
        "Catppuccin Mocha",
        True,
        "#1e1e2e",
        "#313244",
        "#45475a",
        "#cdd6f4",
        "#9399b2",
        "#89b4fa",
        "#cba6f7",
        "#94e2d5",
        "#a6e3a1",
        "#f9e2af",
        "#f38ba8",
        ("#89b4fa", "#cba6f7", "#94e2d5", "#a6e3a1", "#f9e2af", "#fab387", "#f5c2e7", "#89dceb"),
    ),
    Palette(
        "catppuccin-latte",
        "Catppuccin Latte",
        False,
        "#eff1f5",
        "#e6e9ef",
        "#ccd0da",
        "#4c4f69",
        "#8c8fa1",
        "#1e66f5",
        "#8839ef",
        "#04a5e5",
        "#40a02b",
        "#df8e1d",
        "#d20f39",
        ("#1e66f5", "#8839ef", "#04a5e5", "#40a02b", "#df8e1d", "#fe640b", "#d20f39", "#179299"),
    ),
    Palette(
        "nord",
        "Nord",
        True,
        "#2e3440",
        "#3b4252",
        "#434c5e",
        "#eceff4",
        "#9aa5b8",
        "#88c0d0",
        "#81a1c1",
        "#8fbcbb",
        "#a3be8c",
        "#ebcb8b",
        "#bf616a",
        ("#88c0d0", "#b48ead", "#a3be8c", "#ebcb8b", "#d08770", "#81a1c1", "#8fbcbb", "#bf616a"),
    ),
    Palette(
        "one-dark",
        "One Dark",
        True,
        "#282c34",
        "#21252b",
        "#3e4451",
        "#abb2bf",
        "#7f848e",
        "#61afef",
        "#c678dd",
        "#56b6c2",
        "#98c379",
        "#e5c07b",
        "#e06c75",
        ("#61afef", "#c678dd", "#56b6c2", "#98c379", "#e5c07b", "#d19a66", "#e06c75", "#be5046"),
    ),
    Palette(
        "rose-pine",
        "Rosé Pine",
        True,
        "#191724",
        "#1f1d2e",
        "#26233a",
        "#e0def4",
        "#908caa",
        "#9ccfd8",
        "#c4a7e7",
        "#ebbcba",
        "#31748f",
        "#f6c177",
        "#eb6f92",
        ("#9ccfd8", "#c4a7e7", "#ebbcba", "#f6c177", "#eb6f92", "#31748f", "#e0def4", "#908caa"),
    ),
    Palette(
        "everforest",
        "Everforest",
        True,
        "#2d353b",
        "#343f44",
        "#475258",
        "#d3c6aa",
        "#859289",
        "#7fbbb3",
        "#d699b6",
        "#83c092",
        "#a7c080",
        "#dbbc7f",
        "#e67e80",
        ("#7fbbb3", "#d699b6", "#83c092", "#a7c080", "#dbbc7f", "#e69875", "#e67e80", "#d3c6aa"),
    ),
    Palette(
        "kanagawa",
        "Kanagawa",
        True,
        "#1f1f28",
        "#2a2a37",
        "#363646",
        "#dcd7ba",
        "#727169",
        "#7e9cd8",
        "#957fb8",
        "#7fb4ca",
        "#98bb6c",
        "#e6c384",
        "#ff5d62",
        ("#7e9cd8", "#957fb8", "#7fb4ca", "#98bb6c", "#e6c384", "#ffa066", "#d27e99", "#7aa89f"),
    ),
    # 1.0.1: HUDdy, App Design Template 1.0's default TUI theme (God's Eye HUD, renamed by David on Nov 23, 2026).
    # 1.0.3: HUDdy Soft Contrast (template 1.1 §2.1.1, Spec 1.0 §2.1, SSHush's own variant): background, surface, panel,
    # foreground and secondary are softened at their own hues (within ±2°); muted, accent, status and branches unchanged.
    _from_huddy_theme("huddy"),  # 1.1.0: tokens from huddy-theme 0.1.0 (+ SSHUSH_VARIANT)
)

# 1.1.3 (Ops Brief S24 Part C): HUDdy Slate (huddy-theme 0.2.0) is an OPT-IN alternate. It is never the default and
# never part of PALETTES / NAMES, so the Themes menu, the T picker, the t cycle, the Settings dropdown and
# ``themes list`` show exactly the 1.1.2 themes until Slate is chosen by id (``sshush themes set slate``, the
# command palette, or a settings file). Its selected rows and focused tabs are #090e18 on #78c8dc through the same
# selection_tokens rule that gives HUDdy and GitHub Dark their dark-on-accent selection.
OPT_IN: tuple[Palette, ...] = (_from_huddy_theme("slate"),)
OPT_IN_IDS: tuple[str, ...] = tuple(palette.id for palette in OPT_IN)

BY_ID = {palette.id: palette for palette in PALETTES}  # the default themes only, exactly as in 1.1.2
ALL_BY_ID = {palette.id: palette for palette in PALETTES + OPT_IN}  # plus the opt-in themes, by id
NAMES = [palette.id for palette in PALETTES]


def picker_order(enabled_opt_in: set[str] | frozenset[str] = frozenset()) -> tuple[list[Palette], list[Palette]]:
    """1.1.5 (D2): the order of the Themes menu and the T dialog. ``head`` is HUDdy (the default) and then each
    enabled opt-in theme (HUDdy Slate); ``rest`` is every other default theme in its usual order. A divider goes
    between the two. ``NAMES`` / ``PALETTES`` (the t cycle, the Settings dropdown, the CLI) are unchanged."""
    head = [BY_ID[DEFAULT], *(p for p in OPT_IN if p.id in enabled_opt_in)]
    rest = [p for p in PALETTES if p.id != DEFAULT]
    return head, rest


def opt_in_variables(theme_id: str) -> dict[str, str]:
    """Extra Textual theme variables for an opt-in palette (canonical huddy-theme tokens), else an empty dict."""
    if theme_id not in OPT_IN_IDS:
        return {}
    import huddy_theme

    source = huddy_theme.ALL_BY_ID[theme_id]
    out = {k: v for k, v in source.theme_variables().items() if isinstance(v, str)}
    out.update({k: v for k, v in getattr(huddy_theme.palette, f"{theme_id.upper()}_EXTRAS", {}).items()
                if isinstance(v, str) and v.startswith("#")})
    return out


def resolve(theme_id: object) -> str | None:
    """The palette id for ``theme_id`` (an id or an alias such as ``gods-eye-hud``; case and spaces ignored), else None."""
    if not isinstance(theme_id, str):
        return None
    key = theme_id.strip().lower()
    key = ALIASES.get(key, key)
    return key if key in ALL_BY_ID else None


def get(theme_id: str | None) -> Palette:
    return ALL_BY_ID[resolve(theme_id) or DEFAULT]


def mix(c1: str, c2: str, t: float) -> str:  # type: ignore[no-redef]  # noqa: F811 - kept from 1.0.0
    """Blend two #rrggbb colours. t=0 returns c1 and t=1 returns c2."""
    left = [int(c1[i : i + 2], 16) for i in (1, 3, 5)]
    right = [int(c2[i : i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(a + (b - a) * t):02x}" for a, b in zip(left, right, strict=False))


def rgb(color: str) -> tuple[int, int, int]:
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def contrast_ratio(foreground: str, background: str) -> float:
    def channel(value: int) -> float:
        s = value / 255
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4

    def luminance(color: str) -> float:
        r, g, b = rgb(color)
        return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)

    lighter = max(luminance(foreground), luminance(background))
    darker = min(luminance(foreground), luminance(background))
    return (lighter + 0.05) / (darker + 0.05)


# ---- 1.0.1 (App Design Template 1.0 §6.4): explicit 256- and 16-colour maps for HUDdy and GitHub Dark ----------
# Used when the console has only 256 or 16 colours, so the hierarchy (background / surface / panel) stays visible
# instead of nearest-colour collapsing it. 256 values are xterm indexes; 16 values are the standard colour names.
# Values from template 1.0 §6.4 (confirmed by David at the V13 review).
FALLBACK_256: dict[str, dict[str, int]] = {
    "huddy": dict(bg=16, surface=234, panel=236, pane=24, focus=81, text=189, muted=103, up=85, warn=215, down=203),
    "github-dark": dict(bg=16, surface=234, panel=236, pane=25, focus=69, text=195, muted=246, up=71, warn=172, down=203),
}
FALLBACK_16: dict[str, str] = dict(bg="black", surface="blue", panel="bright_black", pane="cyan", focus="bright_cyan",
                                   text="bright_white", muted="white", up="bright_green", warn="bright_yellow",
                                   down="bright_red")


def fallback_colours(theme_id: str, system: str | None) -> dict[str, str] | None:
    """Role -> exact #rrggbb of the mapped colour for Rich colour system ``system`` ("256" or "standard"), so the
    console's own downgrade lands on the mapped index. None for truecolor or a theme without a map."""
    from rich._palettes import EIGHT_BIT_PALETTE, STANDARD_PALETTE
    from rich.color import ANSI_COLOR_NAMES

    def hx(c: Any) -> str:
        return f"#{int(c[0]):02x}{int(c[1]):02x}{int(c[2]):02x}"

    from huddy_theme.palette import OPT_IN_FALLBACK_256

    table = FALLBACK_256.get(theme_id) or OPT_IN_FALLBACK_256.get(theme_id)
    if table is None:
        return None
    if system == "256":
        return {role: hx(EIGHT_BIT_PALETTE[i]) for role, i in table.items()}
    if system == "standard":
        return {role: hx(STANDARD_PALETTE[ANSI_COLOR_NAMES[name]]) for role, name in FALLBACK_16.items()}
    return None


def fallback_palette(p: Palette, system: str | None) -> Palette:
    """``p`` with its colours replaced by the 256/16-colour map (same id and name), or ``p`` unchanged."""
    from dataclasses import replace

    c = fallback_colours(p.id, system)
    if c is None:
        return p
    return replace(p, background=c["bg"], surface=c["surface"], panel=c["panel"], foreground=c["text"], muted=c["muted"],
                   primary=c["focus"], secondary=c["muted"], accent=c["focus"], success=c["up"], warning=c["warn"],
                   error=c["down"])
