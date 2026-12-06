# Themes

SSHush ships the 22 Dirlume 1.1.1 palettes plus **HUDdy** (1.0.1, App Design Template 1.0). The default for a new state directory is **HUDdy**; `huddy` and the legacy `gods-eye-hud` both load it. A 1.0.0 `settings.json` is switched to HUDdy once (`theme_migrated_101`); after that a saved theme is left alone. GitHub Dark uses the template's unified values (primary `#4493f8`, muted `#8b949e`, panel `#21262d`). With only 256 or 16 colours, HUDdy and GitHub Dark use the template's explicit fallback maps. 1.0.3 (template 1.1): HUDdy Soft Contrast (background `#080e19`, surface `#0d192c`, panel `#132643`, text `#c0d0da`, secondary `#94f1fb`; no hue changes), and a focused accent-filled tab, list row, table cursor or menu option shows the theme background as its text on the accent in every dark theme that passes 4.5:1.

Switch themes with `t` (next), `T` (picker), or `sshush themes set ID`.

| id | name | type | background | foreground | accent |
|---|---|---|---|---|---|
| `tokyo-night` | Tokyo Night | dark | `#1a1b26` | `#c0caf5` | `#7dcfff` |
| `solarized-dark` | Solarized Dark | dark | `#002b36` | `#93a1a1` | `#2aa198` |
| `solarized-light` | Solarized Light | light | `#fdf6e3` | `#586e75` | `#2aa198` |
| `gruvbox` | Gruvbox | dark | `#282828` | `#ebdbb2` | `#8ec07c` |
| `dracula` | Dracula | dark | `#282a36` | `#f8f8f2` | `#8be9fd` |
| `monokai` | Monokai | dark | `#272822` | `#f8f8f2` | `#a6e22e` |
| `tomorrow-night` | Tomorrow Night | dark | `#1d1f21` | `#c5c8c6` | `#8abeb7` |
| `material-dark` | Material Dark | dark | `#212121` | `#eeffff` | `#89ddff` |
| `github-dark` | GitHub Dark | dark | `#0d1117` | `#e6edf3` | `#39c5cf` |
| `github-light` | GitHub Light | light | `#f6f8fa` | `#1f2328` | `#1b7c83` |
| `pride` | Pride | dark | `#1b1a22` | `#f5f3ff` | `#5bcefa` |
| `lux-marble` | Lux Marble | light | `#f4f1ea` | `#2b2622` | `#8a6f4d` |
| `koi` | Koi | dark | `#0e1b22` | `#e8efe9` | `#f2c14e` |
| `starship` | Starship | dark | `#0b0e1a` | `#e6e9f5` | `#ff6ac1` |
| `powerlevel10k` | Powerlevel10k | dark | `#121212` | `#d0d0d0` | `#ffaf00` |
| `catppuccin` | Catppuccin Mocha | dark | `#1e1e2e` | `#cdd6f4` | `#94e2d5` |
| `catppuccin-latte` | Catppuccin Latte | light | `#eff1f5` | `#4c4f69` | `#04a5e5` |
| `nord` | Nord | dark | `#2e3440` | `#eceff4` | `#8fbcbb` |
| `one-dark` | One Dark | dark | `#282c34` | `#abb2bf` | `#56b6c2` |
| `rose-pine` | Rosé Pine | dark | `#191724` | `#e0def4` | `#ebbcba` |
| `everforest` | Everforest | dark | `#2d353b` | `#d3c6aa` | `#83c092` |
| `kanagawa` | Kanagawa | dark | `#1f1f28` | `#dcd7ba` | `#7fb4ca` |
| `huddy` | HUDdy (default) | dark | `#080e19` | `#c0d0da` | `#5ee1ff` |

Body-text contrast of foreground on background is checked in tests at 4.5:1. Color mode `standard` forces Textual's 16-color path. Color mode `none` installs Textual's `NoColor` filter, which replaces foreground and background with the terminal default, and status values are still words such as UNTESTED and VERIFIED. `NO_COLOR` and `--plain` keep the helper CLI in plain text.

Terminal-window opacity is a terminal setting, not an SSHush setting.
