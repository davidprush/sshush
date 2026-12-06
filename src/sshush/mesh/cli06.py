"""CLI for the 0.6 mesh features. Every mutating command previews first and
needs the typed confirmation it prints (interactively, or with --confirm)."""

from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path
from typing import Any

from sshush.errors import SSHushError, ValidationError
from sshush.mesh import appconfig, changeset, fleet, github, meshplan, shellenv, syncjobs, tasks, views
from sshush.mesh.gate import approve, confirmation_for

TOP = ("mesh", "undo", "shellenv", "sync", "tasks", "config", "github")


def _confirm(p: argparse.ArgumentParser) -> None:
    p.add_argument("--confirm", help="the exact confirmation the preview prints (otherwise you are asked)")


def add_parsers(sub: Any) -> None:
    mesh = sub.add_parser("mesh", help="0.6 mesh: inventory, keys, pins, client fragment, authorized_keys, matrix")
    ms = mesh.add_subparsers(dest="mesh_command", required=True)
    p = ms.add_parser("fleet", help="show the fleet (your Macs) from <state>/fleet.json, or install/save it")
    p.add_argument("--example", action="store_true", help="print the example fleet file (placeholders)")
    p.add_argument("--install", default="", metavar="FILE", help="validate FILE and install it as <state>/fleet.json")
    p.add_argument("--save-state", action="store_true", help="write the fleet an earlier seed recorded to fleet.json")
    _confirm(p)
    p = ms.add_parser("seed", help="add the fleet's members to inventory (from <state>/fleet.json)")
    p.add_argument("--this", required=True, help="this Mac's name in the fleet file")
    _confirm(p)
    _confirm(ms.add_parser("unseed", help="undo the seed"))
    ms.add_parser("show", help="members, roles, pins, and ALLOWED/DENIED for every address")
    p = ms.add_parser("keys", help="create the mesh-admin, mesh-sync and mesh-tasks keys")
    p.add_argument("--admin-no-passphrase", action="store_true", help="make mesh-admin passphrase-free (no prompt)")
    _confirm(p)
    _confirm(ms.add_parser("ops-keys", help="1.1.0: create the restricted Ops Centre keys ops-read, ops-act and ops-models"))
    p = ms.add_parser("ops-act", help="1.1.1: set the ops-act forced command (act-gate or act) on a destination")
    p.add_argument("--to", required=True, help="destination Mac name")
    p.add_argument("--command", dest="ops_act_command", required=True, help='act-gate (default) or act')
    p.add_argument("--via", choices=("lan", "tb"), default="lan")
    p.add_argument("--bootstrap-key", default="", help="existing private key for the first install")
    p.add_argument("--json", action="store_true", help="sshush-ops-act/1 JSON (no key text)")
    _confirm(p)
    p = ms.add_parser("rekey", help="replace a mesh key: retire the old one (kept), create a new one; with undo")
    p.add_argument("--purpose", choices=meshplan.PURPOSES)
    p.add_argument("--no-passphrase", action="store_true", help="the new key is passphrase-free (no prompt)")
    p.add_argument("--undo", default="", metavar="REKEY_ID", help="undo an earlier rekey (rk_...)")
    p.add_argument("--list", action="store_true", help="list earlier rekeys")
    _confirm(p)
    ms.add_parser("hostkey", help="print this Mac's host key line for the other Macs")
    p = ms.add_parser("pin", help="pin host keys from a file of HOSTKEY lines")
    p.add_argument("--hostkeys", required=True)
    _confirm(p)
    _confirm(ms.add_parser("config", help="write the client fragment in the state directory"))
    p = ms.add_parser("authkeys", help="install or remove this Mac's block in a remote authorized_keys")
    p.add_argument("mode", choices=("install", "remove"))
    p.add_argument("--to", required=True)
    p.add_argument("--via", choices=("lan", "tb"), default="lan")
    p.add_argument("--bootstrap-key", default="", help="existing private key (e.g. your mac-ssh-mesh key) for the first install")
    _confirm(p)
    p = ms.add_parser("matrix", help="directed checks from this Mac (or --plan for the whole matrix)")
    p.add_argument("--plan", action="store_true")
    _confirm(p)

    undo = sub.add_parser("undo", help="list or undo SSHush 0.6 file changes")
    us = undo.add_subparsers(dest="undo_command", required=True)
    us.add_parser("list")
    p = us.add_parser("apply")
    p.add_argument("change_id")
    _confirm(p)

    se = sub.add_parser("shellenv", help="restore-path 1.3.0: PATH and env from earlier configs")
    ss = se.add_subparsers(dest="shellenv_command", required=True)
    for name in ("check", "dry-run"):
        p = ss.add_parser(name)
        p.add_argument("--on", default="", help="another mesh Mac (over SSH)")
        _confirm(p)
    p = ss.add_parser("apply", help="apply on this Mac, with snapshot and undo")
    p.add_argument("--all-env", action="store_true")
    _confirm(p)

    sy = sub.add_parser("sync", help="sync assignments (rsync, Thunderbolt first)")
    sys_ = sy.add_subparsers(dest="sync_command", required=True)
    p = sys_.add_parser("assign")
    p.add_argument("--id", required=True)
    p.add_argument("--label", default="")
    p.add_argument("--source", required=True)
    p.add_argument("--to", required=True, help="comma-separated members")
    p.add_argument("--local", required=True, help="folder on the source")
    p.add_argument("--remote", default="", help="folder on members (default: same path)")
    p.add_argument("--exclude", action="append", default=[])
    p.add_argument("--delete", action="store_true", help="mirror deletions (kept in .sshush-versions first)")
    p.add_argument("--every", type=int, default=0, help="schedule hint in minutes (used by tasks)")
    _confirm(p)
    p = sys_.add_parser("unassign")
    p.add_argument("id")
    _confirm(p)
    sys_.add_parser("list")
    p = sys_.add_parser("run")
    p.add_argument("id")
    p.add_argument("--to", required=True)
    _confirm(p)
    sys_.add_parser("runs")
    p = sys_.add_parser("revert")
    p.add_argument("run_id")
    _confirm(p)

    ta = sub.add_parser("tasks", help="LaunchAgent tasks from whitelisted actions")
    ts = ta.add_subparsers(dest="tasks_command", required=True)
    p = ts.add_parser("add")
    p.add_argument("id")
    p.add_argument("--kind", required=True, choices=tasks.KINDS)
    p.add_argument("--assignment", default="")
    p.add_argument("--to", default="")
    p.add_argument("--every", type=int, default=0)
    p.add_argument("--at", default="", help="HH:MM daily")
    _confirm(p)
    ts.add_parser("list")
    p = ts.add_parser("uninstall")
    p.add_argument("id")
    _confirm(p)
    p = ts.add_parser("run", help="what launchd runs; safe to run by hand")
    p.add_argument("id")

    co = sub.add_parser("config", help="app config sync (whitelist, backups, undo)")
    cs = co.add_subparsers(dest="config_command", required=True)
    p = cs.add_parser("export")
    p.add_argument("--only", default="")
    p = cs.add_parser("pull")
    p.add_argument("--from", dest="source", required=True)
    p.add_argument("--remote-path", default="", help="that Mac's state config-export folder")
    _confirm(p)
    for name in ("diff", "apply"):
        p = cs.add_parser(name)
        p.add_argument("--from", dest="source", required=True, help="a mesh Mac you pulled from, 'export', or a folder")
        p.add_argument("--only", default="")
        if name == "apply":
            _confirm(p)

    gh = sub.add_parser("github", help="SSH keys for git over SSH to GitHub")
    gs = gh.add_subparsers(dest="github_command", required=True)
    for name in ("create", "rotate"):
        p = gs.add_parser(name)
        p.add_argument("--label", default=github.PRIMARY)
        p.add_argument("--no-passphrase", action="store_true")
        _confirm(p)
    gs.add_parser("list")
    p = gs.add_parser("register")
    p.add_argument("--label", default=github.PRIMARY)
    p.add_argument("--title", default="")
    _confirm(p)
    p = gs.add_parser("revoke")
    p.add_argument("--label", default=github.PRIMARY)
    p.add_argument("--fingerprint", default="")
    _confirm(p)
    p = gs.add_parser("test")
    p.add_argument("--label", default=github.PRIMARY)


def _say(text: str) -> None:
    sys.stdout.write(text if text.endswith("\n") else text + "\n")
    sys.stdout.flush()


def _gate(backend: Any, payload: dict[str, Any], text: str, args: argparse.Namespace) -> dict[str, Any]:
    _say(text)
    if not sys.stdin.isatty() and args.confirm is None:
        _say(f"Preview only. To apply: --confirm \"{confirmation_for(payload)}\"")
        raise SystemExit(3)
    return approve(backend, payload, text, args.confirm)


def _plan_gate(backend: Any, plan: changeset.ChangePlan, args: argparse.Namespace) -> dict[str, Any] | None:
    if not plan.effective:
        _say(plan.preview_text())
        return None
    payload = plan.payload()
    _gate(backend, payload, plan.preview_text(), args)
    result = changeset.apply_plan(backend.paths.root, plan, payload)
    _say(f"applied {result['files']} file(s). Undo: sshush undo apply {result['id']}")
    return result


def _passphrase_for(backend: Any, purpose: str) -> str | None:
    key = meshplan.active_key(backend, purpose)
    if key and key["has_passphrase"]:
        if not sys.stdin.isatty():
            raise ValidationError(f"the {purpose} key has a passphrase; run this in a terminal")
        return getpass.getpass(f"{purpose} key passphrase: ")
    return None


def _this(backend: Any) -> str:
    return fleet.require_this(fleet.load_mesh(backend.paths.root))


def dispatch(args: argparse.Namespace, backend: Any) -> int:
    cmd = args.command
    if cmd == "mesh":
        return _mesh(args, backend)
    if cmd == "undo":
        if args.undo_command == "list":
            _say(views.undo_list(backend))
            return 0
        payload, text, conflicts = changeset.undo_preview(backend.paths.root, args.change_id)
        if conflicts:
            _say(text)
            return 1
        _gate(backend, payload, text, args)
        result = changeset.apply_undo(backend.paths.root, args.change_id)
        _say(f"undone: {result['restored']} file(s) restored")
        return 0
    if cmd == "shellenv":
        return _shellenv(args, backend)
    if cmd == "sync":
        return _sync(args, backend)
    if cmd == "tasks":
        return _tasks(args, backend)
    if cmd == "config":
        return _config(args, backend)
    if cmd == "github":
        return _github(args, backend)
    return 2


def _mesh(args: argparse.Namespace, backend: Any) -> int:
    c = args.mesh_command
    if c == "fleet":
        if args.example:
            _say(fleet.example_text())
            return 0
        if args.install or args.save_state:
            _plan_gate(backend, fleet.save_plan(backend, args.install), args)
            return 0
        _say(fleet.fleet_text(backend))
        return 0
    if c == "seed":
        payload, text = fleet.seed_plan(backend, args.this)
        _gate(backend, payload, text, args)
        fleet.apply_seed(backend, payload)
        _say("seeded. Next: sshush policy discover, then sshush policy enable (LAN and Thunderbolt Bridge).")
        return 0
    if c == "unseed":
        payload, text = fleet.unseed_plan(backend)
        _gate(backend, payload, text, args)
        fleet.apply_unseed(backend, payload)
        _say("unseeded")
        return 0
    if c == "show":
        _say(views.mesh_show(backend))
        return 0
    if c == "keys":
        return _mesh_keys(args, backend)
    if c == "ops-keys":
        return _mesh_ops_keys(args, backend)
    if c == "ops-act":
        from sshush.mesh.opsact import main as ops_act_main

        return ops_act_main(
            backend, args.to, args.ops_act_command, confirm=args.confirm, as_json=args.json,
            via=args.via, bootstrap_key=args.bootstrap_key,
        )
    if c == "rekey":
        return _mesh_rekey(args, backend)
    if c == "hostkey":
        this = _this(backend)
        line = meshplan.local_host_key_line()
        from sshush.keys import parse_public_key

        _say(f"HOSTKEY {this} {line}")
        _say(f"# fingerprint {parse_public_key(line).fingerprint}")
        return 0
    if c == "pin":
        hostkeys = meshplan.parse_hostkeys_file(Path(args.hostkeys).expanduser().read_text(encoding="utf-8"), backend)
        payload, text, previews = meshplan.pin_plan(backend, hostkeys)
        if not previews:
            _say(text)
            return 1
        _gate(backend, payload, text, args)
        for line in meshplan.apply_pins(backend, previews):
            _say(line)
        return 0
    if c == "config":
        _plan_gate(backend, meshplan.fragment_plan(backend), args)
        return 0
    if c == "authkeys":
        payload, text = meshplan.block_plan(backend, args.to, mode=args.mode, bootstrap_key=args.bootstrap_key,
                                            endpoint=args.via)
        _gate(backend, payload, text, args)
        passphrase = None if args.bootstrap_key else _passphrase_for(backend, "mesh-admin")
        job = meshplan.run_block(backend, payload, passphrase=passphrase)
        _say(f"{job['status']}: {job.get('error_message') or ''}")
        return 0 if job["status"] == "succeeded" else 1
    if c == "matrix":
        if args.plan:
            _say(views.matrix_plan(backend))
            return 0
        mpayload, mtext, preview = meshplan.matrix_preview(backend)
        if mpayload is None:
            _say(mtext)
            return 0
        _gate(backend, mpayload, mtext, args)
        job = backend.run_directed_check(preview, preview.confirmation, _passphrase_for(backend, "mesh-admin"))
        _say(f"matrix from {mpayload['this']}: {job['status']} {job.get('error_message') or ''}")
        return 0 if job["status"] == "succeeded" else 1
    return 2


def _mesh_keys(args: argparse.Namespace, backend: Any) -> int:
    """Collect every input first, then create the keys. mesh-sync and mesh-tasks are
    created even when mesh-admin is skipped (no passphrase decision) or fails."""
    from sshush.mesh.rekey import ask_new_passphrase

    this = _this(backend)
    missing = meshplan.missing_purposes(backend)
    if not missing:
        _say("mesh-admin, mesh-sync and mesh-tasks already exist. Existing keys are never replaced;"
             " use `sshush mesh rekey --purpose ...` to replace one.")
        return 0
    admin_pp: str | None = None
    skipped = ""
    if "mesh-admin" in missing and not args.admin_no_passphrase:
        try:
            admin_pp = ask_new_passphrase("mesh-admin")
        except ValidationError as exc:
            skipped = exc.message
    create = [p for p in missing if not (p == "mesh-admin" and skipped)]
    if not create:
        _say(f"Nothing created: {skipped}")
        return 1
    payload = {"action": "key.create", "purposes": create, "this": this}
    text = "Create ed25519 keys in the SSHush state directory (0600):\n" + "".join(
        f"  {p}" + ("  (no passphrase: runs unattended, restricted on the remote side)" if p in meshplan.UNATTENDED
                    else "  (protected by the passphrase you typed)" if admin_pp else "  (passphrase-free, as you chose)")
        + "\n" for p in create)
    if skipped:
        text += f"  mesh-admin is skipped ({skipped}). Run `sshush mesh keys` again later to add it.\n"
    text += "Undo: keys are never deleted; replace one with `sshush mesh rekey --purpose ...`.\n"
    try:
        _gate(backend, payload, text, args)
    except BaseException:
        admin_pp = None
        raise
    failed = []
    for purpose in create:
        pp = admin_pp if purpose == "mesh-admin" else None
        try:
            record = backend.generate_key(purpose, f"sshush-{this}-{purpose}", passphrase=pp, confirm_empty=pp is None)
            _say(f"created {purpose} {record['fingerprint']}  passphrase={'yes' if record['has_passphrase'] else 'no'}")
        except SSHushError as exc:
            failed.append(purpose)
            _say(f"FAILED {purpose}: {exc.message} (the other keys are still created)")
        finally:
            pp = None
    admin_pp = None
    return 1 if failed or skipped else 0


def _mesh_ops_keys(args: argparse.Namespace, backend: Any) -> int:
    """1.1.0 (Ops Centre S4): the three restricted Ops keys, through the same preview + typed approval as mesh keys
    (``APPROVE NEW KEYS ops-read,ops-act,ops-models``). Passphrase-free: they run unattended and are restricted on the
    remote side by forced commands. Works whether or not any Ops Centre component is installed."""
    this = _this(backend)
    create = meshplan.missing_ops_purposes(backend)
    if not create:
        _say("ops-read, ops-act and ops-models already exist. Existing keys are never replaced.")
        return 0
    payload = {"action": "key.create", "purposes": create, "this": this}
    text = meshplan.ops_keys_text(create)
    _gate(backend, payload, text, args)
    failed = []
    for purpose in create:
        try:
            record = backend.generate_key(purpose, f"sshush-{this}-{purpose}", passphrase=None, confirm_empty=True)
            _say(f"created {purpose} {record['fingerprint']}  passphrase=no")
        except SSHushError as exc:
            failed.append(purpose)
            _say(f"FAILED {purpose}: {exc.message} (the other keys are still created)")
    return 1 if failed else 0


def _mesh_rekey(args: argparse.Namespace, backend: Any) -> int:
    from sshush.mesh import rekey
    from sshush.mesh.rekey import ask_new_passphrase

    if args.list:
        _say(views.rekey_list(backend))
        return 0
    if args.undo:
        payload, text = rekey.undo_preview(backend, args.undo)
        _gate(backend, payload, text, args)
        row = rekey.apply_undo(backend, payload)
        _say(f"undone {row['id']}: the earlier {row['purpose']} key is active again")
        return 0
    if not args.purpose:
        raise ValidationError("give --purpose mesh-admin|mesh-sync|mesh-tasks (or --undo / --list)")
    payload, text = rekey.rekey_preview(backend, args.purpose, no_passphrase=args.no_passphrase or args.purpose in meshplan.UNATTENDED)
    passphrase: str | None = None
    if not payload["no_passphrase"]:
        # Ask before approving, so nothing changes if the passphrase step fails.
        if not sys.stdin.isatty() and args.confirm is not None:
            raise ValidationError("a protected key needs a terminal for its passphrase; or pass --no-passphrase")
        if sys.stdin.isatty():
            passphrase = ask_new_passphrase(args.purpose)
            if passphrase is None:
                payload, text = rekey.rekey_preview(backend, args.purpose, no_passphrase=True)
    try:
        _gate(backend, payload, text, args)
        row = rekey.apply_rekey(backend, payload, passphrase)
    finally:
        passphrase = None
    _say(f"{row['purpose']}: new key {row['new_fingerprint']}  passphrase={'yes' if row['new_has_passphrase'] else 'no'}\n"
         f"Undo: sshush mesh rekey --undo {row['id']}\n"
         "Then: sshush mesh config (the fragment uses the new key) and, on Macs that already have this Mac's block,\n"
         "      sshush mesh authkeys install --to <mac>")
    return 0


def _shellenv(args: argparse.Namespace, backend: Any) -> int:
    c = args.shellenv_command
    if c in {"check", "dry-run"} and args.on:
        payload, text = shellenv.remote_preview(backend, args.on, c)
        _gate(backend, payload, text, args)
        key = backend.inventory.get_user_key(payload["identity_key_id"])
        pp = getpass.getpass("key passphrase: ") if key["has_passphrase"] else None
        code, out = shellenv.run_remote(backend, payload, passphrase=pp)
        _say(out)
        return code
    if c == "check":
        code, out = shellenv.check_local()
        _say(out)
        return code
    if c == "dry-run":
        code, out = shellenv.dry_run_local()
        _say(out)
        return code
    payload, text = shellenv.apply_preview(args.all_env)
    _gate(backend, payload, text, args)
    result = shellenv.apply_local(backend.paths.root, payload)
    _say(result["output"])
    _say(f"{result['changed']} file(s) changed. Undo: sshush undo apply {result['id']}")
    return 0 if result["exit_code"] == 0 else 1


def _sync(args: argparse.Namespace, backend: Any) -> int:
    c = args.sync_command
    if c == "assign":
        item = {"id": args.id, "label": args.label, "source": args.source,
                "members": [m.strip() for m in args.to.split(",") if m.strip()],
                "local_path": args.local, "remote_path": args.remote or args.local, "excludes": args.exclude,
                "delete": args.delete, "schedule": {"every_minutes": args.every} if args.every else {}}
        _plan_gate(backend, syncjobs.assign_plan(backend, item), args)
        return 0
    if c == "unassign":
        _plan_gate(backend, syncjobs.assign_plan(backend, None, remove=args.id), args)
        return 0
    if c == "list":
        _say(views.sync_list(backend))
        return 0
    if c == "run":
        preview = syncjobs.run_preview(backend, args.id, args.to, passphrase=None)
        _say(preview.text)
        if not sys.stdin.isatty() and args.confirm is None:
            _say(f"Preview only. To apply: --confirm \"{preview.confirmation}\"")
            return 3
        typed = args.confirm if args.confirm is not None else input(f"Type exactly: {preview.confirmation}\n> ").strip()
        job = backend.run_foreground(preview, typed)
        run = syncjobs.record_run(backend, args.id, args.to, preview, job)
        _say(f"{job['status']}: {job.get('error_message') or ''}\nUndo: sshush sync revert {run['run_id']}")
        return 0 if job["status"] == "succeeded" else 1
    if c == "runs":
        _say(views.sync_runs(backend))
        return 0
    if c == "revert":
        payload, text = syncjobs.revert_preview(backend, args.run_id)
        _gate(backend, payload, text, args)
        job = syncjobs.run_revert(backend, payload)
        _say(f"{job['status']}: {job.get('error_message') or ''}")
        return 0 if job["status"] == "succeeded" else 1
    return 2


def _tasks(args: argparse.Namespace, backend: Any) -> int:
    c = args.tasks_command
    if c == "add":
        if bool(args.every) == bool(args.at):
            raise ValidationError("give exactly one of --every MINUTES or --at HH:MM")
        if args.every:
            schedule = {"every_minutes": args.every}
        else:
            hour, _, minute = args.at.partition(":")
            schedule = {"hour": int(hour), "minute": int(minute or 0)}
        task = tasks.define(backend, args.id, args.kind, schedule, {"assignment": args.assignment, "to": args.to})
        payload, text, plan = tasks.install_plan(backend, task)
        _gate(backend, payload, text, args)
        result = tasks.install(backend, payload, plan)
        _say(f"installed {tasks.label_for(task['id'])}. Undo: sshush tasks uninstall {task['id']} (change {result['id']})")
        return 0
    if c == "list":
        _say(views.tasks_list(backend))
        return 0
    if c == "uninstall":
        payload, text, plan = tasks.uninstall_plan(backend, args.id)
        _gate(backend, payload, text, args)
        tasks.uninstall(backend, payload, plan)
        _say(f"removed {args.id}; launchd no longer knows {tasks.label_for(args.id)}")
        return 0
    if c == "run":
        job = tasks.run_task(backend, args.id)
        return 0 if job["status"] == "succeeded" else 1
    return 2


def _config(args: argparse.Namespace, backend: Any) -> int:
    c = args.config_command
    only = [x for x in getattr(args, "only", "").split(",") if x] or None
    if c == "export":
        manifest = appconfig.export(backend, only, this=fleet.load_mesh(backend.paths.root).get("this", ""))
        for item in manifest["files"]:
            _say(f"  exported {item['category']:8} ~/{item['path']}")
        for item in manifest["refused"]:
            _say(f"  refused  ~/{item['path']}: {item['why']}")
        _say(f"Snapshot: {appconfig.export_dir(backend.paths.root)} (state directory, 0700)")
        return 0
    if c == "pull":
        remote = args.remote_path or f"/Users/{fleet.fleet_user(backend)}/.local/share/sshush/config-export"
        preview = appconfig.pull_preview(backend, args.source, remote)
        _say(preview.text)
        if not preview.executable:
            return 1
        if not sys.stdin.isatty() and args.confirm is None:
            _say(f"Preview only. To apply: --confirm \"{preview.confirmation}\"")
            return 3
        typed = args.confirm if args.confirm is not None else input(f"Type exactly: {preview.confirmation}\n> ").strip()
        job = backend.run_foreground(preview, typed)
        _say(f"{job['status']}: {job.get('error_message') or ''}")
        return 0 if job["status"] == "succeeded" else 1
    folder = appconfig.snapshot_folder(backend, args.source)
    if c == "diff":
        _say(appconfig.diff(folder, only))
        return 0
    _plan_gate(backend, appconfig.apply_plan_for(backend, folder, only), args)
    return 0


def _github(args: argparse.Namespace, backend: Any) -> int:

    c = args.github_command
    if c in {"create", "rotate"}:
        label = github.label_ok(args.label)
        if c == "create" and github.active(backend, label) is not None:
            raise ValidationError(f"a GitHub key for {label} exists; use `sshush github rotate --label {label}`")
        purpose = github.next_purpose(backend, label)
        payload = {"action": "key.create", "purposes": [purpose]}
        text = (f"Create GitHub key {purpose} in the SSHush state directory (ed25519, 0600).\n"
                + ("Rotation: the old key stays registered and usable until you revoke it after `sshush github test`.\n"
                   if c == "rotate" else "")
                + "Then: sshush mesh config (fragment), sshush github register, sshush github test.\n")
        _gate(backend, payload, text, args)
        passphrase, empty = None, True
        if not args.no_passphrase:
            if not sys.stdin.isatty():
                raise ValidationError("a passphrase needs a terminal; or pass --no-passphrase")
            first = getpass.getpass("Passphrase for the GitHub key: ")
            if first != getpass.getpass("Again: "):
                raise ValidationError("passphrases did not match")
            passphrase, empty = first, False
        import socket

        host = socket.gethostname().split(".")[0].lower() or "mac"
        record = backend.generate_key(purpose, f"sshush-github-{label}@{host}", passphrase=passphrase, confirm_empty=empty)
        passphrase = None
        _say(f"created {purpose} {record['fingerprint']}\npublic key: {record['private_path']}.pub")
        return 0
    if c == "list":
        _say(views.github_list(backend))
        return 0
    if c == "register":
        import socket

        title = args.title or f"SSHush {socket.gethostname().split('.')[0]} {args.label}"
        payload, text = github.add_preview(backend, args.label, title)
        _gate(backend, payload, text, args)
        _say(github.run_add(backend, payload))
        return 0
    if c == "revoke":
        payload, text = github.delete_preview(backend, args.label, args.fingerprint)
        _gate(backend, payload, text, args)
        _say(github.run_delete(backend, payload))
        return 0
    if c == "test":
        ok, line = github.test_login(backend, args.label)
        _say(("PASS " if ok else "FAIL ") + line)
        return 0 if ok else 1
    return 2
