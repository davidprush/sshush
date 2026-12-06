"""Modal dialogs using the Dirlume layout.

The shell matches Dirlume's tui.py dialog rules: a centered panel, thick
rounded primary border (0.7.0), surface background, accent title, muted hint, grouped fields,
a bordered preview, and a button row. The safe action is primary. A
destructive action is error. Cancel is last and is not the primary button.
Escape cancels. q is not bound, so it is typed into a field.

Copyright for the menu and dialog pattern: (c) 2026 Dirlume contributors, MIT.
"""

from __future__ import annotations

import threading
from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.css.query import NoMatches
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Label, OptionList, Select, Static, TextArea
from textual.widgets.option_list import Option

from sshush import __version__
from sshush.errors import SSHushError
from sshush.present import presentation
from sshush.themes import DEFAULT, OPT_IN_IDS, picker_order
from sshush.ui.dlayout import HudCheckbox, style_buttons

DIALOG_CSS = """
SSHushModal { align: center middle; background: $background !important; }  /* 1.1.6: fully opaque; beats ModalScreen 60% */
.dialog { width: 96; max-width: 94%; height: auto; max-height: 88%; padding: 0 1;
          border: round $primary; background: $surface; opacity: 1; }
.dialog.tall { height: auto; max-height: 88%; }
#theme-dialog { height: 88%; }
#theme-options { height: 1fr; }
#theme-options { height: auto; max-height: 16; border: none; padding: 0; }
.dialog VerticalScroll { height: auto; max-height: 14; }
#discover-index { width: 8; }
#discover-pick { width: 1fr; }
#discover-required, #discover-status { width: 100%; height: auto; }
.labelled .field-label { width: 14; color: $label-accent; text-style: bold; }
#discover-dialog { height: 88%; max-height: 88%; }
#discover-dialog > VerticalScroll#discover-scroll { height: 1fr; max-height: 100%; min-height: 3; }
HelpModal .dialog { max-width: 96%; }  /* 1.1.7: one more column at 80x24 so the body can keep a 1-cell right gutter */
HelpModal #help-body { padding-right: 1; }  /* 1.1.7: 1-cell gutter; long Help lines do not touch the scrollbar */
.dlg-title { text-style: bold; color: $label-accent; height: 1; padding: 0; }
.hint { color: $text-muted; height: auto; width: 100%; padding: 0; }
.row { height: auto; width: 100%; }
.row > * { width: 1fr; height: 1; min-width: 0; max-width: 100%; margin: 0; }
.row > Button { height: 3; }
.buttons { height: auto; width: 100%; padding: 0; }
.buttons Button { width: auto; max-width: 100%; margin: 0 1 0 0; min-width: 0; }
#preview-box { height: 4; min-height: 3; border: round $panel; padding: 0 1; }
#dev-endpoints { height: 4; }
#sync-preview, #brew-preview, #host-preview, #metrics-preview { height: 3; }
"""


class SSHushModal(ModalScreen[Any]):
    # 1.1.6: override Textual ModalScreen DEFAULT_CSS (background: $background 60%), which otherwise wins.
    DEFAULT_CSS = """
    SSHushModal {
        background: $background;
    }
    """
    BINDINGS = [Binding("escape", "cancel", "Cancel", show=False)]
    # 1.0.1: set when the dialog is dismissed or unmounted. A worker thread that finishes later then leaves the UI
    # alone instead of querying nodes that are gone (the 1.0.0 ``NoMatches("#sync-preview")`` race).
    _dialog_gone = False

    def on_mount(self) -> None:
        # 0.7.0: Dirlume 1.7.2 compact rounded buttons with role colours.
        style_buttons(self)

    def dismiss(self, result: Any = None) -> Any:
        self._dialog_gone = True
        return super().dismiss(result)

    def on_unmount(self) -> None:
        self._dialog_gone = True
        self.workers.cancel_node(self)

    def _alive(self) -> bool:
        return not self._dialog_gone and self.is_mounted

    def _ui(self, callback: Any, *args: Any) -> None:
        """From a worker thread: run ``callback(*args)`` on the UI thread, only while this dialog is still open."""
        if not self._alive():
            return
        try:
            self.app.call_from_thread(self._guarded, callback, *args)
        except RuntimeError:  # the app is already shutting down
            return

    def _guarded(self, callback: Any, *args: Any) -> None:
        if not self._alive():
            return
        try:
            callback(*args)
        except NoMatches:  # dismissed between the check and the query: nothing left to update
            return

    def _set(self, selector: str, text: str) -> None:
        self.query_one(selector, Static).update(text)

    def action_cancel(self) -> None:
        cancel = getattr(self, "_cancel", None)
        if cancel is not None:
            cancel.set()
        self.dismiss(None)


def parse_endpoint_lines(text: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) != 4:
            raise SSHushError(
                "validation",
                f"endpoint line {line!r} needs 4 parts: host port family interface, "
                "for example 192.0.2.20 22 ipv4 - (use - for any interface)",
            )
        host, port_text, family, iface = parts
        try:
            port_number = int(port_text)
        except ValueError as exc:
            raise SSHushError("validation", f"port must be a number, not {port_text!r}") from exc
        rows.append(
            {
                "host": host,
                "port": port_number,
                "family_preference": family,
                "interface_preference": "" if iface == "-" else iface,
            }
        )
    if not rows:
        raise SSHushError("validation", "add at least one endpoint line")
    return rows


def endpoint_lines(device: dict[str, Any]) -> str:
    lines = []
    for endpoint in device["endpoints"]:
        iface = endpoint["interface_preference"] or "-"
        lines.append(f"{endpoint['host']} {endpoint['port']} {endpoint['family_preference']} {iface}")
    return "\n".join(lines)


class DeviceForm(SSHushModal):
    """Add or edit a device. With ``submit``, save errors stay in the form (typed data kept)."""

    def __init__(self, existing: dict[str, Any] | None = None, submit: Any = None) -> None:
        super().__init__()
        self.existing = existing
        self._submit = submit

    def compose(self) -> ComposeResult:
        title = "Edit device" if self.existing else "Add device"
        origin = self.existing["origin"] if self.existing else "remote"
        with Vertical(classes="dialog tall"):
            yield Label(title, classes="dlg-title", id="dev-title")
            with Horizontal(classes="row"):
                yield Input(
                    value=self.existing["display_name"] if self.existing else "",
                    placeholder="Display name",
                    id="dev-name",
                )
                yield Input(
                    value=self.existing["ssh_username"] if self.existing else "",
                    placeholder="SSH username",
                    id="dev-user",
                )
            origin_input = Input(value=origin, placeholder="Origin: local or remote", id="dev-origin")
            if self.existing:
                origin_input.disabled = True
            with Horizontal(classes="row"):
                yield origin_input
                yield Input(
                    value=self.existing["notes"] if self.existing else "",
                    placeholder="Notes",
                    id="dev-notes",
                )
            yield Label("Endpoints, one per line: host port family interface (e.g. 192.0.2.20 22 ipv4 -)", classes="hint")
            area = TextArea(id="dev-endpoints")
            area.text = endpoint_lines(self.existing) if self.existing else ""
            yield area
            yield HudCheckbox("Dry run (do not save)", id="dev-dry")
            yield Static("", id="dev-error", classes="hint")
            with Horizontal(classes="buttons"):
                yield Button("Save", id="dev-save", variant="primary")
                yield Button("Cancel", id="dev-cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "dev-cancel":
            self.dismiss(None)
            return
        try:
            payload = {
                "display": self.query_one("#dev-name", Input).value,
                "user": self.query_one("#dev-user", Input).value,
                "origin": self.query_one("#dev-origin", Input).value.strip(),
                "endpoints": parse_endpoint_lines(self.query_one("#dev-endpoints", TextArea).text),
                "notes": self.query_one("#dev-notes", Input).value,
                "dry_run": self.query_one("#dev-dry", Checkbox).value,
                "existing_id": self.existing["id"] if self.existing else "",
            }
        except (SSHushError, ValueError) as exc:
            message = f"{exc.code}: {exc.message}" if isinstance(exc, SSHushError) else str(exc)
            self.query_one("#dev-error", Static).update(f"Not saved. {message}. Fix it and press Save, or Cancel.")
            return
        if self._submit is not None:
            try:
                result = self._submit(payload)
            except SSHushError as exc:
                self.query_one("#dev-error", Static).update(
                    f"Not saved. {exc.code}: {exc.message}. Fix it and press Save, or Cancel."
                )
                return
            if payload["dry_run"]:
                self.query_one("#dev-error", Static).update(
                    f"{result} Untick Dry run and press Save to keep it, or Cancel."
                )
                return
            self.dismiss(result)
            return
        self.dismiss(payload)


class RemoveDevice(SSHushModal):
    def __init__(self, device: dict[str, Any]) -> None:
        super().__init__()
        self.device = device

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label(f"Remove {self.device['display_name']}?", id="remove-title", classes="dlg-title")
            yield Label("Type the display name. This deletes the inventory record.", classes="hint")
            yield Input(placeholder=self.device["display_name"], id="remove-confirm")
            yield Static("", id="remove-error", classes="hint")
            with Horizontal(classes="buttons"):
                yield Button("Remove", id="remove-do", variant="error")
                yield Button("Cancel", id="remove-cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "remove-cancel":
            self.dismiss(None)
            return
        typed = self.query_one("#remove-confirm", Input).value
        if typed != self.device["display_name"]:
            self.query_one("#remove-error", Static).update(
                f"Not removed. Type the display name exactly: {self.device['display_name']}  (or Cancel)"
            )
            return
        self.dismiss(typed)


class ThemeModal(SSHushModal):
    """1.1.5 (D1, D2): opens on the theme in use (highlighted and marked '✓ … (current)'), so Enter at once keeps it.
    HUDdy is first (the default), HUDdy Slate next once enabled, a divider, then the others; the list scrolls inside
    the dialog and a Close button stays in view."""

    def __init__(self, enabled_opt_in: set[str] | None = None) -> None:
        super().__init__()
        self._enabled = set(enabled_opt_in or ())

    def compose(self) -> ComposeResult:
        current = str(getattr(self.app, "theme", "") or "")
        head, rest = picker_order(self._enabled | ({current} & set(OPT_IN_IDS)))
        ascii_mode = bool(getattr(self.app, "has_class", lambda _c: False)("ascii-mode"))
        tick = "*" if ascii_mode else "\u2713"

        def option(palette: Any) -> Option:
            on = palette.id == current
            label = f"{tick if on else ' '} {palette.name}"
            if palette.id == DEFAULT:
                label += " (default)"
            if on:
                label += " (current)"
            return Option(label, id=palette.id)

        with Vertical(classes="dialog tall", id="theme-dialog"):
            yield Label("Themes", classes="dlg-title")
            yield Label("Enter saves the highlighted theme · Esc or Close keeps yours", classes="hint")
            yield OptionList(*(option(p) for p in head), None, *(option(p) for p in rest), id="theme-options")
            with Horizontal(classes="buttons"):
                yield Button("Close", id="theme-close")

    def on_mount(self) -> None:
        options = self.query_one("#theme-options", OptionList)
        current = str(getattr(self.app, "theme", "") or "")
        try:
            options.highlighted = options.get_option_index(current)
        except Exception:  # noqa: BLE001 - an unknown theme id: keep the first entry
            options.highlighted = 0
        options.focus()
        options.scroll_to_highlight()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        self.dismiss(event.option.id)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "theme-close":
            self.dismiss(None)


def _looks_like_address(text: str) -> bool:
    import ipaddress

    raw = text.strip().split("%", 1)[0]
    if not raw or " " in raw:
        return False
    try:
        ipaddress.ip_address(raw)
    except ValueError:
        return False
    return True


class DiscoverDialog(SSHushModal):
    """Local interface list, prefix approval, revoke, and an address check.

    Approval still needs the exact typed line ``APPROVE <iface> <cidr>``; nothing
    is pre-filled or approved automatically. Every outcome says what to do next,
    a repeated mistake gets more specific guidance, and Done/Esc always returns.
    """

    def __init__(self, backend: Any) -> None:
        super().__init__()
        self._backend = backend
        self._prefixes: list[dict[str, Any]] = []
        self._last_mismatch = ""

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tall", id="discover-dialog"):
            yield Label("Discover interfaces", classes="dlg-title")
            yield Label(
                "Pick a prefix, type its APPROVE line, press Approve selected. A pinned range: type "
                "APPROVE PINNED <iface> <cidr>. Done closes.", classes="hint"
            )
            # Only the list scrolls; the controls and the action row keep fixed rows.
            with VerticalScroll(id="discover-scroll"):
                yield Static("Running discovery.", id="discover-body")
            with Horizontal(classes="row"):
                yield Input(placeholder="No.", id="discover-index", classes="narrow")
                yield Select([], prompt="Pick a prefix", id="discover-pick", allow_blank=True)
            yield Static("No prefix selected.", id="discover-required")
            with Horizontal(classes="row labelled"):
                yield Label("Approval line", classes="field-label")
                yield Input(placeholder="APPROVE <iface> <cidr>", id="discover-confirm")
            yield Static("", id="discover-status")
            with Horizontal(classes="row labelled"):
                yield Label("Check address", classes="field-label")
                yield Input(placeholder="e.g. 1.1.1.1", id="discover-check-addr")
                yield Button("Check", id="discover-check")
            with Horizontal(classes="buttons"):
                yield Button("Approve selected", id="discover-enable", variant="warning")
                yield Button("Revoke selected", id="discover-revoke")
                yield Button("Done", id="discover-close")

    def on_mount(self) -> None:
        super().on_mount()
        self._refresh()
        self._sync_buttons()

    # ---- state -------------------------------------------------------
    def _approved(self) -> set[tuple[str, str]]:
        try:
            policy = self._backend.policy()
        except Exception:
            return set()
        return {(item.interface, item.cidr) for item in policy.enabled}

    def _is_approved(self, index: int) -> bool:
        prefix = self._prefixes[index]
        return (prefix["interface"], prefix["cidr"]) in self._approved()

    def _refresh(self) -> None:
        found = self._backend.discover()
        body = self.query_one("#discover-body", Static)
        if not found.get("ok"):
            self._prefixes = []
            body.update(f"Discovery failed closed. {found.get('error')}\nPress Done to return.")
            return
        self._prefixes = list(found["prefixes"])
        approved = self._approved()
        lines = [f"Source {found['source']}. Approved prefixes are marked APPROVED."]
        options: list[tuple[str, int]] = []
        for index, prefix in enumerate(self._prefixes):
            family = "IPv6" if ":" in prefix["cidr"] else "IPv4"
            extra = " link-local" if prefix["link_local"] else ""
            mark = "  APPROVED" if (prefix["interface"], prefix["cidr"]) in approved else ""
            text = f"[{index}] {prefix['interface']} {prefix['cidr']} {family}{extra}{mark}"
            lines.append(text)
            options.append((text, index))
        if not self._prefixes:
            lines.append("No interfaces were reported. Press Done to return.")
        lines.append("")
        lines.append(
            "Approved: " + (", ".join(f"{iface} {cidr}" for iface, cidr in sorted(approved)) or "none yet")
        )
        body.update("\n".join(lines))
        pick = self.query_one("#discover-pick", Select)
        current = pick.value
        pick.set_options(options)
        if isinstance(current, int) and 0 <= current < len(options):
            pick.value = current
        self._fit_list()

    def _selected_index(self) -> int | None:
        raw = self.query_one("#discover-index", Input).value.strip()
        if raw.isdigit() and int(raw) < len(self._prefixes):
            return int(raw)
        return None

    def _show_required(self) -> None:
        raw = self.query_one("#discover-index", Input).value.strip()
        line = self.query_one("#discover-required", Static)
        index = self._selected_index()
        if index is None:
            if raw:
                last = max(0, len(self._prefixes) - 1)
                line.update(f"No prefix number {raw!r}. Type a number from 0 to {last}, or use the dropdown.")
            else:
                line.update("No prefix selected.")
            self._sync_buttons()
            return
        prefix = self._prefixes[index]
        name = f"{prefix['interface']} {prefix['cidr']}"
        if self._is_approved(index):
            line.update(f"{name} is approved. Check an address below, Revoke selected, or Done.")
        else:
            line.update(f"Selected [{index}] {name}. To approve, type exactly: APPROVE {name}")
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        index = self._selected_index()
        approved = index is not None and self._is_approved(index)
        self.query_one("#discover-revoke", Button).display = approved
        self.query_one("#discover-enable", Button).display = not approved

    # ---- events ------------------------------------------------------
    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "discover-index":
            index = self._selected_index()
            pick = self.query_one("#discover-pick", Select)
            if index is not None and pick.value != index:
                pick.value = index
            self._last_mismatch = ""
            self._show_required()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "discover-index":
            self.query_one("#discover-confirm", Input).focus()
        elif event.input.id == "discover-confirm":
            self._approve()
        elif event.input.id == "discover-check-addr":
            self._check_address()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id != "discover-pick" or not isinstance(event.value, int):
            return
        box = self.query_one("#discover-index", Input)
        if box.value.strip() != str(event.value):
            box.value = str(event.value)
        self._show_required()

    def on_resize(self, event: Any) -> None:
        self._fit_list()

    def _fit_list(self) -> None:
        """The list takes the space left over (height 1fr); controls and buttons always fit."""
        return

    def _status(self, text: str) -> None:
        self.query_one("#discover-status", Static).update(text)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "discover-close":
            self.dismiss(None)
        elif event.button.id == "discover-check":
            self._check_address()
        elif event.button.id == "discover-enable":
            self._approve()
        elif event.button.id == "discover-revoke":
            self._revoke()

    # ---- actions -----------------------------------------------------
    def _approve(self) -> None:
        box = self.query_one("#discover-confirm", Input)
        typed = box.value.strip()
        if typed and _looks_like_address(typed):
            # An address in the approval field is a check, never an approval.
            box.value = ""
            self.query_one("#discover-check-addr", Input).value = typed
            verdict = self._evaluate(typed)
            self._status(
                f"Checked as an address: {verdict} To approve, type the APPROVE line instead."
            )
            self.query_one("#discover-check-addr", Input).focus()
            return
        if typed.startswith("APPROVE PINNED "):
            self._approve_pinned(box, typed)
            return
        index = self._selected_index()
        if index is None:
            self._status("Pick a prefix first: type its number in No. or use the dropdown.")
            self.query_one("#discover-index", Input).focus()
            return
        prefix = self._prefixes[index]
        name = f"{prefix['interface']} {prefix['cidr']}"
        if self._is_approved(index):
            box.value = ""
            self._status(f"{name} is already approved. Nothing to do. Check an address or press Done.")
            self.query_one("#discover-check-addr", Input).focus()
            return
        expected = f"APPROVE {name}"
        if not typed:
            self._status(f"Type the approval line into Approval line: {expected}")
            box.focus()
            return
        if typed != expected:
            if typed.upper() == expected.upper() or " ".join(typed.split()) == expected:
                hint = "Only spacing or capitals differ."
            else:
                hint = ""
            if typed == self._last_mismatch:
                hint = f"Same text as before. You typed {typed!r}; it must be exactly {expected!r}. {hint}"
            self._last_mismatch = typed
            self._status(f"Not approved: the line does not match. Type exactly: {expected}. {hint}".rstrip())
            box.focus()
            return
        try:
            self._backend.enable_discovered(index, typed)
        except SSHushError as exc:
            self._status(f"Not approved: {exc.message}. Press Done to return.")
            return
        box.value = ""
        self._last_mismatch = ""
        self._refresh()
        self._show_required()
        self._status(f"Approved {name}. Next: check an address below (1.1.1.1 should be DENIED), or Done.")
        self.query_one("#discover-check-addr", Input).focus()

    def _approve_pinned(self, box: Input, typed: str) -> None:
        """rc3 route-pinned range typed directly: APPROVE PINNED <iface> <cidr> (0.6.0rc5)."""
        parts = typed.split()
        if len(parts) != 4:
            self._status("A pinned approval is: APPROVE PINNED <interface> <cidr>, e.g. APPROVE PINNED bridge0 169.254.77.0/24")
            box.focus()
            return
        try:
            self._backend.enable_interface(parts[2], parts[3], typed)
        except SSHushError as exc:
            self._status(f"Not approved: {exc.message}. The line is kept; fix it, or press Done.")
            box.focus()
            return
        box.value = ""
        self._refresh()
        self._show_required()
        self._status(f"Approved route-pinned {parts[2]} {parts[3]}. Check a peer's Thunderbolt address below, or Done.")
        self.query_one("#discover-check-addr", Input).focus()

    def _revoke(self) -> None:
        index = self._selected_index()
        if index is None or not self._is_approved(index):
            self._status("Pick an approved prefix to revoke.")
            return
        prefix = self._prefixes[index]
        name = f"{prefix['interface']} {prefix['cidr']}"
        try:
            self._backend.disable(prefix["interface"], prefix["cidr"])
        except SSHushError as exc:
            self._status(f"Not revoked: {exc.message}")
            return
        self._refresh()
        self._show_required()
        self._status(f"Revoked {name}. Addresses in it are now denied. Approve it again any time.")

    def _evaluate(self, raw: str) -> str:
        from sshush.policy import evaluate_with_host

        try:
            decision = evaluate_with_host(raw, self._backend.policy())
        except SSHushError as exc:
            return f"{raw}: DENIED. {exc.message}."
        if decision.allowed:
            return f"{raw}: ALLOWED via {decision.interface} {decision.cidr}. No packets were sent."
        return f"{raw}: DENIED. {decision.reason}. No packets were sent."

    def _check_address(self) -> None:
        box = self.query_one("#discover-check-addr", Input)
        raw = box.value.strip()
        if not raw:
            self._status("Type an address into Check address, e.g. 1.1.1.1, then press Check.")
            box.focus()
            return
        if raw.upper().startswith("APPROVE "):
            box.value = ""
            self.query_one("#discover-confirm", Input).value = raw
            self._status("That is an approval line; it was moved to Approval line. Press Approve selected.")
            self.query_one("#discover-confirm", Input).focus()
            return
        self._status(self._evaluate(raw))


class HelpModal(SSHushModal):
    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tall"):
            yield Label("Help", classes="dlg-title")
            with VerticalScroll():
                yield Static(
                    "\n".join(
                        [
                            f"SSHush {__version__}. Esc or Close returns.",
                            "F10 or alt+letter opens the menu. Arrows move. Enter runs. Esc closes the menu.",
                            "n new device   e edit   x remove   t next theme   T theme list",
                            "1 inventory  2 topology  3 enrollment  4 keys  5 jobs  6 settings",
                            "r refresh   b sidebar   q quits the app",
                            "Inside a dialog, q is typed text. Esc or Close returns to the same tab.",
                            "Network, Discover interfaces lists this machine. It does not change the current tab.",
                            "Topology is a 2D plan or a text list. [ ] select. Arrows pan. The click target is the drawn label.",
                            "A protected key needs the same passphrase twice. Generate without a passphrase is a separate button.",
                            "m mesh   s sync   l tasks   c app config   g GitHub keys   u changes and undo",
                            "Mesh screens: pick an action, Preview, type the APPROVE line, Approve. Back or Esc returns.",
                            "The Herdr config path is unconfirmed.",
                            "3D, metrics and workflows are not in this release. Keychain is never used.",
                            "Ghostty and physical interfaces are not verified. NO_COLOR stays monochrome.",
                            "There is no local LLM or agent team.",
                            "Demo state never performs network or credential mutations.",
                            "Host keys are untrusted until you pin a fingerprint you already know.",
                            "Verified is used only after a directed SSH check returns the fixed marker.",
                        ]
                    ),
                    id="help-body",
                )
            with Horizontal(classes="buttons"):
                yield Button("Close", id="help-close")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(None)


class TopologyHelp(SSHushModal):
    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog"):
            yield Label("Topology controls", classes="dlg-title")
            yield Static(
                "\n".join(
                    [
                        "2D plan: arrows pan, + and - zoom, [ and ] select a node, 0 resets.",
                        "Text list: View, Text list. It names every node and measured link.",
                        "Click a node to select it. The detail pane is the text alternative.",
                        "A solid spoke is a measured VERIFIED link. Other results are dotted and named.",
                        "Demo spokes say ILLUSTRATIVE and are not connections.",
                    ]
                ),
                id="topo-help-body",
            )
            with Horizontal(classes="buttons"):
                yield Button("Close", id="topo-help-close")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.dismiss(None)


class _OpDialog(SSHushModal):
    def _pairs(self) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[tuple[str, str]]]:
        backend = self.app.backend  # type: ignore[attr-defined]
        devices = backend.inventory.list_devices()
        local = [(f"{item['display_name']} (this machine)", item["id"]) for item in devices if item["origin"] == "local"]
        remote = [(item["display_name"], item["id"]) for item in devices]
        keys = [(f"{item['purpose']} {item['fingerprint'][:16]}", item["id"]) for item in backend.inventory.list_user_keys()]
        return local, remote, keys


class SyncDialog(_OpDialog):
    def compose(self) -> ComposeResult:
        local, devices, keys = self._pairs()
        with Vertical(classes="dialog tall"):
            yield Label("File sync batch — dry run first", classes="dlg-title")
            yield Label(
                "Unsaved session. One local root, push only. Pull and remote-to-remote are not supported.",
                classes="hint",
            )
            with Horizontal(classes="row"):
                yield Select(local, prompt="This machine", id="sync-src", allow_blank=True)
                yield Select(devices, prompt="Remote device", id="sync-dst", allow_blank=True)
            with Horizontal(classes="row"):
                yield Select(keys, prompt="Purpose key", id="sync-key", allow_blank=True)
                yield Input(value="update", placeholder="conflict: update or skip", id="sync-conflict")
            with Horizontal(classes="row"):
                yield Input(placeholder="Local directory", id="sync-local")
                yield Input(placeholder="Remote directory", id="sync-remote")
            with Horizontal(classes="row"):
                yield Input(placeholder="Include filters, comma separated", id="sync-include")
                yield Input(placeholder="Extra excludes, comma separated", id="sync-exclude")
            yield HudCheckbox("Delete destination files that the source does not have", id="sync-delete")
            yield Static("No clients in this unsaved batch.", id="sync-clients")
            with VerticalScroll(id="preview-box"):
                yield Static("No dry run yet.", id="sync-preview")
            with Horizontal(classes="row"):
                yield Input(placeholder="Type the confirmation from the preview", id="sync-confirm")
                yield Input(placeholder="Passphrase if the key is encrypted", password=True, id="sync-pass")
            yield Static("", id="sync-error", classes="hint")
            with Horizontal(classes="buttons"):
                yield Button("Add client", id="sync-add")
                yield Button("Preview dry run", id="sync-preview-btn", variant="primary")
                yield Button("Apply", id="sync-apply", variant="warning", disabled=True)
                yield Button("Cancel", id="sync-cancel")

    def on_mount(self) -> None:
        super().on_mount()
        self._preview = None
        self._cancel = threading.Event()
        self._applying = False
        self._clients: list[dict[str, Any]] = []

    def on_unmount(self) -> None:
        # 1.0.1: a dry run still running when the dialog goes away is told to stop; its result is dropped.
        cancel = getattr(self, "_cancel", None)
        if cancel is not None:
            cancel.set()
        super().on_unmount()

    def on_input_changed(self, event: Input.Changed) -> None:
        # Confirmation and the passphrase do not change the plan. The passphrase is not stored on it.
        if event.input.id in {"sync-confirm", "sync-pass"}:
            return
        self._invalidate()

    def action_cancel(self) -> None:
        cancel = getattr(self, "_cancel", None)
        if cancel is not None:
            cancel.set()
        if getattr(self, "_applying", False):
            self.query_one("#sync-error", Static).update("Cancelling. Waiting for the worker to stop.")
            return
        self.dismiss(None)

    def on_select_changed(self, event: Select.Changed) -> None:
        del event
        self._invalidate()

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        del event
        self._invalidate()

    def _invalidate(self) -> None:
        self._preview = None
        if self.is_mounted:
            self.query_one("#sync-apply", Button).disabled = True

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "sync-cancel":
            self.action_cancel()
            return
        if event.button.id == "sync-add":
            self._add_client()
            return
        if event.button.id == "sync-preview-btn":
            self._preview_now()
        elif event.button.id == "sync-apply":
            self._apply()

    def _add_client(self) -> None:
        try:
            conflict = self.query_one("#sync-conflict", Input).value.strip() or "update"
            if conflict not in {"update", "skip"}:
                raise SSHushError("validation", "conflict must be update or skip")
            remote = self._selected("#sync-dst")
            device = self.app.backend.inventory.get_device(remote)  # type: ignore[attr-defined]
            if device["origin"] != "remote":
                raise SSHushError("not_remote_target", "remote-to-remote and pull are not supported")
            self._clients.append(
                {
                    "device_id": remote,
                    "endpoint_id": device["endpoints"][0]["id"],
                    "identity_key_id": self._selected("#sync-key"),
                    "remote_path": self.query_one("#sync-remote", Input).value.strip(),
                    "includes": self._filters("#sync-include"),
                    "excludes": self._filters("#sync-exclude"),
                    "delete": self.query_one("#sync-delete", Checkbox).value,
                    "conflict": conflict,
                    "direction": "push",
                }
            )
        except (SSHushError, IndexError) as exc:
            message = exc.message if isinstance(exc, SSHushError) else "the remote device has no endpoint"
            self.query_one("#sync-error", Static).update(message)
            return
        self._invalidate()
        lines = [f"{index + 1}. {item['device_id']} -> {item['remote_path']} {item['conflict']} exclude={item['excludes'] or 'none'}" for index, item in enumerate(self._clients)]
        self.query_one("#sync-clients", Static).update("Unsaved batch\n" + "\n".join(lines))

    def _selected(self, ident: str) -> str:
        value = self.query_one(ident, Select).value
        if value is Select.NULL or not isinstance(value, str):
            raise SSHushError("validation", "choose the machine and the key")
        return value

    def _filters(self, ident: str) -> list[str]:
        raw = self.query_one(ident, Input).value
        return [item.strip() for item in raw.split(",") if item.strip()]

    def _preview_now(self) -> None:
        self._cancel = threading.Event()
        secret = self.query_one("#sync-pass", Input).value
        self.query_one("#sync-pass", Input).value = ""
        try:
            conflict = self.query_one("#sync-conflict", Input).value.strip() or "update"
            if conflict not in {"update", "skip"}:
                raise SSHushError("validation", "conflict must be update or skip")
            params = {
                "src": self._selected("#sync-src"),
                "remote": self._selected("#sync-dst"),
                "key": self._selected("#sync-key"),
                "local_path": self.query_one("#sync-local", Input).value.strip(),
                "remote_path": self.query_one("#sync-remote", Input).value.strip(),
                "includes": self._filters("#sync-include"),
                "excludes": self._filters("#sync-exclude"),
                "delete": self.query_one("#sync-delete", Checkbox).value,
                "conflict": conflict,
            }
        except SSHushError as exc:
            self.query_one("#sync-error", Static).update(exc.message)
            return
        self.query_one("#sync-preview", Static).update("Dry run running. Cancel or Esc stops it.")
        self.run_worker(lambda: self._preview_thread(params, secret), thread=True, exclusive=True)

    def _preview_thread(self, params: dict[str, Any], secret: str) -> None:
        backend = self.app.backend  # type: ignore[attr-defined]
        try:
            device = backend.inventory.get_device(params["remote"])
            if device["origin"] != "remote":
                raise SSHushError("not_remote_target", "remote-to-remote copy is not supported")
            if len(self._clients) >= 2:
                preview = backend.preview_sync_batch(
                    src_device_id=params["src"],
                    local_path=params["local_path"],
                    clients=self._clients,
                    passphrase=secret or None,
                    cancel=self._cancel,
                )
            else:
                preview = backend.preview_sync(
                    src_device_id=params["src"],
                    device_id=params["remote"],
                    endpoint_id=device["endpoints"][0]["id"],
                    identity_key_id=params["key"],
                    local_path=params["local_path"],
                    remote_path=params["remote_path"],
                    direction="push",
                    includes=params["includes"],
                    excludes=params["excludes"],
                    delete=params["delete"],
                    conflict=params["conflict"],
                    passphrase=secret or None,
                    cancel=self._cancel,
                )
        except (SSHushError, IndexError) as exc:
            message = exc.message if isinstance(exc, SSHushError) else "the remote device has no endpoint"
            self._ui(self._set, "#sync-error", message)
            return
        self._ui(self._show_preview, preview)

    def _show_preview(self, preview: Any) -> None:
        self._preview = preview
        shown = preview.text
        if preview.executable and preview.confirmation:
            shown = shown + "\n" + preview.confirmation
        self.query_one("#sync-preview", Static).update(shown)
        apply = self.query_one("#sync-apply", Button)
        apply.disabled = not preview.executable
        apply.variant = "error" if self.query_one("#sync-delete", Checkbox).value else "warning"

    def _apply(self) -> None:
        preview = getattr(self, "_preview", None)
        if preview is None or not preview.executable:
            self.query_one("#sync-error", Static).update("Preview a dry run first. Nothing was copied.")
            return
        typed = self.query_one("#sync-confirm", Input).value.strip()
        secret = self.query_one("#sync-pass", Input).value
        self.query_one("#sync-pass", Input).value = ""
        self._applying = True
        self.query_one("#sync-apply", Button).disabled = True
        self.query_one("#sync-preview-btn", Button).disabled = True
        self.query_one("#sync-error", Static).update("Apply running. Cancel or Esc stops it.")
        self.run_worker(lambda: self._apply_thread(preview, typed, secret), thread=True, exclusive=True)

    def _apply_thread(self, preview: Any, typed: str, secret: str) -> None:
        backend = self.app.backend  # type: ignore[attr-defined]
        try:
            job = backend.run_foreground(preview, typed, secret or None, self._cancel)
            label, _kind = presentation(job["status"])
            message = f"{label}. {job.get('error_message') or ''} rsync does not roll back."
        except SSHushError as exc:
            message = f"{exc.code}: {exc.message}"
        self._ui(self._show_apply, message)

    def _show_apply(self, message: str) -> None:
        self._applying = False
        if not self.is_mounted:
            return
        self.query_one("#sync-error", Static).update(message)
        self.query_one("#sync-preview-btn", Button).disabled = False


class BrewDialog(_OpDialog):
    def compose(self) -> ComposeResult:
        local, devices, keys = self._pairs()
        with Vertical(classes="dialog tall"):
            yield Label("Homebrew", classes="dlg-title")
            yield Label("Inventory is read-only. Install stays disabled.", classes="hint")
            with Horizontal(classes="row"):
                yield Select(local, prompt="This machine", id="brew-src", allow_blank=True)
                yield Select(devices, prompt="Target", id="brew-dst", allow_blank=True)
            with Horizontal(classes="row"):
                yield Select(keys, prompt="Purpose key", id="brew-key", allow_blank=True)
                yield Input(placeholder="Package token to plan, not to install", id="brew-package")
            with VerticalScroll(id="preview-box"):
                yield Static("No comparison yet.", id="brew-preview")
            yield Input(placeholder="Type the inventory confirmation", id="brew-confirm")
            with Horizontal(classes="buttons"):
                yield Button("Preview inventory", id="brew-preview-btn", variant="primary")
                yield Button("Run inventory", id="brew-run", variant="warning", disabled=True)
                yield Button("Compare machines", id="brew-compare", variant="primary")
                yield Button("Plan install", id="brew-plan")
                yield Button("Install", id="brew-install", variant="error", disabled=True)
                yield Button("Cancel", id="brew-cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "brew-cancel":
            self.dismiss(None)
            return
        backend = self.app.backend  # type: ignore[attr-defined]
        if event.button.id == "brew-plan":
            try:
                preview = backend.preview_brew_install(
                    self._value("#brew-dst"), self.query_one("#brew-package", Input).value.strip()
                )
            except SSHushError as exc:
                self.query_one("#brew-preview", Static).update(f"{exc.code}: {exc.message}")
                return
            self.query_one("#brew-preview", Static).update(preview.text)
            self.query_one("#brew-install", Button).disabled = True
            return
        if event.button.id == "brew-preview-btn":
            try:
                preview = backend.preview_brew_inventory(
                    self._value("#brew-src"),
                    self._value("#brew-dst"),
                    self._endpoint(),
                    self._value("#brew-key"),
                )
            except SSHushError as exc:
                self.query_one("#brew-preview", Static).update(f"{exc.code}: {exc.message}")
                return
            self._brew_preview = preview
            self.query_one("#brew-preview", Static).update(preview.text + f"\nConfirmation: {preview.confirmation}")
            self.query_one("#brew-run", Button).disabled = not preview.executable
            return
        if event.button.id == "brew-compare":
            try:
                preview = backend.preview_brew_compare(
                    self._value("#brew-src"),
                    self._value("#brew-src"),
                    self._value("#brew-dst"),
                    self._value("#brew-key"),
                )
            except SSHushError as exc:
                self.query_one("#brew-preview", Static).update(f"{exc.code}: {exc.message}")
                return
            self._brew_preview = preview
            self.query_one("#brew-preview", Static).update(preview.text + f"\nConfirmation: {preview.confirmation}")
            self.query_one("#brew-run", Button).disabled = not preview.executable
            return
        if event.button.id == "brew-run":
            preview = getattr(self, "_brew_preview", None)
            if preview is None or not preview.executable:
                self.query_one("#brew-preview", Static).update("Nothing was read.")
                return
            self._cancel = threading.Event()
            typed = self.query_one("#brew-confirm", Input).value.strip()
            self.run_worker(lambda: self._brew_thread(preview, typed), thread=True, exclusive=True)

    def _brew_thread(self, preview: Any, typed: str) -> None:
        backend = self.app.backend  # type: ignore[attr-defined]
        try:
            job = backend.run_foreground(preview, typed, None, self._cancel)
            remote_text = str(job.get("error_message") or "")
            listed = brew_parse(remote_text)
            local_text = ""
            binary = __import__("shutil").which("brew") or __import__("os").environ.get("SSHUSH_BREW")
            if binary:
                code, out, _err = __import__("sshush.stage2exec", fromlist=["_local_capture"])._local_capture(
                    [binary, "list", "--formula", "--versions"]
                )
                local_text = out if code == 0 else ""
            diff = brew_diff(brew_parse(local_text), listed)
            message = f"{job['status']}\n{remote_text[:1500]}\nDiff against this machine: {diff}"
        except SSHushError as exc:
            message = f"{exc.code}: {exc.message}"
        self._ui(self._set, "#brew-preview", message)

    def _value(self, ident: str) -> str:
        value = self.query_one(ident, Select).value
        if value is Select.NULL or not isinstance(value, str):
            raise SSHushError("validation", "choose a machine")
        return value

    def _endpoint(self) -> str:
        device = self.app.backend.inventory.get_device(self._value("#brew-dst"))  # type: ignore[attr-defined]
        if not device["endpoints"]:
            raise SSHushError("validation", "the target has no endpoint")
        return str(device["endpoints"][0]["id"])


class HostDialog(_OpDialog):
    def compose(self) -> ComposeResult:
        local, devices, keys = self._pairs()
        with Vertical(classes="dialog tall"):
            yield Label("Host configuration", classes="dlg-title")
            yield Label(
                "Identity and timezone are reports. This dialog does not copy .editorconfig and does not ask for a passphrase.",
                classes="hint",
            )
            yield Label(
                "Encrypted .editorconfig transfer stays disabled here. A preview without a foreground passphrase does not run.",
                classes="hint",
            )
            with Horizontal(classes="row"):
                yield Select(local, prompt="This machine", id="host-src", allow_blank=True)
                yield Select(devices, prompt="Target", id="host-dst", allow_blank=True)
            yield Select(keys, prompt="Purpose key", id="host-key", allow_blank=True)
            with VerticalScroll(id="preview-box"):
                yield Static("No report yet.", id="host-preview")
            yield Input(placeholder="Type the host confirmation", id="host-confirm")
            with Horizontal(classes="buttons"):
                yield Button("Preview report", id="host-read", variant="primary")
                yield Button("Run report", id="host-run", variant="warning", disabled=True)
                yield Button("Cancel", id="host-cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "host-cancel":
            self.dismiss(None)
            return
        backend = self.app.backend  # type: ignore[attr-defined]
        if event.button.id == "host-read":
            try:
                dst = self.query_one("#host-dst", Select).value
                src = self.query_one("#host-src", Select).value
                key = self.query_one("#host-key", Select).value
                if not all(isinstance(item, str) for item in (src, dst, key)):
                    raise SSHushError("validation", "choose a machine and a key")
                device = backend.inventory.get_device(str(dst))
                preview = backend.preview_host_read(str(src), str(dst), device["endpoints"][0]["id"], str(key))
            except (SSHushError, IndexError) as exc:
                message = exc.message if isinstance(exc, SSHushError) else "no endpoint"
                self.query_one("#host-preview", Static).update(message)
                return
            self._host_preview = preview
            self.query_one("#host-preview", Static).update(preview.text + "\n" + host_lines() + f"\n{preview.confirmation}")
            self.query_one("#host-run", Button).disabled = not preview.executable
            return
        preview = getattr(self, "_host_preview", None)
        if preview is None or not preview.executable:
            self.query_one("#host-preview", Static).update("Nothing was read.")
            return
        self._cancel = threading.Event()
        typed = self.query_one("#host-confirm", Input).value.strip()
        self.run_worker(lambda: self._host_thread(preview, typed), thread=True, exclusive=True)

    def _host_thread(self, preview: Any, typed: str) -> None:
        backend = self.app.backend  # type: ignore[attr-defined]
        try:
            job = backend.run_foreground(preview, typed, None, self._cancel)
            message = f"Selected machine\n{job.get('error_message') or job['status']}"
        except SSHushError as exc:
            message = f"{exc.code}: {exc.message}"
        self._ui(self._set, "#host-preview", message)


def brew_parse(text: str) -> list[tuple[str, str]]:
    from sshush.ops.brew import parse_list

    return parse_list(text)


def brew_diff(local: list[tuple[str, str]], remote: list[tuple[str, str]]) -> dict[str, list[str]]:
    from sshush.ops.brew import diff_inventory

    return diff_inventory(local, remote)


def host_lines() -> str:
    from sshush.ops.hostcfg import READ_ONLY, TRANSFERABLE

    return "Read-only: " + ", ".join(READ_ONLY) + "\nTransferable: " + ", ".join(TRANSFERABLE)


class MetricsDialog(_OpDialog):
    def compose(self) -> ComposeResult:
        local, devices, keys = self._pairs()
        with Vertical(classes="dialog tall"):
            yield Label("Fleet metrics", classes="dlg-title")
            yield Label("Multi-target snapshot. Add at least two machines. Not a continuous monitor.", classes="hint")
            with Horizontal(classes="row"):
                yield Select(local, prompt="This machine", id="met-src", allow_blank=True)
                yield Select(devices, prompt="Target", id="met-dst", allow_blank=True)
            yield Select(keys, prompt="Purpose key", id="met-key", allow_blank=True)
            yield Static("No machines selected.", id="met-list")
            with VerticalScroll(id="preview-box"):
                yield Static("No sample yet.", id="metrics-preview")
            yield Input(placeholder="Type the confirmation", id="met-confirm")
            with Horizontal(classes="buttons"):
                yield Button("Add machine", id="met-add")
                yield Button("Preview", id="met-preview", variant="primary")
                yield Button("Sample selected", id="met-run", variant="warning", disabled=True)
                yield Button("Pause", id="met-pause")
                yield Button("Cancel", id="met-cancel")

    def on_mount(self) -> None:
        super().on_mount()
        self._preview = None
        self._cancel = threading.Event()
        self._targets: list[dict[str, str]] = []

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "met-add":
            try:
                device_id = self._need("#met-dst")
                device = self.app.backend.inventory.get_device(device_id)  # type: ignore[attr-defined]
                self._targets.append({"device_id": device_id, "endpoint_id": device["endpoints"][0]["id"]})
            except (SSHushError, IndexError) as exc:
                message = exc.message if isinstance(exc, SSHushError) else "no endpoint"
                self.query_one("#metrics-preview", Static).update(message)
                return
            self._preview = None
            self.query_one("#met-run", Button).disabled = True
            names = []
            for item in self._targets:
                names.append(self.app.backend.inventory.get_device(item["device_id"])["display_name"])  # type: ignore[attr-defined]
            self.query_one("#met-list", Static).update("Selected: " + ", ".join(names))
            return
        if event.button.id in {"met-cancel", "met-pause"}:
            self._cancel.set()
            if event.button.id == "met-cancel":
                self.dismiss(None)
            else:
                self.query_one("#metrics-preview", Static).update(
                    "Pause requested. A remote read is signalled. A local command already running is left to finish and recorded as cancelled."
                )
            return
        backend = self.app.backend  # type: ignore[attr-defined]
        if event.button.id == "met-preview":
            try:
                if len(self._targets) >= 2:
                    preview = backend.preview_fleet(self._need("#met-src"), self._need("#met-key"), self._targets)
                else:
                    dst = self._need("#met-dst")
                    device = backend.inventory.get_device(dst)
                    preview = backend.preview_metrics(
                        self._need("#met-src"), dst, device["endpoints"][0]["id"], self._need("#met-key")
                    )
            except (SSHushError, IndexError) as exc:
                message = exc.message if isinstance(exc, SSHushError) else "no endpoint"
                self.query_one("#metrics-preview", Static).update(message)
                return
            self._preview = preview
            self.query_one("#metrics-preview", Static).update(preview.text)
            self.query_one("#met-run", Button).disabled = not preview.executable
            return
        preview = getattr(self, "_preview", None)
        if preview is None or not preview.executable:
            self.query_one("#metrics-preview", Static).update("Nothing was collected.")
            return
        self._cancel = threading.Event()
        typed = self.query_one("#met-confirm", Input).value.strip()
        self.run_worker(lambda: self._metrics_thread(preview, typed), thread=True, exclusive=True)

    def _metrics_thread(self, preview: Any, typed: str) -> None:
        backend = self.app.backend  # type: ignore[attr-defined]
        try:
            job = backend.run_foreground(preview, typed, None, self._cancel)
            message = f"{job['status']}. {job.get('error_message') or ''}"
        except SSHushError as exc:
            message = f"{exc.code}: {exc.message}"
        self._ui(self._set, "#metrics-preview", message)

    def _need(self, ident: str) -> str:
        value = self.query_one(ident, Select).value
        if value is Select.NULL or not isinstance(value, str):
            raise SSHushError("validation", "choose a machine")
        return value


class WorkflowDialog(SSHushModal):
    """Create, run, and schedule a saved workflow. Handlers that execute work use a thread."""

    def compose(self) -> ComposeResult:
        local, devices, keys = self._pairs()
        actions = [
            ("Host report", "host.read"),
            ("Metrics sample", "metrics.collect"),
            ("Homebrew inventory", "brew.inventory"),
            ("File sync push", "sync.push"),
        ]
        with Vertical(classes="dialog"):
            yield Label("Workflows", classes="dlg-title")
            yield Label(
                "A sync step waits for a new approval. Deletion stays off.",
                classes="hint",
            )
            with Horizontal(classes="row"):
                yield Input(placeholder="Workflow name", id="wf-name")
                yield Select(actions, prompt="Step", id="wf-action", value="host.read")
            with Horizontal(classes="row"):
                yield Select(local, prompt="This machine", id="wf-src", allow_blank=True)
                yield Select(devices, prompt="Target", id="wf-dst", allow_blank=True)
            with Horizontal(classes="row"):
                yield Select(keys, prompt="Purpose key", id="wf-key", allow_blank=True)
                yield Input(value="update", placeholder="conflict: update or skip", id="wf-conflict")
            with Horizontal(classes="row"):
                yield Input(placeholder="Local directory for sync", id="wf-local")
                yield Input(placeholder="Remote directory for sync", id="wf-remote")
            yield Static("No steps yet.", id="wf-steps")
            yield Select([], prompt="Saved workflow", id="wf-saved", allow_blank=True)
            with VerticalScroll(id="preview-box"):
                yield Static("No run yet.", id="wf-status")
            with Horizontal(classes="row"):
                yield Input(placeholder="Type the confirmation from the preview", id="wf-confirm")
                yield Input(placeholder="Passphrase if the key is encrypted", id="wf-pass", password=True)
            with Horizontal(classes="row"):
                yield Input(placeholder="Hour", id="wf-hour", value="9")
                yield Input(placeholder="Minute", id="wf-minute", value="0")
                yield Input(placeholder="Timezone", id="wf-zone", value="UTC")
                yield Input(placeholder="missed: skip or once", id="wf-missed", value="skip")
            with Horizontal(classes="buttons"):
                yield Button("Add step", id="wf-add")
                yield Button("Save", id="wf-save", variant="primary")
                yield Button("Run", id="wf-run", variant="warning")
                yield Button("Pause", id="wf-pause")
                yield Button("Resume", id="wf-resume")
                yield Button("Cancel run", id="wf-cancel-run")
            with Horizontal(classes="buttons"):
                yield Button("Load", id="wf-load")
                yield Button("Preview step", id="wf-preview")
                yield Button("Approve step", id="wf-approve", variant="warning")
                yield Button("Enable trigger", id="wf-trigger-on")
                yield Button("Disable trigger", id="wf-trigger-off")
            with Horizontal(classes="buttons"):
                yield Button("Arm schedule", id="wf-arm")
                yield Button("Disable schedule", id="wf-disarm")
                yield Button("Reconcile", id="wf-reconcile")
                yield Button("Close", id="wf-close")

    def on_mount(self) -> None:
        super().on_mount()
        self._steps: list[dict[str, Any]] = []
        self._run_id = ""
        self._cancel = threading.Event()
        saved = self.app.backend.workflows.list_workflows()  # type: ignore[attr-defined]
        if saved:
            self.query_one("#wf-saved", Select).set_options([(item["name"], item["name"]) for item in saved])
        runs = self.app.backend.workflows.list_runs()  # type: ignore[attr-defined]
        if runs:
            self._show_run(runs[-1])
            return
        self._refresh_saved()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "wf-close":
            self._cancel.set()
            self.dismiss(None)
            return
        if event.button.id == "wf-add":
            self._add_step()
            return
        if event.button.id == "wf-save":
            self._save()
            return
        if event.button.id == "wf-run":
            self._begin_run()
            return
        if event.button.id == "wf-pause" and self._run_id:
            self._control("pause")
            return
        if event.button.id == "wf-cancel-run" and self._run_id:
            self._control("cancel")
            return
        if event.button.id == "wf-resume" and self._run_id:
            self._resume()
            return
        if event.button.id == "wf-reconcile" and self._run_id:
            self._reconcile()
            return
        if event.button.id == "wf-arm":
            self._schedule(True)
            return
        if event.button.id == "wf-disarm":
            self._schedule(False)
            return
        if event.button.id == "wf-load":
            self._load()
            return
        if event.button.id == "wf-preview":
            self._preview_step()
            return
        if event.button.id == "wf-approve":
            self._approve_step()
            return
        if event.button.id == "wf-trigger-on":
            self._trigger(True)
            return
        if event.button.id == "wf-trigger-off":
            self._trigger(False)

    def _selected(self, ident: str, blank: str) -> str:
        value = self.query_one(ident, Select).value
        if value is Select.NULL or not isinstance(value, str):
            return blank
        return value

    def _add_step(self) -> None:
        try:
            action = self.query_one("#wf-action", Select).value
            if not isinstance(action, str):
                raise SSHushError("validation", "choose a step")
            src = self._selected("#wf-src", "")
            dst = self._selected("#wf-dst", "")
            if not src or not dst:
                raise SSHushError("validation", "choose this machine and the target")
            device = self.app.backend.inventory.get_device(dst)  # type: ignore[attr-defined]
            key = self._selected("#wf-key", "")
            step: dict[str, Any] = {
                "key": f"step{len(self._steps) + 1}",
                "action": action,
                "src_device_id": src,
                "device_id": dst,
                "endpoint_id": device["endpoints"][0]["id"],
                "identity_key_id": key,
                "timeout_seconds": 20,
                "retries": 1 if action != "sync.push" else 0,
                "depends_on": [] if not self._steps else [self._steps[-1]["key"]],
            }
            if action == "sync.push":
                conflict = self.query_one("#wf-conflict", Input).value.strip() or "update"
                step.update(
                    {
                        "local_path": self.query_one("#wf-local", Input).value.strip(),
                        "remote_path": self.query_one("#wf-remote", Input).value.strip(),
                        "conflict": conflict,
                        "includes": [],
                        "excludes": [],
                    }
                )
            self._steps.append(step)
        except (SSHushError, IndexError) as exc:
            message = exc.message if isinstance(exc, SSHushError) else "the target has no endpoint"
            self.query_one("#wf-status", Static).update(message)
            return
        lines = [f"{item['key']} {item['action']} -> {item['device_id']}" for item in self._steps]
        self.query_one("#wf-steps", Static).update("\n".join(lines))

    def _document(self) -> dict[str, Any]:
        name = self.query_one("#wf-name", Input).value.strip()
        if not name or not self._steps:
            raise SSHushError("validation", "name the workflow and add a step")
        return {"name": name, "steps": self._steps}

    def _save(self) -> None:
        try:
            saved = self.app.backend.save_workflow(self._document())  # type: ignore[attr-defined]
        except SSHushError as exc:
            self.query_one("#wf-status", Static).update(f"{exc.code}: {exc.message}")
            return
        self.query_one("#wf-status", Static).update(f"Saved {saved['name']}. Mutations are not approved by saving.")
        self.query_one("#wf-saved", Select).set_options(
            [(item["name"], item["name"]) for item in self.app.backend.workflows.list_workflows()]  # type: ignore[attr-defined]
        )
        self._refresh_saved()

    def _begin_run(self) -> None:
        self._cancel = threading.Event()
        name = self.query_one("#wf-name", Input).value.strip()
        self.query_one("#wf-status", Static).update("Run started. Pause or Cancel run stops it between steps.")
        self.run_worker(lambda: self._run_thread(name), thread=True, exclusive=True)

    def _run_thread(self, name: str) -> None:
        backend = self.app.backend  # type: ignore[attr-defined]
        try:
            run = backend.workflows.start_run(name)
            self._run_id = run["id"]
            self._tick_until_settled(run["id"])
        except SSHushError as exc:
            self._ui(self._set, "#wf-status", f"{exc.code}: {exc.message}")

    def _tick_until_settled(self, run_id: str) -> None:
        backend = self.app.backend  # type: ignore[attr-defined]
        waiting = {"paused", "awaiting_approval", "awaiting_passphrase", "needs_reconciliation"}
        terminal = {"succeeded", "failed", "partial", "cancelled", "blocked"}
        while not self._cancel.is_set():
            current = backend.workflows.get_run(run_id)
            if current["status"] in waiting or current["status"] in terminal:
                self._ui(self._show_run, current)
                return
            outcome = backend.workflow_tick("tui")
            if outcome.get("state") == "idle":
                current = backend.workflows.get_run(run_id)
                self._ui(self._show_run, current)
                return
        current = backend.workflows.get_run(run_id)
        self._ui(self._show_run, current)

    def _show_run(self, run: dict[str, Any]) -> None:
        self._run_id = run["id"]
        lines = [f"Run {run['id']} {run['status']}"]
        for step in run["steps"]:
            detail = step.get("error_message") or step.get("result_text") or ""
            lines.append(f"{step['step_key']} {step['action']} {step['status']} {detail[:32]}".rstrip())
        schedules = self.app.backend.workflows.list_schedules()  # type: ignore[attr-defined]
        for item in schedules:
            state = "enabled" if item["enabled"] else "disabled"
            lines.append(f"Schedule {item['name']} {state} next {item['next_fire_at']} missed={item['missed']}")
        if run["status"] == "awaiting_approval":
            lines.append("This sync was not started. Approve it from the CLI with a fresh confirmation.")
        if run["status"] == "needs_reconciliation":
            lines.append("An interrupted mutation was not replayed. Reconcile skips it.")
        self.query_one("#wf-status", Static).update("\n".join(lines))

    def _control(self, control: str) -> None:
        try:
            run = self.app.backend.workflows.request_control(self._run_id, control)  # type: ignore[attr-defined]
        except SSHushError as exc:
            self.query_one("#wf-status", Static).update(f"{exc.code}: {exc.message}")
            return
        self._show_run(run)

    def _resume(self) -> None:
        try:
            self.app.backend.workflows.resume(self._run_id)  # type: ignore[attr-defined]
        except SSHushError as exc:
            self.query_one("#wf-status", Static).update(f"{exc.code}: {exc.message}")
            return
        run_id = self._run_id
        self.run_worker(lambda: self._tick_until_settled(run_id), thread=True, exclusive=True)

    def _reconcile(self) -> None:
        try:
            run = self.app.backend.workflows.reconcile(self._run_id)  # type: ignore[attr-defined]
        except SSHushError as exc:
            self.query_one("#wf-status", Static).update(f"{exc.code}: {exc.message}")
            return
        self._show_run(run)
        run_id = self._run_id
        self.run_worker(lambda: self._tick_until_settled(run_id), thread=True, exclusive=True)

    def _schedule(self, enabled: bool) -> None:
        name = self.query_one("#wf-name", Input).value.strip()
        schedule_name = f"{name}-daily" if name else ""
        try:
            if not enabled:
                saved = self.app.backend.workflows.set_schedule_enabled(schedule_name, False)  # type: ignore[attr-defined]
            else:
                hour = int(self.query_one("#wf-hour", Input).value.strip() or "0")
                minute = int(self.query_one("#wf-minute", Input).value.strip() or "0")
                zone = self.query_one("#wf-zone", Input).value.strip() or "UTC"
                missed = self.query_one("#wf-missed", Input).value.strip() or "skip"
                saved = self.app.backend.workflows.add_schedule(  # type: ignore[attr-defined]
                    schedule_name,
                    name,
                    hour=hour,
                    minute=minute,
                    timezone=zone,
                    missed=missed,
                    enabled=True,
                )
        except (SSHushError, ValueError) as exc:
            message = exc.message if isinstance(exc, SSHushError) else "hour and minute must be numbers"
            self.query_one("#wf-status", Static).update(message)
            return
        state = "enabled" if saved["enabled"] else "disabled"
        self.query_one("#wf-status", Static).update(
            f"Schedule {saved['name']} {state}. Next {saved['next_fire_at']} ({saved['timezone']}). Missed runs: {saved['missed']}."
        )

    def _load(self) -> None:
        name = self._selected("#wf-saved", "")
        if not name:
            self.query_one("#wf-status", Static).update("Choose a saved workflow.")
            return
        workflow = self.app.backend.workflows.get_by_name(name)  # type: ignore[attr-defined]
        self._steps = list(workflow["document"]["steps"])
        self.query_one("#wf-name", Input).value = workflow["name"]
        lines = [f"{item['key']} {item['action']} -> {item['device_id']}" for item in self._steps]
        self.query_one("#wf-steps", Static).update("\n".join(lines) or "No steps.")
        trigger = self.app.backend.workflows.trigger_for(workflow["id"])  # type: ignore[attr-defined]
        state = "enabled" if trigger["enabled"] else "disabled"
        extra = f"\nTrigger {state} on {trigger['on_status'] or 'none'}."
        self.query_one("#wf-status", Static).update(f"Loaded {workflow['name']}.{extra}")

    def _trigger(self, enabled: bool) -> None:
        name = self.query_one("#wf-name", Input).value.strip()
        try:
            trigger = self.app.backend.workflows.set_trigger_enabled(name, enabled)  # type: ignore[attr-defined]
        except SSHushError as exc:
            self.query_one("#wf-status", Static).update(f"{exc.code}: {exc.message}")
            return
        state = "enabled" if trigger["enabled"] else "disabled"
        self.query_one("#wf-status", Static).update(f"Trigger {state}.")

    def _waiting_step(self) -> tuple[str, str]:
        if not self._run_id:
            raise SSHushError("not_waiting", "run the workflow first")
        run = self.app.backend.workflows.get_run(self._run_id)  # type: ignore[attr-defined]
        step = next((item for item in run["steps"] if item["status"] == "awaiting_approval"), None)
        if step is None:
            raise SSHushError("not_waiting", f"run is {run['status']}")
        return self._run_id, step["step_key"]

    def _preview_step(self) -> None:
        try:
            run_id, step_key = self._waiting_step()
        except SSHushError as exc:
            self.query_one("#wf-status", Static).update(f"{exc.code}: {exc.message}")
            return
        secret = self.query_one("#wf-pass", Input).value
        self.query_one("#wf-pass", Input).value = ""
        self.run_worker(lambda: self._preview_thread(run_id, step_key, secret), thread=True, exclusive=True)

    def _preview_thread(self, run_id: str, step_key: str, secret: str) -> None:
        backend = self.app.backend  # type: ignore[attr-defined]
        try:
            preview = backend.preview_workflow_step(run_id, step_key, secret or None)
            message = preview.text
        except SSHushError as exc:
            message = f"{exc.code}: {exc.message}"
        self._ui(self._set, "#wf-status", message)

    def _approve_step(self) -> None:
        try:
            run_id, step_key = self._waiting_step()
        except SSHushError as exc:
            self.query_one("#wf-status", Static).update(f"{exc.code}: {exc.message}")
            return
        typed = self.query_one("#wf-confirm", Input).value.strip()
        secret = self.query_one("#wf-pass", Input).value
        self.query_one("#wf-pass", Input).value = ""
        self.query_one("#wf-confirm", Input).value = ""
        self._cancel = threading.Event()
        self.run_worker(lambda: self._approve_thread(run_id, step_key, typed, secret), thread=True, exclusive=True)

    def _approve_thread(self, run_id: str, step_key: str, typed: str, secret: str) -> None:
        backend = self.app.backend  # type: ignore[attr-defined]
        try:
            run = backend.approve_workflow_step(run_id, step_key, typed, secret or None, self._cancel)
            if run["status"] == "queued":
                self._tick_until_settled(run_id)
                return
            self._ui(self._show_run, run)
        except SSHushError as exc:
            self._ui(self._set, "#wf-status", f"{exc.code}: {exc.message}")

    def _pairs(self) -> tuple[list[tuple[str, str]], list[tuple[str, str]], list[tuple[str, str]]]:
        backend = self.app.backend  # type: ignore[attr-defined]
        devices = backend.inventory.list_devices()
        local = [(f"{item['display_name']} (this machine)", item["id"]) for item in devices if item["origin"] == "local"]
        remote = [(item["display_name"], item["id"]) for item in devices]
        keys = [(f"{item['purpose']} {item['fingerprint'][:16]}", item["id"]) for item in backend.inventory.list_user_keys()]
        return local, remote, keys

    def _refresh_saved(self) -> None:
        if self._steps:
            return
        workflows = self.app.backend.workflows.list_workflows()  # type: ignore[attr-defined]
        if not workflows:
            return
        names = ", ".join(item["name"] for item in workflows)
        self.query_one("#wf-steps", Static).update("Saved: " + names)


