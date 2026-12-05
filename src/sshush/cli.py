"""Helper CLI. The TUI is the primary interface; this uses the same backend."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from sshush import __version__
from sshush.backend import Backend
from sshush.errors import SSHushError, ValidationError
from sshush.function_map import FUNCTION_MAP
from sshush.themes import DEFAULT, OPT_IN, PALETTES, resolve


def render_text(text: str, *, plain: bool) -> None:
    if plain or os.environ.get("NO_COLOR"):
        print(text)
        return
    try:
        from rich.console import Console

        Console().print(text)
    except Exception:
        print(text)


def theme_list_rows(active: str, *, show_all: bool) -> list[tuple[str, Any, str]]:
    """(mark, palette, note) for ``sshush themes list``: the default first, the rest in their usual order."""
    first = [p for p in PALETTES if p.id == DEFAULT] + [p for p in PALETTES if p.id != DEFAULT]
    rows = [("*" if p.id == active else " ", p, "default" if p.id == DEFAULT else "") for p in first]
    rows += [("*" if p.id == active else " ", p, "opt-in") for p in OPT_IN if show_all or p.id == active]
    return rows


def print_theme_list(active: str, *, show_all: bool, colour: bool) -> None:
    rows = theme_list_rows(active, show_all=show_all)
    id_w = max(len(p.id) for _, p, _ in rows)
    name_w = max(len(p.name) for _, p, _ in rows)
    default_name = next(p.name for _, p, _ in rows if p.id == DEFAULT)
    heading = f"SSHush themes  (default: {default_name}; * = in use)"
    if not colour:
        print(heading)
        for mark, p, note in rows:
            tag = f"  ({note})" if note else ""
            print(f"{mark} {p.id:<{id_w}}  {p.name:<{name_w}}{tag}".rstrip())
        return
    from rich.console import Console
    from rich.text import Text

    console = Console(highlight=False)
    console.print(Text(heading, style="bold"))
    for mark, p, note in rows:
        line = Text(f"{mark} {p.id:<{id_w}}  {p.name:<{name_w}}  ")
        for colour_hex in (p.background, p.surface, p.panel):
            line.append("  ", style=f"on {colour_hex}")
        line.append(" ")
        for colour_hex in (p.foreground, p.muted, p.primary, p.accent):
            line.append("\u2588\u2588", style=colour_hex)
        if note:
            line.append(f"  ({note})", style="bold" if note == "default" else "")
        console.print(line)


def _backend(args: argparse.Namespace) -> Backend:
    root = Path(args.state).expanduser() if args.state else None
    return Backend(root, demo=False)


def _print_error(exc: SSHushError) -> None:
    print(f"{exc.code}: {exc.message}", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sshush",
        description=f"SSHush {__version__}: inventory, approved subnets, keys, pinned host keys, directed checks, and (0.6) mesh config, shell env, sync assignments, scheduled tasks, app config and GitHub keys.",
    )
    parser.add_argument("--state", help="state directory (default: ~/.local/share/sshush)")
    parser.add_argument("--plain", action="store_true", help="plain text, no Rich styling")
    parser.add_argument("--version", action="store_true")
    sub = parser.add_subparsers(dest="command")

    tui = sub.add_parser("tui", help="open the terminal interface")
    tui.add_argument("--demo", action="store_true",
                     help="fictional demo hosts in a separate demo state (~/.local/share/sshush-demo); nothing contacts the network")
    sub.add_parser("version", help="print the version")
    sub.add_parser("capabilities", help="show detected local capabilities")
    sub.add_parser("summary", help="summarize job statuses without calling a partial run complete")
    sub.add_parser("topology", help="print directed topology")
    sub.add_parser("function-map", help="show original script function mapping")

    service = sub.add_parser("service", help="stop a leftover background process")
    service_sub = service.add_subparsers(dest="service_command", required=True)
    service_sub.add_parser("stop", help="stop a service this user already started; this release does not start one")

    devices = sub.add_parser("devices", help="inventory")
    device_sub = devices.add_subparsers(dest="devices_command", required=True)
    device_sub.add_parser("list")
    add = device_sub.add_parser("add")
    add.add_argument("--name", required=True)
    add.add_argument("--user", required=True)
    add.add_argument("--origin", choices=("local", "remote"), default="remote")
    add.add_argument("--endpoint", action="append", required=True, help="host:port or host:port:family:iface")
    add.add_argument("--notes", default="")
    add.add_argument("--dry-run", action="store_true")
    remove = device_sub.add_parser("remove")
    remove.add_argument("--id", required=True)
    remove.add_argument("--confirm-name", required=True)

    policy = sub.add_parser("policy", help="local network policy")
    policy_sub = policy.add_subparsers(dest="policy_command", required=True)
    policy_sub.add_parser("show")
    disc = policy_sub.add_parser("discover", help="numbered list of this Mac's interface prefixes")
    disc.add_argument("--json", action="store_true", help="machine-readable output (with index)")
    enable = policy_sub.add_parser(
        "enable", help="approve a prefix by --index, or by --interface and --cidr (a narrower range is route-pinned)"
    )
    enable.add_argument("--index", type=int, help="0-based index from `policy discover`")
    enable.add_argument("--interface", default="", help="e.g. bridge0")
    enable.add_argument("--cidr", default="", help="exact discovered prefix, or a narrower range such as 169.254.77.0/24")
    enable.add_argument("--confirm", required=True)
    disable = policy_sub.add_parser("disable", help="revoke an approved prefix (undo of enable)")
    disable.add_argument("--interface", required=True)
    disable.add_argument("--cidr", required=True)
    disable.add_argument("--confirm", required=True, help='type "APPROVE REVOKE <interface> <cidr>"')
    pcheck = policy_sub.add_parser("check", help="ALLOWED or DENIED for addresses, with the reason")
    pcheck.add_argument("address", nargs="+")

    jobs = sub.add_parser("jobs", help="job activity")
    jobs_sub = jobs.add_subparsers(dest="jobs_command", required=True)
    jobs_sub.add_parser("list")
    cancel = jobs_sub.add_parser("cancel")
    cancel.add_argument("--id", required=True)

    health = sub.add_parser("health", help="1.1.0: local health for Ops Centre (ops-health/1 with --json)")
    health.add_argument("--json", action="store_true", help="one ops-health/1 JSON object on stdout")

    keys = sub.add_parser("keys", help="purpose-specific keys")
    keys.add_argument("--json", action="store_true", help="1.1.0: key metadata only (sshush-keys/1), never key material")
    keys_sub = keys.add_subparsers(dest="keys_command")
    keys_sub.add_parser("list")
    generate = keys_sub.add_parser("generate")
    generate.add_argument("--purpose", required=True)
    generate.add_argument("--comment", required=True)
    generate.add_argument("--no-passphrase", action="store_true")
    retire = keys_sub.add_parser("retire", help="1.1.1: mark a key retired (the file is kept, never deleted)")
    retire.add_argument("fingerprint")
    retire.add_argument("--confirm", default=None, help='the exact phrase: APPROVE RETIRE <fingerprint>')
    retire.add_argument("--json", action="store_true", help="sshush-keys-retire/1 JSON (no key text)")
    copy_pub = keys_sub.add_parser("copy-public", help="1.1.1: copy the public key (one line) to the clipboard")
    copy_pub.add_argument("fingerprint")
    copy_pub.add_argument("--confirm", default=None, help='the exact phrase: APPROVE COPY PUBLIC <fingerprint>')
    copy_pub.add_argument("--json", action="store_true", help="sshush-keys-copy/1 JSON (no key text)")

    check = sub.add_parser("check", help="preview or run one directed connectivity check")
    check_sub = check.add_subparsers(dest="check_command", required=True)
    preview = check_sub.add_parser("preview")
    preview.add_argument("--src", required=True)
    preview.add_argument("--dst", required=True)
    preview.add_argument("--endpoint", required=True)
    preview.add_argument("--key", required=True)
    run = check_sub.add_parser("run")
    run.add_argument("--src", required=True)
    run.add_argument("--dst", required=True)
    run.add_argument("--endpoint", required=True)
    run.add_argument("--key", required=True)
    run.add_argument("--confirm", required=True)

    themes = sub.add_parser("themes", help="list or save a theme")
    themes_sub = themes.add_subparsers(dest="themes_command", required=True)
    themes_list = themes_sub.add_parser("list")
    themes_list.add_argument("--all", action="store_true", help="also list opt-in themes (HUDdy Slate)")
    choose = themes_sub.add_parser("set")
    choose.add_argument("theme_id")
    from sshush.mesh.cli06 import add_parsers

    add_parsers(sub)
    return parser


def _parse_endpoint(token: str) -> dict[str, Any]:
    parts = token.split(":")
    if len(parts) == 2:
        host, port = parts
        family, iface = "any", ""
    elif len(parts) == 4:
        host, port, family, iface = parts
    else:
        raise SSHushError("validation", "endpoint must be host:port or host:port:family:iface")
    return {"host": host, "port": int(port), "family_preference": family, "interface_preference": iface}


def _foreground_request(argv: list[str]) -> tuple[str, bool] | None:
    try:
        index = argv.index("service")
    except ValueError:
        return None
    if index + 1 >= len(argv) or argv[index + 1] != "foreground":
        return None
    if "--state" not in argv:
        return ("", False)
    state = argv[argv.index("--state") + 1]
    return state, "--demo" in argv


def _discover_table(found: dict[str, Any], policy: Any) -> str:
    from sshush.mesh.views import discover_table

    return discover_table(found, policy)


def main(argv: list[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    foreground_args = _foreground_request(raw)
    if foreground_args is not None:
        state, demo = foreground_args
        if not state:
            print("service foreground requires --state", file=sys.stderr)
            return 2
        from sshush.service import foreground

        foreground(state, demo)
        return 0
    parser = build_parser()
    args = parser.parse_args(raw)
    plain = bool(getattr(args, "plain", False))
    if args.version or args.command in {None, "version"} and args.version:
        print(__version__)
        return 0
    if args.command is None:
        parser.print_help()
        return 0
    if args.command == "version":
        print(__version__)
        return 0
    if args.command == "health":
        from sshush.opscentre.health import main as health_main
        from sshush.paths import default_root

        return health_main(Path(args.state).expanduser() if args.state else default_root(False), as_json=args.json)
    if args.command == "keys" and getattr(args, "keys_command", None) is None and not args.json:
        parser.error("keys: choose list, generate, retire or copy-public, or use --json for key metadata")
    if args.command == "tui":
        from sshush.ui.app import run_tui

        run_tui(Path(args.state).expanduser() if args.state else None, demo=bool(getattr(args, "demo", False)))
        return 0
    try:
        backend = _backend(args)
        if args.command == "capabilities":
            render_text(json.dumps(backend.capabilities(), indent=2), plain=plain)
        elif args.command == "summary":
            render_text(backend.summary(), plain=plain)
        elif args.command == "topology":
            render_text(backend.topology(), plain=plain)
        elif args.command == "function-map":
            for item in FUNCTION_MAP:
                render_text(f"{item['original']}: {item['status']} ({item['where']})", plain=plain)
        elif args.command == "service" and args.service_command == "stop":
            render_text(json.dumps(backend.service_stop()), plain=plain)
        elif args.command == "devices" and args.devices_command == "list":
            render_text(json.dumps(backend.inventory.list_devices(), indent=2), plain=plain)
        elif args.command == "devices" and args.devices_command == "add":
            record = backend.add_device(
                display=args.name,
                origin_value=args.origin,
                user=args.user,
                endpoints=[_parse_endpoint(item) for item in args.endpoint],
                notes=args.notes,
                dry_run=args.dry_run,
            )
            if args.dry_run:
                render_text("dry-run: device was not saved", plain=plain)
            render_text(json.dumps(record, indent=2), plain=plain)
        elif args.command == "devices" and args.devices_command == "remove":
            backend.remove_device(args.id, args.confirm_name)
            render_text("removed", plain=plain)
        elif args.command == "policy" and args.policy_command == "show":
            render_text(json.dumps(backend.policy().as_dict(), indent=2), plain=plain)
        elif args.command == "policy" and args.policy_command == "discover":
            found = backend.discover()
            if args.json:
                render_text(json.dumps(found, indent=2), plain=plain)
            else:
                render_text(_discover_table(found, backend.policy()), plain=True)
                if not found.get("ok"):
                    return 1
        elif args.command == "policy" and args.policy_command == "check":
            from sshush.mesh.views import policy_check

            render_text(policy_check(backend, list(args.address)), plain=True)
        elif args.command in {"mesh", "undo", "shellenv", "sync", "tasks", "config", "github"}:
            from sshush.mesh.cli06 import dispatch

            return dispatch(args, backend)
        elif args.command == "policy" and args.policy_command == "disable":
            render_text(json.dumps(backend.revoke(args.interface, args.cidr, args.confirm).as_dict(), indent=2), plain=plain)
        elif args.command == "policy" and args.policy_command == "enable":
            by_name = bool(args.interface or args.cidr)
            if (args.index is None) == (not by_name) or (by_name and not (args.interface and args.cidr)):
                raise ValidationError("give --index N, or both --interface NAME and --cidr CIDR")
            if by_name:
                updated = backend.enable_interface(args.interface, args.cidr, args.confirm)
            else:
                updated = backend.enable_discovered(args.index, args.confirm)
            render_text(json.dumps(updated.as_dict(), indent=2), plain=plain)
        elif args.command == "jobs" and args.jobs_command == "list":
            render_text(json.dumps(backend.jobs.list_jobs(), indent=2), plain=plain)
        elif args.command == "jobs" and args.jobs_command == "cancel":
            render_text(json.dumps(backend.cancel(args.id), indent=2), plain=plain)
        elif args.command == "keys" and args.keys_command is None and args.json:
            from sshush.opscentre.keysmeta import main as keys_main

            return keys_main(backend)
        elif args.command == "keys" and args.keys_command == "retire":
            from sshush.keyverbs import retire_main

            return retire_main(backend, args.fingerprint, confirm=args.confirm, as_json=args.json)
        elif args.command == "keys" and args.keys_command == "copy-public":
            from sshush.keyverbs import copy_main

            return copy_main(backend, args.fingerprint, confirm=args.confirm, as_json=args.json)
        elif args.command == "keys" and args.keys_command == "list":
            public = [
                {k: v for k, v in row.items() if k != "private_path"}
                for row in backend.inventory.list_user_keys()
            ]
            render_text(json.dumps(public, indent=2), plain=plain)
        elif args.command == "keys" and args.keys_command == "generate":
            passphrase = None
            confirm_empty = False
            if args.no_passphrase:
                confirm_empty = True
            elif sys.stdin.isatty():
                import getpass

                first = getpass.getpass("Passphrase: ")
                second = getpass.getpass("Passphrase again: ")
                if first != second:
                    raise SSHushError("validation", "passphrases did not match")
                passphrase = first
            else:
                raise SSHushError("validation", "passphrase entry needs a TTY, or pass --no-passphrase")
            record = backend.generate_key(
                args.purpose, args.comment, passphrase=passphrase, confirm_empty=confirm_empty
            )
            passphrase = None
            render_text(f"generated {record['id']} {record['fingerprint']}", plain=plain)
        elif args.command == "check" and args.check_command == "preview":
            preview_result = backend.preview_connect(args.src, args.dst, args.endpoint, args.key)
            render_text(preview_result.text, plain=plain)
            if preview_result.executable:
                render_text(f"confirmation: {preview_result.confirmation}", plain=plain)
            else:
                return 1
        elif args.command == "check" and args.check_command == "run":
            import getpass

            preview_result = backend.preview_connect(args.src, args.dst, args.endpoint, args.key)
            passphrase = None
            key = backend.inventory.get_user_key(args.key)
            if key["has_passphrase"]:
                if not sys.stdin.isatty():
                    raise SSHushError("validation", "an encrypted key needs a TTY passphrase prompt")
                passphrase = getpass.getpass("Key passphrase: ")
            job = backend.run_directed_check(preview_result, args.confirm, passphrase)
            passphrase = None
            render_text(f"{job['status']} {job.get('error_message') or ''}", plain=plain)
            if job["status"] != "succeeded":
                return 1
        elif args.command == "themes" and args.themes_command == "list":
            # 1.1.4 (V5): a heading, HUDdy (the default) first and marked, then the other themes; an opt-in theme only
            # with --all or while it is in use. On a colour terminal each row ends with swatches of the theme's
            # background, surface, panel, text, muted, primary and accent; piped or --plain output is plain text.
            print_theme_list(backend.theme_id(), show_all=bool(args.all),
                             colour=not plain and sys.stdout.isatty() and not os.environ.get("NO_COLOR"))
        elif args.command == "themes" and args.themes_command == "set":
            if resolve(args.theme_id) is None:  # 1.0.1: aliases such as gods-eye-hud are accepted
                raise SSHushError("validation", "unknown theme")
            saved = backend.set_theme(args.theme_id)
            render_text(f"saved {saved}", plain=plain)
        else:
            parser.print_help()
            return 2
    except SSHushError as exc:
        _print_error(exc)
        return 1
    return 0
