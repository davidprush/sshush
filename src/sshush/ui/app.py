"""Keyboard-first Stage 3 TUI. Demo state is labeled and cannot mutate the network."""

from __future__ import annotations

import inspect
import os
import threading
import time
from collections import deque
from functools import partial
from pathlib import Path
from typing import Any

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    Input,
    Label,
    ListItem,
    ListView,
    Select,
    Static,
    TabbedContent,
    TabPane,
    TextArea,
)

from sshush import PROJECT_URL, __version__
from sshush.backend import MESH_ACTIONS, RETAINED_ACTIONS, Backend, Preview
from sshush.errors import SSHushError
from sshush.present import presentation
from sshush.themes import DEFAULT, NAMES, OPT_IN, OPT_IN_IDS, PALETTES, fallback_palette, get, picker_order
from sshush.ui.dialogs import (
    DIALOG_CSS,
    DeviceForm,
    DiscoverDialog,
    HelpModal,
    RemoveDevice,
    ThemeModal,
    TopologyHelp,
)
from sshush.ui.dlayout import (
    ACTIVITY_H,
    KEY_HINT,
    SHORT_CLASS,
    SHORT_H,
    HudCheckbox,
    button_tcss,
    button_width,
    state_label,
    style_buttons,
)
from sshush.ui.hudfit import Pair as HudPair
from sshush.ui.hudfit import fit as hud_fit
from sshush.ui.menubar import SEP, Item, Menu, MenuBar, MenuScreen
from sshush.ui.meshview import MeshView
from sshush.validate import color_mode

_TABS = (
    "tab-inventory",
    "tab-topology",
    "tab-enroll",
    "tab-keys",
    "tab-jobs",
    "tab-settings",
)


class SSHushApp(App[None]):
    TITLE = "SSHush"
    SUB_TITLE = __version__
    ENABLE_COMMAND_PALETTE = False
    ESCAPE_TO_MINIMIZE = False
    CSS = DIALOG_CSS + button_tcss() + """
    Screen { background: $background; color: $foreground; }
    SSHushModal, DeviceForm, RemoveDevice, ThemeModal, HelpModal, TopologyHelp, DiscoverDialog {
        align: center middle;
        background: $background 40%;
    }
    /* 0.7.0: Dirlume 1.7.3 main screen: menu bar, key list pane | interaction pane, activity + status bar */
    #menubar { dock: top; height: 1; width: 100%; }
    #theme-select { width: 22; height: 1; }
    #theme-select > SelectCurrent { height: 1; border: none; padding: 0 1; }
    #theme-select > SelectOverlay {
        max-height: 24; width: 24; background: $surface; border: round $accent;
    }
    #body { height: 1fr; }
    #sidebar { width: 38%; min-width: 24; height: 1fr; padding: 0; border: round $primary 40%; }
    #sidebar:focus-within { border: round $primary; }
    /* 1.1.4 (V1): an unfocused pane keeps its dim border; its title and subtitle read 4.5:1 ($label-dim) */
    #sidebar, #main-tabs { border-title-color: $label-dim; border-subtitle-color: $label-dim; }
    /* 1.1.5 (V2): the focused pane title and subtitle read 4.5:1 ($label-focus is $primary lifted where needed) */
    #sidebar:focus-within, #main-tabs:focus-within { border-title-color: $label-focus; border-subtitle-color: $label-focus; }
    /* 1.1.4 (V3): under 88 columns the Hosts pane sits above the Selected pane (b hides it) */
    #body.stacked { layout: vertical; }
    #body.stacked #sidebar { width: 100%; min-width: 0; }
    #view-label { width: 100%; height: 1; padding: 0 1; color: $text-muted; background: $boost; }
    #sidebar-note { height: 1; color: $text-muted; padding: 0 1; }
    #sidebar.narrow-hidden { display: none; }
    #device-list { height: 1fr; background: transparent; }
    /* 1.1.5 (V6): a short host list is followed by a one-line hint instead of a tall empty pane */
    #hosts-foot { height: 1; padding: 0 1; color: $text-muted; display: none; }
    /* 1.1.5 (V5): scrollbars draw a theme-coloured thumb on a panel-coloured track */
    * { scrollbar-background: $panel; scrollbar-background-hover: $panel; scrollbar-background-active: $panel;
        scrollbar-color: $primary 55%; scrollbar-color-hover: $primary 80%; scrollbar-color-active: $primary;
        scrollbar-corner-color: $panel; }
    /* 1.1.5 (V1): a Select prompt and its arrow read 4.5:1 like an Input placeholder */
    SelectCurrent Static#label, SelectCurrent .arrow { color: $text-placeholder; }
    SelectCurrent.-has-value Static#label { color: $foreground; }
    #main-tabs { width: 1fr; height: 1fr; margin: 0 0 0 1; border: round $primary 40%; }
    #main-tabs:focus-within { border: round $primary; }
    #main-tabs Tabs Tab { padding: 0; margin: 0 1 0 0; color: $text-muted; text-style: none; }
    #main-tabs Tabs Tab.-active { text-style: none; }
    /* 1.0.3 (template 1.1 §2.5): $foreground only while the strip is unfocused; focused, the active tab keeps the
       theme's block cursor ($background text on the accent fill). */
    #main-tabs Tabs:blur Tab.-active { color: $foreground; }
    #main-tabs Tabs:focus Tab.-active { color: $block-cursor-foreground; background: $block-cursor-background; }
    TabPane { padding: 0 1; }
    /* 1.1.4 (V4): the activity panel is as tall as its lines (3 to 8 rows); the panes above get the rest */
    #activity { height: auto; max-height: 8; padding: 0 1; background: $surface; border-top: solid $panel;
                color: $foreground;
                text-wrap: nowrap; text-overflow: ellipsis; }
    #activity.hidden { display: none; }
    #hud { height: 2; padding: 0; background: $panel; color: $hud-value; text-wrap: nowrap; text-overflow: ellipsis; }
    DataTable > .datatable--header { color: $hud-value; }  /* 1.1.5 (V2): 4.5:1 on the panel-coloured header */
    .status-verified { color: $label-success; text-style: bold; }
    .status-failed { color: $label-error; text-style: bold; }
    .status-partial { color: $label-warning; text-style: bold; }
    .status-muted { color: $text-muted; }
    #preview-body, #topology-view, #inventory-detail, #policy-view, #job-detail, #check-preview-body {
        padding: 0 1;
    }
    #topology-view { height: auto; max-height: 6; }
    #inventory-detail, #policy-view, #job-detail, #preview-body, #check-preview-body { height: auto; }
    #about-stages { height: auto; padding: 0; }
    #paste-key { height: 4; }
    Input { height: 1; padding: 0 1; border: none; background: $surface; }
    Select { height: 1; }
    Checkbox { height: 1; border: none; padding: 0; background: transparent; }
    Checkbox:focus { border: none; text-style: none; }
    Checkbox:focus > .toggle--label { color: $label-focus; background: transparent; text-style: none; }
    Select > SelectCurrent { height: 1; border: none; padding: 0 1; }
    Button { max-width: 100%; }
    Input, Select { min-width: 0; max-width: 100%; }
    TabPane Label, .dialog Label { width: 100%; height: auto; }
    .row { height: auto; width: 100%; }
    .row > * { width: 1fr; height: 1; min-width: 0; max-width: 100%; margin: 0; }
    .row > Button { height: 3; }
    .row > Button, .row > Checkbox { width: auto; }
    .buttons { width: 100%; height: auto; }
    .buttons Button { width: auto; max-width: 100%; min-width: 0; margin: 0 1 0 0; }
    #topo-hint, #check-status, #service-status { height: 1; }
    #key-error { height: auto; }
    .ascii-mode #sidebar, .ascii-mode #main-tabs { border: ascii $primary 40%; }
    .ascii-mode #activity { border-top: ascii $panel; }
    MenuScreen { background: transparent; }
    #theme-label { width: 14; color: $text-muted; }
    """
    BINDINGS = [
        Binding("f10", "open_menu(0)", show=False),
        Binding("q", "quit", show=False),
        Binding("n", "new_device", show=False),
        Binding("e", "edit_device", show=False),
        Binding("x", "remove_device", show=False),
        Binding("t", "next_theme", show=False),
        Binding("T", "theme_modal", show=False),
        Binding("b", "toggle_sidebar", show=False),
        Binding("A", "toggle_activity", show=False),
        Binding("r", "refresh", show=False),
        Binding("question_mark", "help", show=False),
        Binding("1", "show_tab('tab-inventory')", show=False),
        Binding("2", "show_tab('tab-topology')", show=False),
        Binding("3", "show_tab('tab-enroll')", show=False),
        Binding("4", "show_tab('tab-keys')", show=False),
        Binding("5", "show_tab('tab-jobs')", show=False),
        Binding("6", "show_tab('tab-settings')", show=False),
        Binding("m", "mesh_screen", show=False),
        Binding("s", "sync_screen", show=False),
        Binding("l", "tasks_screen", show=False),
        Binding("c", "config_screen", show=False),
        Binding("g", "github_screen", show=False),
        Binding("u", "changes_screen", show=False),
        Binding("p", "policy_screen", show=False),
    ]

    def __init__(self, state_dir: Path | None = None, *, demo: bool = False) -> None:
        super().__init__()
        self.backend = Backend(state_dir, demo=demo)
        self.selected_device_id = ""
        self._sidebar_choice: bool | None = self.backend.settings.load()["sidebar_hidden"]
        self._tabs_ready = False
        self._committed_fingerprint = ""
        self._svc_running = False
        self.pending_preview: Preview | None = None
        self.pending_check: Preview | None = None
        self.selected_job_id = ""
        self._check_cancel: threading.Event | None = None
        self._menu_open = False
        self._handoff = False
        self._return_focus: Any = None
        self._opted_in: set[str] = set()
        self._activity: deque[str] = deque(maxlen=ACTIVITY_H - 3)
        self.menus = self._build_menus()

    @property
    def available_themes(self) -> dict[str, Any]:
        """The 22 Dirlume themes plus HUDdy (1.0.1, the default). With only 256 or 16 colours, HUDdy and GitHub Dark
        use their explicit fallback maps (template 1.0 §6.4) so background, surface and panel stay distinct."""
        # 1.1.3: an opt-in theme (HUDdy Slate) is listed once it has been chosen (saved theme, ``themes set``, action);
        # until then the list is exactly the 1.1.2 themes.
        opted_in: set[str] = getattr(self, "_opted_in", set())
        shown = PALETTES + tuple(palette for palette in OPT_IN if palette.id in opted_in)
        return {palette.id: self._palette_for_console(palette).textual() for palette in shown}

    def _palette_for_console(self, palette: Any) -> Any:
        # The console is not yet created while App.__init__ runs. A headless app (tests, snapshots) has no terminal
        # to degrade for, so it always keeps the exact tokens and never depends on the caller's TERM.
        console = getattr(self, "console", None)
        system = None if self.ansi_color or console is None or self.is_headless else console.color_system
        return fallback_palette(palette, system)

    def get_theme(self, theme_name: str) -> Any:
        themes = self.available_themes
        return themes.get(theme_name) or themes[DEFAULT]

    # Single keys below are app shortcuts on the main screen only. Inside a
    # dialog or menu they are typed text or ignored, so they never switch the
    # tab, open a second dialog, or quit behind an overlay.
    _MAIN_ONLY = {
        "quit", "new_device", "edit_device", "remove_device", "next_theme", "theme_modal",
        "toggle_sidebar", "toggle_activity", "refresh", "help", "show_tab",
        "mesh_screen", "sync_screen", "tasks_screen", "config_screen", "github_screen", "changes_screen",
    }

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action in self._MAIN_ONLY and len(self.screen_stack) > 1:
            return False
        return True

    def _overlay(self, screen: Any, callback: Any = None) -> None:
        """Open an overlay and, when it closes, return focus to where it was.

        A menu that opens a dialog hands its saved focus on, so closing the
        dialog returns to the pane control that was focused before the menu.
        """
        if len(self.screen_stack) == 1 and not getattr(self, "_handoff", False):
            self._return_focus = self.focused
        self._handoff = False

        def done(result: Any) -> None:
            if callback is not None:
                callback(result)
            if len(self.screen_stack) == 1 and not getattr(self, "_handoff", False):
                target = getattr(self, "_return_focus", None)
                self.call_after_refresh(self._restore_focus, target)

        self.push_screen(screen, done)

    def _restore_focus(self, target: Any) -> None:
        if len(self.screen_stack) > 1:
            return
        if target is not None and target.is_attached and target.focusable and target.display:
            self.set_focus(target)
        else:
            self.set_focus(None)

    def compose(self) -> ComposeResult:
        options = [(palette.name, palette.id) for palette in PALETTES]
        yield MenuBar(self.menus, brand=f"SSHush {__version__}", id="menubar")
        with Horizontal(id="body"):
            with Vertical(id="sidebar") as sidebar:
                sidebar.border_title = "Hosts"
                # 1.1.5 (V4): key hints drawn like the status-bar labels
                yield Label(f"Devices  {KEY_HINT.format(key='n')} add · {KEY_HINT.format(key='Enter')} select",
                            id="view-label")
                yield Static("", id="sidebar-note")
                yield ListView(id="device-list")
                yield Static("", id="hosts-foot")
            with TabbedContent(id="main-tabs") as tabs:
                tabs.border_title = "Selected"
                with TabPane("Inventory", id="tab-inventory"):
                    yield Static(
                        "No device selected. Press n to add one. Nothing is trusted yet.",
                        id="inventory-detail",
                    )
                with TabPane("Topology", id="tab-topology"):
                    with VerticalScroll():
                        yield Label("2D plan or text. Focus the mesh to pan and zoom.", id="topo-hint")
                        yield MeshView(id="mesh-view")
                        yield Static("", id="topology-view")
                        with Horizontal(classes="row"):
                            yield Select([], prompt="This machine (origin local)", id="check-src", allow_blank=True)
                            yield Select([], prompt="Destination device", id="check-dst", allow_blank=True)
                        with Horizontal(classes="row"):
                            yield Select([], prompt="Endpoint", id="check-endpoint", allow_blank=True)
                            yield Select([], prompt="Purpose key", id="check-key", allow_blank=True)
                        with Horizontal(classes="buttons"):
                            yield Button("Preview directed check", id="check-preview")
                            yield Button("Approve and run", id="check-run", disabled=True)
                            yield Button("Cancel check", id="check-cancel")
                        yield Static("No directed check has been previewed.", id="check-preview-body")
                        with Horizontal(classes="row"):
                            yield Input(placeholder="Type the confirmation exactly", id="check-confirm")
                            yield Input(
                                placeholder="Passphrase, not saved",
                                password=True,
                                id="check-pass",
                            )
                        yield Static("", id="check-status")
                with TabPane("Enrollment", id="tab-enroll"):
                    with VerticalScroll():
                        yield Label("Endpoint")
                        yield Select([], prompt="Endpoint", id="enroll-endpoint", allow_blank=True)
                        yield Label("Committed fingerprint (type it before any scan or paste)")
                        yield Input(placeholder="SHA256:...", id="fp-input")
                        yield Button("Commit fingerprint", id="fp-commit")
                        yield Label("Paste the host public key")
                        yield TextArea(id="paste-key")
                        yield Button("Preview pin", id="enroll-preview")
                        yield Static(
                            "No enrollment preview yet. A preview does not trust the host.", id="preview-body"
                        )
                        yield Input(placeholder="Retype the fingerprint to approve", id="approve-confirm")
                        yield Button("Approve pin", id="approve-enroll", disabled=True)
                with TabPane("Keys", id="tab-keys"):
                    with VerticalScroll():
                        with Horizontal(classes="row"):
                            yield Input(placeholder="Purpose, for example mesh", id="key-purpose")
                            yield Input(placeholder="Comment, for example alice@lab", id="key-comment")
                        with Horizontal(classes="row"):
                            yield Input(placeholder="Passphrase", password=True, id="key-pass")
                            yield Input(placeholder="Passphrase again", password=True, id="key-pass-again")
                        with Horizontal(classes="buttons"):
                            yield Button("Generate protected key", id="key-generate")
                            yield Button("Generate without a passphrase", id="key-generate-open")
                        yield Static("", id="key-error")
                        yield DataTable(id="key-table")
                        yield Button("Preview local authorized_keys copy", id="local-key-preview")
                with TabPane("Jobs", id="tab-jobs"):
                    yield Static("Checks and pins recorded in this directory.", id="service-status")
                    with Horizontal(classes="buttons"):
                        yield Button("Refresh", id="job-refresh")
                        yield Button("Cancel selected", id="job-cancel")
                    yield DataTable(id="job-table")
                    yield Static("Select a job. PARTIAL and FAILED are not success.", id="job-detail")
                with TabPane("Settings", id="tab-settings"):
                    with VerticalScroll():
                        yield Static("", id="theme-name")
                        yield HudCheckbox("ASCII glyphs", id="ascii-toggle")
                        yield Label("Color mode: auto, truecolor, standard, or none")
                        yield Input(value="auto", placeholder="auto, truecolor, standard, none", id="color-mode")
                        with Horizontal(classes="row"):
                            yield Label("Theme", id="theme-label")
                            yield Select(
                                options,
                                value=DEFAULT,
                                prompt="Theme",
                                id="theme-select",
                                allow_blank=False,
                            )
                        with Horizontal(classes="buttons"):
                            yield Button("Save appearance", id="save-appearance")
                            yield Button("Choose theme", id="theme-open")
                        yield Static(self._about(), id="about-stages")
        yield Static("", id="activity", markup=False)
        yield Static("", id="hud")

    def _compact_buttons(self) -> None:
        """0.7.0: Dirlume 1.7.2 compact rounded buttons (role colours, one label row, no bold)."""
        style_buttons(self)

    async def on_mount(self) -> None:
        for palette in PALETTES + OPT_IN:
            self.register_theme(self._palette_for_console(palette).textual())
        # 1.0.2: the status bar (THEME label and every chip) is redrawn whenever the active theme changes, by any path:
        # Themes menu, t/T, the Settings dropdown, the command palette, a saved or aliased theme at startup.
        self.theme_changed_signal.subscribe(self, self._on_theme_changed)
        # 1.0.1: a settings file from 1.0.0 is switched to HUDdy once; every later pick is kept.
        migrated = self.backend.settings.migrate_theme()
        saved = self.backend.settings.load()
        self._ensure_theme_option(str(saved["theme"]))
        self.theme = str(saved["theme"])
        select = self.query_one("#theme-select", Select)
        if select.value != self.theme:
            select.value = self.theme
        self.query_one("#ascii-toggle", Checkbox).value = bool(saved["ascii"])
        self.query_one("#color-mode", Input).value = str(saved["color_mode"])
        self._apply_appearance()
        self.query_one("#main-tabs", TabbedContent).active = str(saved["active_tab"])
        self.query_one(MeshView).set_mode(str(saved["topology_mode"]))
        self._sidebar_choice = saved["sidebar_hidden"]
        self.set_class(self.size.height < SHORT_H, SHORT_CLASS)
        self._apply_activity(self.size.height)
        self._apply_sidebar(self.size.width)
        self._tabs_ready = True
        self._compact_buttons()
        self._fit_rows()
        self.call_after_refresh(self._fit_rows)
        table = self.query_one("#key-table", DataTable)
        table.add_columns("Purpose", "Fingerprint", "Passphrase")
        jobs = self.query_one("#job-table", DataTable)
        jobs.add_columns("ID", "Action", "Status", "Error")
        self._svc_running = False
        await self.refresh_all()
        self.set_interval(2.0, self._poll_service)
        if migrated:
            self._log_activity("Theme: SSHush 1.0.1 switched you to HUDdy once. Switch back any time from Themes (t or T).")
        self._colour_note()

    def _colour_note(self) -> None:
        """1.0.1 (template 1.0 §6.2): over ssh without a 24-bit signal, say so once in the activity panel."""
        from sshush.remote import WARNING_SHORT, truecolor

        if os.environ.get("SSH_CONNECTION") and not os.environ.get("NO_COLOR") and not truecolor():
            self._log_activity(WARNING_SHORT, "warning")

    def _about(self) -> str:
        return "\n".join(
            [
                "About",
                f"SSHush {__version__}",
                "A keyboard-first terminal app for a small SSH mesh you own.",
                "Features: inventory, network discovery with subnet approval,",
                "SSH key creation, enrollment with pinned host keys,",
                "directed SSH checks, and 2D or text topology.",
                "Mesh menu: fleet and matrix (m), sync assignments (s),",
                "LaunchAgent tasks (l), app config and shell env (c),",
                "GitHub SSH keys (g), changes and undo (u). Also sshush --help.",
                "Respects NO_COLOR.",
                f"State: {state_label(self.backend.paths.root, demo=bool(self.backend.demo))}",
                f"Project: {PROJECT_URL}",
            ]
        )

    def _apply_appearance(self) -> None:
        saved = (
            self.backend.settings.load()
            if self.backend.settings.exists()
            else {"ascii": False, "color_mode": "auto"}
        )
        mode = str(saved.get("color_mode", "auto"))
        if mode in {"standard", "none"}:
            self.ansi_color = True
        elif mode == "truecolor":
            self.ansi_color = False
        from textual.filter import NoColor

        self._filters = [item for item in self._filters if not isinstance(item, NoColor)]
        if mode == "none" or os.environ.get("NO_COLOR"):
            # An explicitly set NO_COLOR always wins over the saved mode.
            self.no_color = True
            self._filters.append(NoColor())
            self.add_class("no-color")
        else:
            self.no_color = False
            self.remove_class("no-color")
        if saved.get("ascii"):
            self.add_class("ascii-mode")
        else:
            self.remove_class("ascii-mode")
        self.query_one("#theme-name", Static).update(f"Theme {self.theme} ({get(self.theme).name})")
        if self.query(MeshView) and self.query_one(MeshView).mesh is not None:
            self._fill_topology()

    def on_resize(self, event: Any) -> None:
        self.call_after_refresh(self._update_status)  # 1.1.4 (V3): refit the status bar to the new width
        self.set_class(event.size.height < SHORT_H, SHORT_CLASS)
        self._apply_activity(event.size.height)
        self._apply_sidebar(event.size.width)
        self._fit_rows()
        # The tab strip width is only known after the next layout pass.
        self.call_after_refresh(self._fit_rows)

    def _fit_rows(self) -> None:
        """Keep action buttons as wide as their labels. Stack the row only when they do not fit."""
        tabs = self.query("#main-tabs")
        if not tabs:
            return
        width = tabs.first().size.width
        if width <= 0:
            return
        self._fit_chrome(width)
        pane = max(width - 2, 1)
        for row in self.query(".buttons"):
            if row.screen is not self.screen:
                continue
            needed = 0
            buttons = [child for child in row.children if isinstance(child, Button)]
            for button in buttons:
                button.styles.width = "auto"
                button.styles.max_width = "100%"
                needed += button_width(str(button.label))
            stack = needed > pane and len(buttons) > 1
            row.styles.layout = "vertical" if stack else "horizontal"
            row.styles.height = "auto"

    _TAB_LABELS = {
        "tab-inventory": ("Inventory", "Inventory", "Inv"),
        "tab-topology": ("Topology", "Topology", "Topo"),
        "tab-enroll": ("Enrollment", "Enroll", "Enroll"),
        "tab-keys": ("Keys", "Keys", "Keys"),
        "tab-jobs": ("Jobs", "Jobs", "Jobs"),
        "tab-settings": ("Settings", "Settings", "Prefs"),
    }

    def _fit_chrome(self, strip: int) -> None:
        """Narrow tab strip and menu bar: shorter labels, never clipped ones."""
        for level in range(3):
            needed = sum(len(labels[level]) + 2 for labels in self._TAB_LABELS.values())
            if needed <= strip or level == 2:
                break
        tabs = self.query_one("#main-tabs", TabbedContent)
        for tab_id, labels in self._TAB_LABELS.items():
            tab = tabs.get_tab(tab_id)
            if str(tab.label) != labels[level]:
                tab.label = labels[level]
        bar = self.query_one(MenuBar)
        brand = f"SSHush {__version__}"  # 1.1.4 (V3): MenuBar drops the version only if the titles would not fit
        if bar.brand != brand:
            bar.brand = brand
            bar.refresh()
        select = self.query_one("#theme-select", Select)
        select.styles.width = 22 if self.size.width >= 80 else 20

    def _apply_sidebar(self, width: int) -> None:
        sidebar = self.query_one("#sidebar")
        choice = self._sidebar_choice
        if choice is True:
            sidebar.display = False
        elif choice is False:
            sidebar.display = True
        else:
            # 1.1.4 (V3): a narrow screen stacks the Hosts pane above the details instead of hiding it. On a narrow AND
            # short screen (80x24) the stacked pane is shown with the Inventory tab and folds away on the other tabs, so
            # their content (the topology map, forms, tables) keeps its full height; b shows it anywhere.
            folded = width < 88 and self.size.height < SHORT_H and self._active_tab() != "tab-inventory"
            sidebar.display = not folded
        stacked = bool(sidebar.display) and width < 88
        for body in self.query("#body"):
            body.set_class(stacked, "stacked")
        if stacked:
            # border, label and 4 host rows on a short screen; 7 host rows when there is room
            sidebar.styles.height = 7 if self.size.height < SHORT_H else 10
        else:
            sidebar.styles.height = "1fr"
        # Dirlume: one free cell between the two panes; none when the main pane is alone or below.
        for tabs in self.query("#main-tabs"):
            tabs.styles.margin = (0, 0, 0, 1 if sidebar.display and not stacked else 0)
        found = self.query("#sidebar-note")
        if not found:
            return
        note = found.first()
        if not isinstance(note, Static):
            return
        note.display = False  # 1.1.4 (V3): the stacked pane needs no "narrow" note

    def _active_tab(self) -> str:
        found = self.query("#main-tabs")
        if not found:
            return "tab-inventory"
        return str(getattr(found.first(), "active", "") or "tab-inventory")

    def _sidebar_shown(self) -> bool:
        found = self.query("#sidebar")
        return bool(found and found.first().display)

    def _activity_shown(self) -> bool:
        found = self.query("#activity")
        return bool(found and not found.first().has_class("hidden"))

    def action_toggle_activity(self) -> None:
        """View > Activity panel (A): show or hide the activity lines above the status bar (this session)."""
        self._activity_hidden = self._activity_shown()
        self._apply_activity(self.size.height)

    def _apply_activity(self, height: int) -> None:
        """Shown by default; on a short screen (under 30 rows) hidden until A shows it, so the panes keep their room."""
        found = self.query("#activity")
        if found:
            choice = getattr(self, "_activity_hidden", None)
            found.first().set_class(choice if choice is not None else height < SHORT_H, "hidden")

    def action_set_theme(self, theme_id: str) -> None:
        """Themes menu: choose a theme (same as the Settings dropdown, t or T)."""
        if theme_id in NAMES or theme_id in OPT_IN_IDS:
            self._apply_theme(theme_id)

    # ---- 0.7.0 status pane (Dirlume activity panel + HUD) -------------------

    def notify(self, message: str, *args: Any, **kwargs: Any) -> None:
        super().notify(message, *args, **kwargs)
        self._log_activity(str(message), str(kwargs.get("severity", "information")))

    def _log_activity(self, text: str, severity: str = "information") -> None:
        level = {"information": "INFO", "warning": "WARN", "error": "ERROR"}.get(severity, "INFO")
        line = " ".join(str(text).split())
        if not line:
            return
        self._activity.append(f"{time.strftime('%H:%M:%S')} {level:<5} {line}")
        self._update_status()

    def _update_status(self) -> None:
        """Render the activity panel and the two-row status bar. Reads local state only (no network)."""
        try:
            activity = self.query_one("#activity", Static)
            hud = self.query_one("#hud", Static)
        except NoMatches:
            return
        try:
            devices = self.backend.inventory.list_devices()
            links = self.backend.inventory.list_links()
            keys = self.backend.inventory.list_user_keys()
        except Exception:  # noqa: BLE001 - the status bar never breaks the app
            devices, links, keys = [], [], []
        verified = sum(1 for link in links if link.get("status") == "verified")
        selected = next((d for d in devices if d.get("id") == self.selected_device_id), None)
        name = str(selected["display_name"]) if selected else "none"
        tabs = self.query("#main-tabs")
        tab = ""
        if tabs:
            active = str(tabs.first(TabbedContent).active or "")
            tab = self._TAB_LABELS.get(active, ("",))[0]
            tabs.first().border_title = f"Selected: {name}" if selected else "Selected"
            tabs.first().border_subtitle = tab.lower()
        side = self.query("#sidebar")
        if side:
            side.first().border_subtitle = f"{len(devices)} hosts"
        mode = "demo (no network changes)" if self.backend.demo else "live"
        state = "READY" if not self._svc_running else "SERVICE"
        lines = [
            f"{state:<9} {mode}  ·  {tab or '-'}  ·  host {name}",
            f"  log: {len(self._activity)} recent messages · nothing contacts the network until you approve it",
        ]
        lines += [f"  {item}" for item in self._activity]
        activity.update("\n".join(lines))
        # 1.1.4 (V3): both rows fit the width; STATE is cut at its head (a path), HELP is never dropped.
        width = hud.size.width or self.size.width or 120
        root = state_label(self.backend.paths.root, demo=bool(self.backend.demo))  # 1.1.5 (V3)
        self._size_host_list(len(devices))
        svc = "running" if self._svc_running else "not needed"
        row1 = hud_fit([
            HudPair("MODE", "demo" if self.backend.demo else "live"), HudPair("HOSTS", str(len(devices))),
            HudPair("KEYS", str(len(keys))), HudPair("LINKS", f"{verified}/{len(links)} verified", f"{verified}/{len(links)}"),
            HudPair("THEME", get(self.theme).name, cut="head"), HudPair("STATE", root, cut="tail"),
        ], width, [("short", "LINKS"), ("drop", "STATE"), ("drop", "KEYS"), ("drop", "LINKS")])
        row2 = hud_fit([
            HudPair("SELECTED", name, cut="head"), HudPair("TAB", tab or "-"),
            HudPair("NET", "no contact at startup", "no contact"),
            HudPair("SERVICE", svc, "on" if self._svc_running else "off"),
            HudPair("HELP", "? keys  F10 menu", "? F10"),
        ], width, [("short", "SERVICE"), ("short", "NET"), ("drop", "NET"), ("drop", "SERVICE"), ("drop", "TAB"),
                   ("short", "HELP")])
        hud.update(Text.assemble(*self._hud_pairs(row1), "\n", *self._hud_pairs(row2), no_wrap=True))

    def _size_host_list(self, count: int) -> None:
        """1.1.5 (V6): beside the details (not stacked), a list shorter than the pane is as tall as its hosts and is
        followed by a hint line ('6 hosts · press n to add'); a long list fills the pane and scrolls as before."""
        found = self.query("#hosts-foot")
        if not found:
            return
        foot = found.first(Static)
        listing = self.query_one("#device-list")
        side = self.query_one("#sidebar")
        stacked = any(body.has_class("stacked") for body in self.query("#body"))
        room = side.content_region.height - 3  # the hint row, the note row and the foot row
        fit = bool(side.display and not stacked and count < room)
        want = (fit, count if fit else -1)
        if getattr(self, "_host_fit", None) == want:
            return  # unchanged: no relayout on every status refresh
        self._host_fit = want
        if fit:
            listing.styles.height = max(count, 0)
            foot.update(f"{count} hosts · press n to add" if count else "No hosts yet · press n to add")
            foot.display = True
        else:
            listing.styles.height = "1fr"
            foot.display = False

    def _hud_pairs(self, pairs: list[tuple[str, str]]) -> list[Any]:
        theme = self.current_theme
        ink = (theme.variables or {}).get("hud-label") or theme.background or "#000000"  # 1.1.4 (V1): 4.5:1+
        label = f"bold {ink} on {theme.primary or '#7aa2f7'}"
        out: list[Any] = []
        for key, value in pairs:
            out += [(f" {key} ", label), f" {value} "]
        return out

    def action_toggle_sidebar(self) -> None:
        sidebar = self.query_one("#sidebar")
        hidden = bool(sidebar.display)
        self._sidebar_choice = hidden
        self._apply_sidebar(self.size.width)
        self.backend.settings.save({"sidebar_hidden": hidden})

    def on_tabbed_content_tab_activated(self, event: TabbedContent.TabActivated) -> None:
        if not self._tabs_ready or event.tabbed_content.id != "main-tabs":
            return
        tab_id = str(event.pane.id or "")
        if tab_id not in {
            "tab-inventory",
            "tab-topology",
            "tab-enroll",
            "tab-keys",
            "tab-jobs",
            "tab-settings",
        }:
            return
        if self.backend.settings.load()["active_tab"] != tab_id:
            self.backend.settings.save({"active_tab": tab_id})
        self._apply_sidebar(self.size.width)  # 1.1.4 (V3): the stacked Hosts pane folds away off Inventory at 80x24
        self.call_after_refresh(self._fit_rows)
        self._update_status()

    def action_show_tab(self, tab_id: str) -> None:
        # Drop focus from the old pane first. Otherwise TabbedContent sees a
        # focused descendant of the old pane and switches straight back.
        self.set_focus(None)
        self.query_one("#main-tabs", TabbedContent).active = tab_id
        self.call_after_refresh(self._focus_tab, tab_id)
        self.run_worker(self.refresh_all(), exclusive=True)

    def _focus_tab(self, tab_id: str) -> None:
        """Focus the tab strip, so arrows and number keys keep navigating.

        Tab moves into the pane. A text field is not focused automatically,
        so a following number key switches tabs instead of typing.
        """
        del tab_id
        strip = self.query("#main-tabs Tabs")
        if strip:
            strip.first().focus()

    def _on_theme_changed(self, _theme: Any) -> None:
        self._update_status()

    def _theme_is(self, theme_id: str) -> bool:
        return self.theme == theme_id

    def action_next_theme(self) -> None:
        current = self.theme if self.theme in NAMES else NAMES[0]
        nxt = NAMES[(NAMES.index(current) + 1) % len(NAMES)]
        self._apply_theme(nxt)

    def _enabled_opt_in(self) -> set[str]:
        """Opt-in themes (HUDdy Slate) that have been chosen at least once, plus the one in use."""
        return set(getattr(self, "_opted_in", set())) | ({self.theme} & set(OPT_IN_IDS))

    def action_theme_modal(self) -> None:
        self._overlay(ThemeModal(self._enabled_opt_in()), self._theme_chosen)

    def _theme_chosen(self, theme_id: str | None) -> None:
        if theme_id:
            self._apply_theme(theme_id)

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "check-dst":
            self._fill_endpoint_selects()
            return
        if event.select.id != "theme-select" or not isinstance(event.value, str):
            return
        if event.value != event.select.value:
            # 1.0.2: a stale change (the dropdown's first value, queued before the saved theme was applied at startup)
            # is ignored, so it never switches the theme back or overwrites the saved choice for a moment.
            return
        if event.value == self.backend.theme_id():
            self.theme = event.value
            return
        self.backend.set_theme(event.value)
        self.theme = event.value
        self._apply_appearance()

    def _ensure_theme_option(self, theme_id: str) -> None:
        """1.1.3: the Settings dropdown lists the 24 default themes only; an opt-in theme (HUDdy Slate) is added to it
        while that theme is the one in use, so the dropdown can show it. Default screens are unchanged."""
        if theme_id not in OPT_IN_IDS:
            return
        self._opted_in.add(theme_id)
        select = self.query_one("#theme-select", Select)
        options = [(palette.name, palette.id) for palette in PALETTES]
        options += [(palette.name, palette.id) for palette in OPT_IN if palette.id == theme_id]
        select.set_options(options)

    def _apply_theme(self, theme_id: str) -> None:
        self.backend.set_theme(theme_id)
        self._ensure_theme_option(theme_id)
        self.theme = theme_id
        self._apply_appearance()
        self._update_status()
        matches = self.query("#theme-select")
        if matches:
            widget = matches.first()
            if isinstance(widget, Select) and widget.value != theme_id:
                widget.value = theme_id
        self.set_focus(None)

    def action_help(self) -> None:
        self._overlay(HelpModal())

    def action_topo_help(self) -> None:
        self._overlay(TopologyHelp())

    def action_about(self) -> None:
        """Help > About: open Settings, where the About text lives."""
        self.action_show_tab("tab-settings")

    def action_directed_check(self) -> None:
        """Network > Directed check: open Topology with the check preview focused."""
        self.action_show_tab("tab-topology")
        if self.query("#check-preview"):
            self.call_after_refresh(self.query_one("#check-preview").focus)

    def action_discover_dialog(self) -> None:
        self._overlay(DiscoverDialog(self.backend))

    def action_topo_mode(self, mode: str) -> None:
        if mode not in {"2d", "text"}:
            return
        self.action_show_tab("tab-topology")
        self.query_one(MeshView).set_mode(mode)
        self.backend.settings.save({"topology_mode": mode})

    def _mesh_mode(self) -> str:
        if not self.query(MeshView):
            return "2d"
        return str(self.query_one(MeshView).mode)

    def _build_menus(self) -> list[Menu]:
        def file_items() -> list[Item]:
            return [
                Item("Refresh", "refresh", "r"),
                SEP,
                Item("Quit", "quit", "q"),
            ]

        def edit_items() -> list[Item]:
            return [
                Item("New device", "new_device", "n"),
                Item("Edit device", "edit_device", "e", enabled=lambda: bool(self.selected_device_id)),
                Item("Remove device", "remove_device", "x", enabled=lambda: bool(self.selected_device_id)),
            ]

        def view_items() -> list[Item]:
            return [
                Item("Inventory", "show_tab('tab-inventory')", "1"),
                Item("Topology", "show_tab('tab-topology')", "2"),
                Item("2D plan", "topo_mode('2d')", checked=lambda: self._mesh_mode() == "2d", radio=True),
                Item("Text list", "topo_mode('text')", checked=lambda: self._mesh_mode() == "text", radio=True),
                SEP,
                Item("Enrollment", "show_tab('tab-enroll')", "3"),
                Item("Keys", "show_tab('tab-keys')", "4"),
                Item("Jobs", "show_tab('tab-jobs')", "5"),
                Item("Settings", "show_tab('tab-settings')", "6"),
                SEP,
                Item("Hosts pane", "toggle_sidebar", "b", checked=lambda: self._sidebar_shown()),
                Item("Activity panel", "toggle_activity", "A", checked=lambda: self._activity_shown()),
                SEP,
                Item("Next theme", "next_theme", "t"),
                Item("Themes…", "theme_modal", "T"),
            ]

        def theme_items() -> list[Item]:
            # Dirlume's Themes menu: every theme as a radio item (same themes as the Settings dropdown).
            # 1.1.5 (D2): HUDdy first (the default), HUDdy Slate next once enabled, a divider, then the others.
            head, rest = picker_order(self._enabled_opt_in())

            def item(palette: Any) -> Item:
                label = f"{palette.name} (default)" if palette.id == DEFAULT else palette.name
                return Item(label, f"set_theme('{palette.id}')", checked=partial(self._theme_is, palette.id), radio=True)

            return [*(item(p) for p in head), SEP, *(item(p) for p in rest)]

        def network_items() -> list[Item]:
            return [
                Item("Discover interfaces", "discover_dialog"),
                Item("Discover and policy…", "policy_screen", "p"),
                Item("Directed check", "directed_check"),
            ]

        def mesh_items() -> list[Item]:
            return [
                Item("Mesh…", "mesh_screen", "m"),
                Item("Sync assignments…", "sync_screen", "s"),
                Item("Tasks (LaunchAgents)…", "tasks_screen", "l"),
                Item("App config…", "config_screen", "c"),
                Item("GitHub keys…", "github_screen", "g"),
                SEP,
                Item("Changes and undo…", "changes_screen", "u"),
            ]

        def help_items() -> list[Item]:
            return [
                Item("Help", "help", "?"),
                Item("Topology controls", "topo_help"),
                Item("About SSHush", "about"),
            ]

        return [
            Menu("File", file_items),
            Menu("Edit", edit_items),
            Menu("View", view_items),
            Menu("Network", network_items, "k"),
            Menu("Mesh", mesh_items, "m"),
            Menu("Themes", theme_items, "t"),
            Menu("Help", help_items),
        ]

    def action_open_menu(self, index: int = 0) -> None:
        if self._menu_open or len(self.screen_stack) > 1:
            return
        bar = self.query_one(MenuBar)
        self._menu_open = True

        def done(result: str | None) -> None:
            self._menu_open = False
            if result and result.startswith("__menu__"):
                self._handoff = True
                self.call_after_refresh(self.action_open_menu, int(result[8:]))
            elif result:
                self._handoff = True
                self.call_after_refresh(self._run_from_menu, result)

        self._overlay(MenuScreen(bar, index), done)

    def _run_from_menu(self, action: str) -> None:
        depth = len(self.screen_stack)
        self.run_menu_action(action)
        if len(self.screen_stack) == depth:
            # The item did not open a dialog: it changed tab or setting itself.
            self._handoff = False
            if not action.startswith(("show_tab(", "topo_mode(", "set_theme(")):
                self._restore_focus(getattr(self, "_return_focus", None))

    def open_menu(self, index: int) -> None:
        self.action_open_menu(index)

    def run_menu_action(self, action: str) -> None:
        if action.startswith("show_tab("):
            self.action_show_tab(action.split("'")[1])
            return
        if action.startswith("topo_mode("):
            self.action_topo_mode(action.split("'")[1])
            return
        if action.startswith("set_theme("):
            self.action_set_theme(action.split("'")[1])
            return
        method = getattr(self, f"action_{action}", None)
        if method is None:
            # No dead items: every menu entry must name a real action (tested).
            self._note(f"Menu action {action!r} is not available.")
            return
        result = method()
        if inspect.isawaitable(result):
            # Inherited and async actions (App.action_quit, action_refresh) return a
            # coroutine. Before 0.5.2 it was never awaited, so File > Quit did nothing.
            self.run_worker(result, exclusive=False)

    def on_key(self, event: Any) -> None:
        if len(self.screen_stack) > 1 or not str(event.key).startswith("alt+"):
            return
        letter = str(event.key)[-1]
        for index, menu in enumerate(self.menus):
            if menu.hotkey == letter:
                event.stop()
                self.action_open_menu(index)
                return

    def _tool(self, name: str) -> None:
        from sshush.ui import tools06

        screen = getattr(tools06, name)(self.backend)

        def closed(_result: Any) -> None:
            self.run_worker(self.refresh_all(), exclusive=False)

        self._overlay(screen, closed)

    def action_mesh_screen(self) -> None:
        self._tool("MeshScreen")

    def action_sync_screen(self) -> None:
        self._tool("SyncScreen")

    def action_tasks_screen(self) -> None:
        self._tool("TasksScreen")

    def action_config_screen(self) -> None:
        self._tool("ConfigScreen")

    def action_github_screen(self) -> None:
        self._tool("GitHubScreen")

    def action_changes_screen(self) -> None:
        self._tool("ChangesScreen")

    def action_policy_screen(self) -> None:
        self._tool("PolicyScreen")

    def action_new_device(self) -> None:
        self._overlay(DeviceForm(submit=self._save_device), self._device_form_done)

    def action_edit_device(self) -> None:
        device = self._selected()
        if device is None:
            self._note("No device selected. Pick one in the sidebar, or press n to add one.")
            return
        self._overlay(DeviceForm(device, submit=self._save_device), self._device_form_done)

    def _save_device(self, payload: dict[str, Any]) -> str:
        """Save from inside the form so a validation error keeps the typed data. Raises SSHushError."""
        if payload["existing_id"]:
            endpoints = []
            current = self.backend.inventory.get_device(payload["existing_id"])
            for index, item in enumerate(payload["endpoints"]):
                if index < len(current["endpoints"]):
                    item = {**item, "id": current["endpoints"][index]["id"]}
                endpoints.append(item)
            if payload["dry_run"]:
                return "Dry run: the form is valid; the device was not modified."
            self.backend.edit_device(
                payload["existing_id"],
                display=payload["display"],
                user=payload["user"],
                endpoints=endpoints,
                notes=payload["notes"],
            )
            return f"Saved {payload['display']}."
        record = self.backend.add_device(
            display=payload["display"],
            origin_value=payload["origin"],
            user=payload["user"],
            endpoints=payload["endpoints"],
            notes=payload["notes"],
            dry_run=payload["dry_run"],
        )
        if payload["dry_run"]:
            return "Dry run: the form is valid; the device was not saved."
        self.selected_device_id = record["id"]
        return f"Added {payload['display']}. Next: Enrollment (3) to pin its host key."

    def _device_form_done(self, payload: Any) -> None:
        if not payload:
            return
        if isinstance(payload, str):
            self._note(payload)
            self.run_worker(self.refresh_all(), exclusive=True)
            return
        try:
            if payload["existing_id"]:
                endpoints = []
                current = self.backend.inventory.get_device(payload["existing_id"])
                for index, item in enumerate(payload["endpoints"]):
                    if index < len(current["endpoints"]):
                        item = {**item, "id": current["endpoints"][index]["id"]}
                    endpoints.append(item)
                if payload["dry_run"]:
                    self._note("Dry run: device was not modified.")
                    return
                self.backend.edit_device(
                    payload["existing_id"],
                    display=payload["display"],
                    user=payload["user"],
                    endpoints=endpoints,
                    notes=payload["notes"],
                )
            else:
                record = self.backend.add_device(
                    display=payload["display"],
                    origin_value=payload["origin"],
                    user=payload["user"],
                    endpoints=payload["endpoints"],
                    notes=payload["notes"],
                    dry_run=payload["dry_run"],
                )
                if payload["dry_run"]:
                    self._note("Dry run: device was not saved.")
                    return
                self.selected_device_id = record["id"]
        except SSHushError as exc:
            self._note(f"{exc.code}: {exc.message}")
            return
        self.run_worker(self.refresh_all(), exclusive=True)

    def action_remove_device(self) -> None:
        device = self._selected()
        if device is None:
            self._note("No device selected. Pick one in the sidebar first.")
            return
        self._overlay(RemoveDevice(device), self._removed)

    def _removed(self, typed: str | None) -> None:
        device = self._selected()
        if not typed or device is None:
            return
        try:
            self.backend.remove_device(device["id"], typed)
        except SSHushError as exc:
            self._note(f"{exc.code}: {exc.message}")
            return
        self.selected_device_id = ""
        self.run_worker(self.refresh_all(), exclusive=True)

    async def action_refresh(self) -> None:
        await self._poll_service()
        await self.refresh_all()

    async def _poll_service(self) -> None:
        import asyncio

        status = await asyncio.to_thread(self.backend.service_status)
        self._svc_running = bool(status.get("running"))
        label = (
            "Background service: running (started outside this app)."
            if self._svc_running
            else "Checks and pins run in this app after approval. No background service is needed."
        )
        try:
            self.query_one("#service-status", Static).update(label)
        except NoMatches:
            return  # the app is closing (or a refresh finished after the main screen went away)
        self._banner()

    def _banner(self) -> None:
        """There is no banner row in 0.5.2."""
        self.sub_title = __version__

    def _note(self, text: str) -> None:
        if self.query("#inventory-detail"):
            self.query_one("#inventory-detail", Static).update(text)
        self._log_activity(text)

    def _selected(self) -> dict[str, Any] | None:
        if not self.selected_device_id:
            devices = self.backend.inventory.list_devices()
            if not devices:
                return None
            self.selected_device_id = devices[0]["id"]
        try:
            return self.backend.inventory.get_device(self.selected_device_id)
        except SSHushError:
            return None

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        item = event.item
        device_id = getattr(item, "device_id", "")
        if device_id:
            self.selected_device_id = device_id
            self._fill_inventory()
            # Enrollment endpoints belong to the selected device.
            self._fill_endpoint_selects()
            self._update_status()

    async def refresh_all(self) -> None:
        self._banner()
        await self._fill_devices()
        self._fill_inventory()
        self._fill_topology()
        self._fill_keys()
        self._fill_jobs()
        self._fill_policy()
        self._fill_selectors()
        self._update_status()

    async def _fill_devices(self) -> None:
        listing = self.query_one("#device-list", ListView)
        await listing.clear()
        for device in self.backend.inventory.list_devices():
            link_status = "untested"
            for link in self.backend.inventory.list_links():
                if link["dst_device_id"] == device["id"] and link["status"] == "verified":
                    link_status = "verified"
                elif link["dst_device_id"] == device["id"] and link_status != "verified":
                    link_status = link["status"]
            label, _kind = presentation(link_status)
            item = ListItem(Label(f"{device['display_name']}  {label}"))
            item.device_id = device["id"]  # type: ignore[attr-defined]
            await listing.append(item)

    def _fill_inventory(self) -> None:
        device = self._selected()
        detail = self.query_one("#inventory-detail", Static)
        if device is None:
            detail.update("No devices yet. Press n to add one. Nothing is trusted or connected.")
            return
        lines = [
            f"{device['display_name']}",
            f"id {device['id']}",
            f"origin {device['origin']}",
            f"user {device['ssh_username']}",
            f"notes {device['notes'] or '-'}",
            "Endpoints",
        ]
        for endpoint in device["endpoints"]:
            lines.append(
                f"  {endpoint['host']}:{endpoint['port']} address={endpoint['address_status']} hostkey={endpoint['hostkey_status']} pin={endpoint['pinned_address'] or '-'}"
            )
        if device.get("identity"):
            lines.append(f"Pinned host key {device['identity']['fingerprint']}")
            lines.append("The pin is not a connectivity result.")
        else:
            lines.append("Host key: UNTRUSTED. Next: Enrollment (3) previews and pins it.")
        detail.update("\n".join(lines))

    def _fill_topology(self) -> None:
        view = self.query_one(MeshView)
        view.set_mesh(
            self.backend.mesh(),
            ascii_mode="ascii-mode" in self.classes,
            theme_id=str(self.theme or DEFAULT),
        )
        self.query_one("#topology-view", Static).update(self.backend.topology())

    def _fill_keys(self) -> None:
        table = self.query_one("#key-table", DataTable)
        table.clear()
        for key in self.backend.inventory.list_user_keys():
            table.add_row(key["purpose"], key["fingerprint"], "yes" if key["has_passphrase"] else "no")

    def _fill_jobs(self) -> None:
        table = self.query_one("#job-table", DataTable)
        table.clear()
        # Only retained operations are shown. Rows left by deferred features
        # stay in the database untouched but are not offered here.
        # Mesh jobs run in the foreground; a queued one is a leftover from a deferred
        # feature and stays hidden (and is never executed).
        jobs = [job for job in self.backend.jobs.list_jobs() if job["action"] in RETAINED_ACTIONS
                or (job["action"] in MESH_ACTIONS and job["status"] != "queued")]
        if not jobs:
            self.query_one("#job-detail", Static).update(
                "No jobs recorded. A directed check or pin records one here. Nothing starts by itself."
            )
        for job in jobs:
            label, kind = presentation(job["status"])
            table.add_row(job["id"][:12], job["action"], label, job["error_code"] or "", key=job["id"])
            del kind
        if jobs:
            last = jobs[-1]
            label, _kind = presentation(last["status"])
            self.query_one("#job-detail", Static).update(
                f"Latest {last['id']} {last['action']} {label}. {self.backend.summary()}"
            )

    def _fill_policy(self) -> None:
        return

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button = event.button.id
        if button == "fp-commit":
            self._committed_fingerprint = self.query_one("#fp-input", Input).value.strip()
            self.query_one("#preview-body", Static).update(
                "Fingerprint committed in this view. It was not copied from a scan. Nothing is trusted yet."
            )
        elif button == "enroll-preview":
            self._enroll_preview()
        elif button == "approve-enroll":
            self._approve_pending()
        elif button == "key-generate":
            self._generate_key(unprotected=False)
        elif button == "key-generate-open":
            self._generate_key(unprotected=True)
        elif button == "local-key-preview":
            self._local_key_preview()
        elif button == "job-refresh" or button == "topo-refresh":
            self.run_worker(self.action_refresh(), exclusive=True)
        elif button == "job-cancel":
            self._cancel_selected_job()
        elif button == "theme-open":
            self.action_theme_modal()
        elif button == "save-appearance":
            self._save_appearance()
        elif button == "check-preview":
            self._check_preview()
        elif button == "check-run":
            self._check_run()
        elif button == "check-cancel":
            if self._check_cancel is not None:
                self._check_cancel.set()
                self.query_one("#check-status", Static).update("Cancellation requested.")

    def _enroll_preview(self) -> None:
        device = self._selected()
        if device is None or not device["endpoints"]:
            self.query_one("#preview-body", Static).update("Select a device with an endpoint first.")
            return
        fingerprint = self._committed_fingerprint or self.query_one("#fp-input", Input).value.strip()
        pasted = self.query_one("#paste-key", TextArea).text.strip()
        endpoint_id = self.query_one("#enroll-endpoint", Select).value
        if endpoint_id is Select.NULL or not isinstance(endpoint_id, str):
            self.query_one("#preview-body", Static).update("Select an endpoint. The first endpoint is not assumed.")
            return
        try:
            preview = self.backend.preview_enroll(device["id"], endpoint_id, fingerprint, pasted)
        except SSHushError as exc:
            self.pending_preview = None
            self.query_one("#approve-enroll", Button).disabled = True
            self.query_one("#preview-body", Static).update(f"{exc.code}: {exc.message}\nNothing was trusted.")
            return
        self.pending_preview = preview
        self.query_one("#preview-body", Static).update(preview.text)
        self.query_one("#approve-enroll", Button).disabled = not preview.executable

    def _approve_pending(self) -> None:
        preview = self.pending_preview
        if preview is None or not preview.executable:
            self.query_one("#preview-body", Static).update("There is no executable preview to approve.")
            return
        typed = self.query_one("#approve-confirm", Input).value.strip()
        self.query_one("#approve-enroll", Button).disabled = True
        self.query_one("#preview-body", Static).update(preview.text + "\nApplying.")
        self.run_worker(self._finish_pending(preview, typed), exclusive=True)

    async def _finish_pending(self, preview: Preview, typed: str) -> None:
        import asyncio

        try:
            job = await asyncio.to_thread(self.backend.run_approved, preview, typed)
        except SSHushError as exc:
            self.query_one("#approve-enroll", Button).disabled = not preview.executable
            hint = (
                f"\nType exactly into the approve field: {preview.confirmation}"
                if exc.code == "approval" or "confirmation" in exc.message
                else ""
            )
            self.query_one("#preview-body", Static).update(
                f"{preview.text}\n{exc.code}: {exc.message}. Nothing was trusted.{hint}"
            )
            return
        self.pending_preview = None
        label, _kind = presentation(job["status"])
        detail = f" {job.get('error_code')}: {job.get('error_message')}" if job.get("error_code") else ""
        self.query_one("#approve-confirm", Input).value = ""
        self.query_one("#preview-body", Static).update(
            preview.text + f"\nJob {job['id']} is {label}.{detail} A pin is not a verified connection."
        )
        await self.refresh_all()

    def _generate_key(self, *, unprotected: bool) -> None:
        purpose = self.query_one("#key-purpose", Input).value.strip()
        comment = self.query_one("#key-comment", Input).value.strip()
        first = self.query_one("#key-pass", Input).value
        second = self.query_one("#key-pass-again", Input).value
        try:
            if unprotected:
                record = self.backend.generate_key(purpose, comment, passphrase=None, confirm_empty=True)
            elif not first or not second:
                raise SSHushError("validation", "a protected key needs the passphrase in both fields")
            elif first != second:
                raise SSHushError("validation", "passphrases do not match")
            else:
                record = self.backend.generate_key(purpose, comment, passphrase=first, confirm_empty=False)
        except SSHushError as exc:
            self.query_one("#key-error", Static).update(f"{exc.code}: {exc.message}")
        else:
            self.query_one("#key-error", Static).update(self._key_summary(record))
        finally:
            self.query_one("#key-pass", Input).value = ""
            self.query_one("#key-pass-again", Input).value = ""
            first = ""
            second = ""
        self.run_worker(self.refresh_all(), exclusive=True)

    @staticmethod
    def _key_summary(record: dict[str, Any]) -> str:
        """Where the key is and its permissions. Never the key or passphrase."""
        import os
        import stat

        path = str(record["private_path"])
        try:
            mode = oct(stat.S_IMODE(os.lstat(path).st_mode))[2:].zfill(4)
        except OSError:
            mode = "unreadable"
        kind = "protected" if record.get("has_passphrase") else "no passphrase"
        return (
            f"Generated {kind} key {record['fingerprint']}\n"
            f"Private key {path} (mode {mode}); public key {path}.pub. ~/.ssh was not touched."
        )

    def _local_key_preview(self) -> None:
        device = self._selected()
        keys = self.backend.inventory.list_user_keys()
        if device is None or not keys:
            self.query_one("#key-error", Static).update("Select a device and generate a key first.")
            return
        try:
            preview = self.backend.preview_local_authorized_key(device["id"], keys[-1]["id"])
        except SSHushError as exc:
            self.query_one("#key-error", Static).update(f"{exc.code}: {exc.message}")
            return
        self.pending_preview = preview if preview.executable else None
        self.query_one("#key-error", Static).update(
            preview.text
            + "\nThis button only previews. Approve from Enrollment or the API with the exact confirmation. Nothing was written."
        )

    def _cancel_selected_job(self) -> None:
        if not self.selected_job_id:
            self.query_one("#job-detail", Static).update(
                "Select a job row first. The newest job is not cancelled automatically."
            )
            return
        try:
            self.backend.cancel(self.selected_job_id)
        except SSHushError as exc:
            self.query_one("#job-detail", Static).update(f"{exc.code}: {exc.message}")
        self._fill_jobs()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id == "job-table":
            self.selected_job_id = str(event.row_key.value)

    def _keep_options(self, selector: str, options: list[tuple[str, str]]) -> None:
        """Replace Select options and keep the current choice while it is still offered."""
        select = self.query_one(selector, Select)
        current = select.value
        select.set_options(options)
        if isinstance(current, str) and any(value == current for _label, value in options):
            with select.prevent(Select.Changed):
                select.value = current

    def _fill_selectors(self) -> None:
        devices = self.backend.inventory.list_devices()
        local = [item for item in devices if item["origin"] == "local"]
        self._keep_options("#check-src", 
            [(f"{item['display_name']} (this machine)", item["id"]) for item in local]
        )
        self._keep_options("#check-dst", [(item["display_name"], item["id"]) for item in devices])
        keys = self.backend.inventory.list_user_keys()
        self._keep_options("#check-key", 
            [(f"{item['purpose']} {item['fingerprint'][:20]}", item["id"]) for item in keys]
        )
        self._fill_endpoint_selects()

    def _fill_endpoint_selects(self) -> None:
        dst = self.query_one("#check-dst", Select).value
        options: list[tuple[str, str]] = []
        enroll_options: list[tuple[str, str]] = []
        selected = self._selected()
        if selected is not None:
            enroll_options = [
                (f"{item['host']}:{item['port']} {item['hostkey_status']}", item["id"]) for item in selected["endpoints"]
            ]
        if isinstance(dst, str):
            try:
                device = self.backend.inventory.get_device(dst)
            except SSHushError:
                device = None
            if device is not None:
                options = [(f"{item['host']}:{item['port']}", item["id"]) for item in device["endpoints"]]
        self._keep_options("#check-endpoint", options)
        self._keep_options("#enroll-endpoint", enroll_options)

    def _check_preview(self) -> None:
        src = self.query_one("#check-src", Select).value
        dst = self.query_one("#check-dst", Select).value
        endpoint = self.query_one("#check-endpoint", Select).value
        key = self.query_one("#check-key", Select).value
        if any(value is Select.NULL or not isinstance(value, str) for value in (src, dst, endpoint, key)):
            self.pending_check = None
            self.query_one("#check-run", Button).disabled = True
            self.query_one("#check-preview-body", Static).update(
                "Select a source, destination, endpoint, and purpose key. Nothing was run."
            )
            return
        try:
            preview = self.backend.preview_connect(str(src), str(dst), str(endpoint), str(key))
        except SSHushError as exc:
            self.pending_check = None
            self.query_one("#check-run", Button).disabled = True
            self.query_one("#check-preview-body", Static).update(f"{exc.code}: {exc.message}\nNothing was run.")
            return
        self.pending_check = preview
        self.query_one("#check-preview-body", Static).update(preview.text)
        self.query_one("#check-run", Button).disabled = not preview.executable

    def _check_run(self) -> None:
        preview = self.pending_check
        if preview is None or not preview.executable:
            self.query_one("#check-status", Static).update("There is no executable preview. Nothing was run.")
            return
        typed = self.query_one("#check-confirm", Input).value.strip()
        passphrase = self.query_one("#check-pass", Input).value
        self.query_one("#check-pass", Input).value = ""
        self._check_cancel = threading.Event()
        self.query_one("#check-run", Button).disabled = True
        self.query_one("#check-status", Static).update("Running directed check. Cancel check stops it.")
        self.run_worker(self._finish_check(preview, typed, passphrase or None), exclusive=True)

    async def _finish_check(self, preview: Preview, typed: str, passphrase: str | None) -> None:
        import asyncio

        try:
            job = await asyncio.to_thread(
                self.backend.run_directed_check, preview, typed, passphrase, self._check_cancel
            )
        except SSHushError as exc:
            hint = (
                f" Type exactly into the confirm field: {preview.confirmation}"
                if exc.code == "approval" or "confirmation" in exc.message
                else ""
            )
            self.query_one("#check-status", Static).update(f"{exc.code}: {exc.message}. Nothing was run.{hint}")
            self.query_one("#check-run", Button).disabled = not preview.executable
            return
        finally:
            self._check_cancel = None
        self.query_one("#check-run", Button).disabled = not preview.executable
        label, _kind = presentation(job["status"])
        reasons = []
        for check in preview.payload.get("checks", []):
            for link in self.backend.inventory.list_links():
                if link["src_device_id"] == check["src_device_id"] and link["dst_device_id"] == check["dst_device_id"]:
                    reasons.append(f"{link['status']}: {link['detail']}")
        why = "; ".join(reasons) or str(job.get("error_message") or "")
        self.query_one("#check-status", Static).update(f"Job {job['id']}: {label}. {why}")
        await self.refresh_all()

    def _save_appearance(self) -> None:
        try:
            mode = color_mode(self.query_one("#color-mode", Input).value.strip())
        except SSHushError as exc:
            self.query_one("#theme-name", Static).update(exc.message)
            return
        self.backend.set_ascii(self.query_one("#ascii-toggle", Checkbox).value)
        self.backend.set_color_mode(mode)
        self._apply_appearance()
        self._banner()



def run_tui(state_dir: Path | None, *, demo: bool) -> None:
    from sshush.remote import force_truecolor

    # 1.0.1: before the App and its console exist, so ssh sessions from Ghostty/Kitty/iTerm/WezTerm get 24-bit colour.
    force_truecolor()
    SSHushApp(state_dir, demo=demo).run()
