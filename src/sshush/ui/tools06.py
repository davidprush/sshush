"""TUI screens for the SSHush 0.6 mesh tools.

Each screen follows the existing dialog pattern: pick an action, fill its
fields, press Preview, read the exact change, type the approval line, press
Approve. A wrong line, a failed run or a validation error leaves every field
as typed (passphrase fields are cleared after each run attempt). Editing a
field after a preview drops that preview, so an approval always matches what
was shown. Back and Esc always return to the main screen.

The screens call the same functions as the `sshush mesh/sync/tasks/config/
github/undo` commands; there is no second implementation of any change.
"""

from __future__ import annotations

import asyncio
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Input, Label, Select, Static, TextArea

from sshush.errors import SSHushError, ValidationError
from sshush.mesh import appconfig, changeset, fleet, github, meshplan, shellenv, syncjobs, tasks, views
from sshush.mesh.gate import approve, confirmation_for
from sshush.ui.dialogs import SSHushModal

# Herdr's config location has not been confirmed on a real Mac yet.
UNCONFIRMED = {"herdr": "path unconfirmed"}


@dataclass
class Fld:
    key: str
    label: str
    placeholder: str = ""
    default: str = ""
    multiline: bool = False  # a TextArea, for pasted HOSTKEY lines


@dataclass
class Plan:
    text: str
    confirmation: str | None  # None: read-only, runs without a typed line
    run: Callable[[str, str | None], str]
    blocked: bool = False
    clipboard: str = ""  # copied to the clipboard after a successful Run (public text only)


@dataclass
class Op:
    id: str
    label: str
    plan: Callable[[Any, dict[str, str]], Plan]
    fields: list[Fld] = field(default_factory=list)
    passphrase: str = "none"  # none | one | new


# ---- plan helpers -------------------------------------------------------


def _gated(backend: Any, payload: dict[str, Any], text: str, after: Callable[[str | None], str],
           check: Callable[[str | None], None] | None = None) -> Plan:
    def run(typed: str, passphrase: str | None) -> str:
        if check is not None:
            check(passphrase)  # inputs are checked before the approval is used
        approve(backend, payload, text, typed)
        return after(passphrase)

    return Plan(text, confirmation_for(payload), run)


def _change(backend: Any, plan: changeset.ChangePlan, note: str = "") -> Plan:
    text = plan.preview_text()
    if not plan.effective:
        return Plan(text, None, lambda _t, _p: "Nothing to change.", blocked=True)
    payload = plan.payload()

    def after(_pp: str | None) -> str:
        result = changeset.apply_plan(backend.paths.root, plan, payload)
        return f"Applied {result['files']} file(s). Undo: Mesh > Changes and undo, change {result['id']}.{note}"

    return _gated(backend, payload, text, after)


def _readonly(text: str, run: Callable[[], str]) -> Plan:
    return Plan(text + "\nRead only: nothing changes. Press Run.", None, lambda _t, _p: run())


def _need(values: dict[str, str], *keys: str) -> None:
    for key in keys:
        if not values.get(key):
            raise ValidationError(f"{key.replace('_', ' ')} is required")


def _csv(text: str) -> list[str]:
    return [part.strip() for part in text.split(",") if part.strip()]


def _yes(text: str) -> bool:
    return text.strip().lower() in {"y", "yes", "on", "true", "1"}


def _job_line(job: dict[str, Any]) -> str:
    return f"Job {job['id']}: {job['status']}. {job.get('error_message') or ''}".strip()


def _host() -> str:
    return socket.gethostname().split(".")[0].lower() or "mac"


# ---- Mesh ---------------------------------------------------------------


def mesh_overview(backend: Any) -> str:
    mesh = fleet.load_mesh(backend.paths.root)
    lines = [f"This Mac: {mesh.get('this') or 'not seeded (action: Seed)'}", "Members:"]
    for name, entry in mesh["devices"].items():
        try:
            device = backend.inventory.get_device(entry["device_id"])
            pins = ", ".join(f"{e['host']} {e['hostkey_status']}" for e in device["endpoints"])
        except SSHushError:
            pins = "device missing from inventory"
        lines.append(f"  {name:11} {entry['role']:15} {pins}")
    if not mesh["devices"]:
        lines.append("  (none yet)")
    missing = meshplan.missing_purposes(backend)
    lines.append("Keys: " + ("mesh-admin, mesh-sync, mesh-tasks present" if not missing else "missing " + ", ".join(missing)))
    for purpose in meshplan.PURPOSES:
        key = meshplan.active_key(backend, purpose)
        if key:
            lines.append(f"  {purpose:10} {key['fingerprint'][:24]}  has_passphrase={int(key['has_passphrase'])}")
    lines.append(f"Client fragment: {meshplan.fragment_path(backend)} (add the Include line yourself)")
    return "\n".join(lines)


def _seed(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "this")
    payload, text = fleet.seed_plan(backend, v["this"])
    return _gated(backend, payload, text, lambda _p: (fleet.apply_seed(backend, payload), "Seeded. Next: Network > "
                  "Discover interfaces to approve the LAN and Thunderbolt prefixes, then Create mesh keys.")[1])


def _unseed(backend: Any, _v: dict[str, str]) -> Plan:
    payload, text = fleet.unseed_plan(backend)
    def after(_p: str | None) -> str:
        fleet.apply_unseed(backend, payload)
        return "Unseeded."

    return _gated(backend, payload, text, after)


def _keys(backend: Any, v: dict[str, str]) -> Plan:
    this = fleet.require_this(fleet.load_mesh(backend.paths.root))
    missing = meshplan.missing_purposes(backend)
    if not missing:
        return Plan("mesh-admin, mesh-sync and mesh-tasks already exist. Existing keys are never replaced;"
                    " use Rekey a mesh key.", None, lambda _t, _p: "Nothing to change.", blocked=True)
    free = _yes(v.get("admin_free", ""))
    payload = {"action": "key.create", "purposes": missing, "this": this}
    text = "Create ed25519 keys in the SSHush state directory (0600):\n" + "".join(
        f"  {p}" + ("  (no passphrase: unattended, restricted on the remote side)" if p in meshplan.UNATTENDED
                    else "  (passphrase-free: No passphrase is yes)" if free
                    else "  (protected by the passphrase typed twice below)") + "\n"
        for p in missing) + "Undo: keys are never deleted; replace one with Rekey a mesh key.\n"

    def check(passphrase: str | None) -> None:
        # Every input is checked before the approval is used and the first key is created.
        if "mesh-admin" in missing and free == bool(passphrase):
            raise ValidationError("mesh-admin: type a passphrase twice, or set No passphrase to yes (not both)."
                                  " An empty passphrase alone is not taken as passphrase-free")

    def after(passphrase: str | None) -> str:
        out = []
        for purpose in missing:
            pp = passphrase if purpose == "mesh-admin" else None
            try:
                record = backend.generate_key(purpose, f"sshush-{this}-{purpose}", passphrase=pp, confirm_empty=not pp)
                out.append(f"created {purpose} {record['fingerprint']} passphrase={'yes' if record['has_passphrase'] else 'no'}")
            except SSHushError as exc:
                out.append(f"FAILED {purpose}: {exc.message}")
        return "\n".join(out) + "\nNext: Show this Mac's HOSTKEY line."

    return _gated(backend, payload, text, after, check)


def _ops_keys(backend: Any, v: dict[str, str]) -> Plan:
    """1.1.0: the TUI side of `sshush mesh ops-keys` (same preview and typed approval)."""
    this = fleet.require_this(fleet.load_mesh(backend.paths.root))
    create = meshplan.missing_ops_purposes(backend)
    if not create:
        return Plan("ops-read, ops-act and ops-models already exist. Existing keys are never replaced.", None,
                    lambda _t, _p: "Nothing to change.", blocked=True)
    payload = {"action": "key.create", "purposes": create, "this": this}
    text = meshplan.ops_keys_text(create)

    def after(_pp: str | None) -> str:
        out = []
        for purpose in create:
            try:
                record = backend.generate_key(purpose, f"sshush-{this}-{purpose}", passphrase=None, confirm_empty=True)
                out.append(f"created {purpose} {record['fingerprint']} passphrase=no")
            except SSHushError as exc:
                out.append(f"FAILED {purpose}: {exc.message}")
        return "\n".join(out)

    return _gated(backend, payload, text, after)


def _ops_act(backend: Any, v: dict[str, str]) -> Plan:
    """1.1.1: the TUI side of `sshush mesh ops-act` (same preview and typed approval)."""
    from sshush.mesh import opsact

    _need(v, "to", "command")
    payload, text, plan, _phrase, already = opsact.preview(
        backend, v["to"].lower(), v["command"].strip(), via=v.get("via") or "lan",
        bootstrap_key=v.get("bootstrap") or "",
    )
    if already:
        return Plan(text, None, lambda _t, _p: "Already set. Nothing to change.", blocked=True)

    def run(typed: str, passphrase: str | None) -> str:
        change_id = opsact.apply(backend, payload, text, plan, typed, passphrase=passphrase)
        return f"ops-act applied. Undo: sshush undo apply {change_id}"

    return Plan(text, confirmation_for(payload), run)


def _rekey(backend: Any, v: dict[str, str]) -> Plan:
    from sshush.mesh import rekey

    _need(v, "purpose")
    purpose = v["purpose"].lower()
    free = _yes(v.get("free", "")) or purpose in meshplan.UNATTENDED
    payload, text = rekey.rekey_preview(backend, purpose, no_passphrase=free)
    if not free:
        text += "  Type the new passphrase twice below.\n"

    def check(passphrase: str | None) -> None:
        if free == bool(passphrase):
            raise ValidationError("type the new passphrase twice, or set No passphrase to yes (not both)")

    def after(passphrase: str | None) -> str:
        row = rekey.apply_rekey(backend, payload, passphrase)
        return (f"{purpose}: new key {row['new_fingerprint']} passphrase={'yes' if row['new_has_passphrase'] else 'no'}."
                f" Undo: action Undo a rekey, {row['id']}. Then Write the client fragment, and re-install"
                " authorized_keys blocks where the old key was installed.")

    return _gated(backend, payload, text, after, check)


def _rekey_undo(backend: Any, v: dict[str, str]) -> Plan:
    from sshush.mesh import rekey

    _need(v, "rekey")
    payload, text = rekey.undo_preview(backend, v["rekey"])
    return _gated(backend, payload, text,
                  lambda _p: f"Undone {rekey.apply_undo(backend, payload)['id']}: the earlier key is active again.")


def _hostkey(backend: Any, _v: dict[str, str]) -> Plan:
    from sshush.keys import parse_public_key

    this = fleet.require_this(fleet.load_mesh(backend.paths.root))
    line = meshplan.local_host_key_line()
    hostkey = f"HOSTKEY {this} {line}"
    text = f"{hostkey}\n# fingerprint {parse_public_key(line).fingerprint}\nPaste this line on the other Macs."
    plan = _readonly(text + "\nRun also copies the HOSTKEY line to the clipboard.", lambda: text + "\nCopied to the clipboard.")
    plan.clipboard = hostkey
    return plan


def _pin(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "file")
    path = Path(v["file"]).expanduser()
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValidationError(f"cannot read {path}: {exc.strerror}") from exc
    payload, text, previews = meshplan.pin_plan(backend, meshplan.parse_hostkeys_file(raw, backend))
    if not previews:
        return Plan(text, None, lambda _t, _p: "Nothing to pin.", blocked=True)
    return _gated(backend, payload, text, lambda _p: "\n".join(meshplan.apply_pins(backend, previews)))


def _pin_paste(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "lines")
    payload, text, previews = meshplan.pin_plan(backend, meshplan.parse_hostkeys_file(v["lines"], backend))
    if not previews:
        return Plan(text, None, lambda _t, _p: "Nothing to pin.", blocked=True)
    return _gated(backend, payload, text, lambda _p: "\n".join(meshplan.apply_pins(backend, previews)))


def _show(backend: Any, v: dict[str, str]) -> Plan:
    extra = _csv(v.get("extra", "")) or None
    return _readonly("Members, pins, address verdicts and active keys (same as `sshush mesh show`).",
                     lambda: views.mesh_show(backend, extra))


def _rekey_list(backend: Any, _v: dict[str, str]) -> Plan:
    return _readonly("Earlier rekeys (same as `sshush mesh rekey --list`).", lambda: views.rekey_list(backend))


def _authkeys(mode: str) -> Callable[[Any, dict[str, str]], Plan]:
    def plan(backend: Any, v: dict[str, str]) -> Plan:
        _need(v, "to")
        boot = v.get("bootstrap", "") if mode == "install" else ""
        payload, text = meshplan.block_plan(backend, v["to"].lower(), mode=mode, bootstrap_key=boot,
                                            endpoint=v.get("via") or "lan")

        def after(passphrase: str | None) -> str:
            return _job_line(meshplan.run_block(backend, payload, passphrase=None if boot else passphrase))

        return _gated(backend, payload, text, after)

    return plan


def _include_note(backend: Any) -> str:
    line = views.include_line(backend)
    if views.include_present():
        return f"\n~/.ssh/config already has the Include line ({line}). SSHush never edits ~/.ssh/config."
    return (f"\nAdd this as the FIRST line of ~/.ssh/config yourself (SSHush never edits it):\n  {line}\n"
            "Runbook: Only you can do these, item 1.")


def _fragment(backend: Any, _v: dict[str, str]) -> Plan:
    plan = _change(backend, meshplan.fragment_plan(backend), _include_note(backend))
    plan.text += "\n" + ("~/.ssh/config already has this Include line." if views.include_present()
                         else "~/.ssh/config does not have the Include line yet; add it after Approve.")
    if plan.blocked:  # no change needed: still say what the Include line is
        plan.run = lambda _t, _p: "Nothing to change." + _include_note(backend)
    return plan


def _matrix(backend: Any, _v: dict[str, str]) -> Plan:
    payload, text, preview = meshplan.matrix_preview(backend)
    if payload is None:
        return Plan(text, None, lambda _t, _p: "Nothing to check.", blocked=True)
    return _gated(backend, payload, text,
                  lambda pp: _job_line(backend.run_directed_check(preview, preview.confirmation, pp)))


def _matrix_plan(backend: Any, _v: dict[str, str]) -> Plan:
    text = views.matrix_plan(backend)
    return _readonly(text, lambda: text)


def _fleet_show(backend: Any, _v: dict[str, str]) -> Plan:
    def run() -> str:
        try:
            return fleet.fleet_text(backend)
        except ValidationError as exc:
            return exc.message + "\n\nExample (placeholders):\n" + fleet.example_text()

    return _readonly("The fleet: your Macs, roles and addresses (same as `sshush mesh fleet`).", run)


def _fleet_install(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "file")
    return _change(backend, fleet.save_plan(backend, v["file"]))


def _fleet_save(backend: Any, _v: dict[str, str]) -> Plan:
    return _change(backend, fleet.save_plan(backend))


def _addresses(backend: Any, v: dict[str, str]) -> Plan:
    def run() -> str:
        rows = fleet.address_report(backend, _csv(v.get("extra", "")) or ["8.8.8.8", "100.100.1.1"])
        return "\n".join(f"  {label:24} {address:16} {verdict}" for label, address, verdict in rows)

    return _readonly("Address check: ALLOWED or DENIED for every mesh address (local policy only).", run)


MESH_OPS = [
    Op("fleet", "Show the fleet", _fleet_show),
    Op("fleet-install", "Install a fleet file", _fleet_install,
       [Fld("file", "Fleet file", "~/Downloads/fleet.json (start from examples/fleet.example.json)")]),
    Op("fleet-save", "Save this state's fleet to fleet.json", _fleet_save),
    Op("seed", "Seed the fleet", _seed, [Fld("this", "This Mac", "its name in the fleet file, e.g. host-a")]),
    Op("keys", "Create mesh keys", _keys, [Fld("admin_free", "No passphrase", "mesh-admin passphrase-free? yes/no", "no")],
       passphrase="new"),
    Op("ops-keys", "Create Ops Centre keys (optional)", _ops_keys),
    Op("ops-act", "Set the ops-act forced command", _ops_act,
       [Fld("to", "To Mac", "host-b"), Fld("command", "Command", "act-gate or act", "act-gate"),
        Fld("via", "Via", "lan or tb", "lan"), Fld("bootstrap", "Bootstrap key", "optional existing key for a first install")],
       passphrase="one"),
    Op("rekey", "Rekey a mesh key", _rekey, [Fld("purpose", "Purpose", "mesh-admin, mesh-sync or mesh-tasks", "mesh-admin"),
                                             Fld("free", "No passphrase", "yes/no", "no")], passphrase="new"),
    Op("rekey-undo", "Undo a rekey", _rekey_undo, [Fld("rekey", "Rekey id", "rk_...")]),
    Op("show", "Show members, pins, keys", _show, [Fld("extra", "Also check", "8.8.8.8, 100.100.1.1")]),
    Op("rekey-list", "List rekeys", _rekey_list),
    Op("hostkey", "Show and copy this Mac's HOSTKEY line", _hostkey),
    Op("pin-paste", "Pin host keys from pasted lines", _pin_paste,
       [Fld("lines", "HOSTKEY lines", "paste the HOSTKEY lines here", multiline=True)]),
    Op("pin", "Pin host keys from a file", _pin, [Fld("file", "HOSTKEY file", "~/.local/share/sshush/hostkeys.txt",
                                                       "~/.local/share/sshush/hostkeys.txt")]),
    Op("fragment", "Write the client fragment", _fragment),
    Op("auth-install", "Install authorized_keys block", _authkeys("install"),
       [Fld("to", "To Mac", "host-b"), Fld("via", "Via", "lan or tb", "lan"),
        Fld("bootstrap", "Bootstrap key", "~/.ssh/User-<Mac>-id_ed25519 (first install)")], passphrase="one"),
    Op("auth-remove", "Remove authorized_keys block", _authkeys("remove"),
       [Fld("to", "To Mac", "host-b"), Fld("via", "Via", "lan or tb", "lan")], passphrase="one"),
    Op("matrix", "Run the matrix from this Mac", _matrix, passphrase="one"),
    Op("matrix-plan", "Show the full matrix plan", _matrix_plan),
    Op("addresses", "Address check", _addresses, [Fld("extra", "Also check", "8.8.8.8, 100.100.1.1")]),
    Op("unseed", "Unseed (undo the seed)", _unseed),
]


# ---- Sync ---------------------------------------------------------------


def sync_overview(backend: Any) -> str:
    table = syncjobs.load_table(backend.paths.root)["assignments"]
    lines = ["Assignments:"] + [
        f"  {a['id']:12} {a['source']} -> {','.join(a['members'])}  {a['local_path']} -> {a['remote_path']}"
        f"  delete={'on' if a['delete'] else 'off'}" for a in table.values()] or []
    if not table:
        lines.append("  (none yet: action Add assignment)")
    lines.append("Recent runs:")
    folder = backend.paths.root / "sync-runs"
    runs = sorted(folder.glob("run-*.json"))[-6:] if folder.exists() else []
    import json

    for path in runs:
        run = json.loads(path.read_text(encoding="utf-8"))
        lines.append(f"  {run['run_id']}  {run['assignment']} -> {run['to']}  {run['status']}"
                     f"  +{len(run['created'])} ~{len(run['updated'])}{'  reverted' if run['reverted'] else ''}")
    if not runs:
        lines.append("  (none yet)")
    return "\n".join(lines)


def _assign(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "id", "source", "to", "local")
    item = {"id": v["id"], "label": "", "source": v["source"].lower(), "members": [m.lower() for m in _csv(v["to"])],
            "local_path": v["local"], "remote_path": v.get("remote") or v["local"], "excludes": _csv(v.get("excludes", "")),
            "delete": _yes(v.get("delete", "")), "schedule": {}}
    return _change(backend, syncjobs.assign_plan(backend, item))


def _unassign(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "id")
    return _change(backend, syncjobs.assign_plan(backend, None, remove=v["id"]))


def _sync_run(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "id", "to")
    to = v["to"].lower()
    preview = syncjobs.run_preview(backend, v["id"], to, passphrase=None)

    def run(typed: str, _pp: str | None) -> str:
        job = backend.run_foreground(preview, typed)
        record = syncjobs.record_run(backend, v["id"], to, preview, job)
        return _job_line(job) + f"\nUndo: action Revert a run, run {record['run_id']}."

    return Plan(preview.text, preview.confirmation if preview.executable else None, run, blocked=not preview.executable)


def _revert(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "run")
    payload, text = syncjobs.revert_preview(backend, v["run"])
    return _gated(backend, payload, text, lambda _p: _job_line(syncjobs.run_revert(backend, payload)))


SYNC_OPS = [
    Op("assign", "Add or change an assignment", _assign,
       [Fld("id", "Id", "projects"), Fld("source", "Source Mac", "host-a"), Fld("to", "Members", "host-b,host-c"),
        Fld("local", "Folder", "/Users/you/Projects"), Fld("remote", "Remote folder", "(same as Folder)"),
        Fld("excludes", "Excludes", "node_modules/, .venv/"), Fld("delete", "Mirror deletes", "no", "no")]),
    Op("run", "Run an assignment (preview)", _sync_run, [Fld("id", "Id", "projects"), Fld("to", "To Mac", "host-b")]),
    Op("revert", "Revert a run", _revert, [Fld("run", "Run id", "run-...")]),
    Op("unassign", "Remove an assignment", _unassign, [Fld("id", "Id", "projects")]),
    Op("list", "List assignments", lambda b, _v: _readonly("Same as `sshush sync list`.", lambda: views.sync_list(b))),
    Op("runs", "List runs", lambda b, _v: _readonly("Same as `sshush sync runs`.", lambda: views.sync_runs(b))),
]


# ---- Tasks --------------------------------------------------------------


def tasks_overview(backend: Any) -> str:
    rows = tasks.load_tasks(backend.paths.root)["tasks"]
    lines = [f"LaunchAgents in {tasks.agents_dir()} (label {tasks.LABEL_PREFIX}<id>), never run at load:"]
    for task in rows.values():
        sched = task["schedule"]
        when = f"every {sched['every_minutes']} min" if "every_minutes" in sched else f"daily {sched['hour']:02d}:{sched['minute']:02d}"
        extra = f" {task['args'].get('assignment')}->{task['args'].get('to')}" if task["args"] else ""
        lines.append(f"  {task['id']:16} {task['kind']:14} {when}{extra}  plist={'yes' if tasks.plist_path(task['id']).exists() else 'missing'}")
    if not rows:
        lines.append("  (none yet: action Add a task)")
    lines.append("Kinds: " + ", ".join(tasks.KINDS) + ". Runs show in Jobs.")
    return "\n".join(lines)


def _task_add(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "id", "kind", "when")
    when = v["when"].strip().lower()
    try:
        if ":" in when:
            hour, _, minute = when.partition(":")
            schedule = {"hour": int(hour), "minute": int(minute)}
        else:
            schedule = {"every_minutes": int(when.removeprefix("every").strip())}
    except ValueError as exc:
        raise ValidationError("When: minutes (e.g. 60) or a daily time HH:MM") from exc
    task = tasks.define(backend, v["id"], v["kind"], schedule, {"assignment": v.get("assignment", ""), "to": v.get("to", "").lower()})
    payload, text, plan = tasks.install_plan(backend, task)
    return _gated(backend, payload, text, lambda _p: f"Installed {tasks.label_for(task['id'])} (change "
                  f"{tasks.install(backend, payload, plan)['id']}). Undo: action Remove a task.")


def _task_remove(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "id")
    payload, text, plan = tasks.uninstall_plan(backend, v["id"])
    def after(_p: str | None) -> str:
        tasks.uninstall(backend, payload, plan)
        return f"Removed {v['id']}; launchd no longer has it."

    return _gated(backend, payload, text, after)


def _task_run(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "id")
    if v["id"] not in tasks.load_tasks(backend.paths.root)["tasks"]:
        raise ValidationError(f"no task {v['id']!r}")
    payload = {"action": "task.run_now", "task_id": v["id"]}
    text = f"Run task {v['id']} now, exactly as launchd would. It refuses if the task or its assignment changed."
    return _gated(backend, payload, text, lambda _p: _job_line(tasks.run_task(backend, v["id"])))


TASK_OPS = [
    Op("add", "Add a task", _task_add,
       [Fld("id", "Id", "projects-hourly"), Fld("kind", "Kind", " | ".join(tasks.KINDS)),
        Fld("when", "When", "60 (minutes) or 09:00"), Fld("assignment", "Assignment", "(sync only)"),
        Fld("to", "To Mac", "(sync only)")]),
    Op("run", "Run a task now", _task_run, [Fld("id", "Id", "projects-hourly")]),
    Op("remove", "Remove a task", _task_remove, [Fld("id", "Id", "projects-hourly")]),
    Op("list", "List tasks", lambda b, _v: _readonly("Same as `sshush tasks list`.", lambda: views.tasks_list(b))),
]


# ---- App config ---------------------------------------------------------


def config_overview(backend: Any) -> str:
    lines = ["Whitelisted app config (credentials are refused):"]
    for name, paths in appconfig.CATEGORIES.items():
        note = f"  [{UNCONFIRMED[name]}]" if name in UNCONFIRMED else ""
        lines.append(f"  {name:8} " + ", ".join(f"~/{p}" for p in paths) + note)
    lines.append(f"Export folder: {appconfig.export_dir(backend.paths.root)}")
    lines.append("Shell environment: restore-path 1.3.0 (check, dry run, apply with undo).")
    return "\n".join(lines)


def _only(v: dict[str, str]) -> list[str] | None:
    return _csv(v.get("only", "")) or None


def _export(backend: Any, v: dict[str, str]) -> Plan:
    def run() -> str:
        manifest = appconfig.export(backend, _only(v), this=fleet.load_mesh(backend.paths.root).get("this", ""))
        out = [f"  exported {i['category']:8} ~/{i['path']}" for i in manifest["files"]]
        out += [f"  refused  ~/{i['path']}: {i['why']}" for i in manifest["refused"]]
        return "\n".join(out) or "Nothing found to export."

    return Plan("Export writes a snapshot only inside the SSHush state directory; your files are only read.\nPress Run.",
                None, lambda _t, _p: run())


def _pull(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "source")
    remote = v.get("remote") or f"/Users/{fleet.fleet_user(backend)}/.local/share/sshush/config-export"
    preview = appconfig.pull_preview(backend, v["source"].lower(), remote)
    return Plan(preview.text, preview.confirmation if preview.executable else None,
                lambda typed, _p: _job_line(backend.run_foreground(preview, typed)), blocked=not preview.executable)


def _cdiff(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "source")
    folder = appconfig.snapshot_folder(backend, v["source"])
    return _readonly(f"Differences against {v['source']}:", lambda: appconfig.diff(folder, _only(v)))


def _capply(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "source")
    return _change(backend, appconfig.apply_plan_for(backend, appconfig.snapshot_folder(backend, v["source"]), _only(v)))


def _shell_check(backend: Any, v: dict[str, str]) -> Plan:
    on_mac = v.get("on", "").lower()
    if not on_mac:
        return _readonly("restore-path --check on this Mac.", lambda: shellenv.check_local()[1])
    payload, text = shellenv.remote_preview(backend, on_mac, "check")
    return _gated(backend, payload, text, lambda pp: shellenv.run_remote(backend, payload, passphrase=pp)[1])


def _shell_dry(backend: Any, v: dict[str, str]) -> Plan:
    on_mac = v.get("on", "").lower()
    if not on_mac:
        return _readonly("restore-path --dry-run on this Mac (nothing is written).", lambda: shellenv.dry_run_local()[1])
    payload, text = shellenv.remote_preview(backend, on_mac, "dry-run")
    return _gated(backend, payload, text, lambda pp: shellenv.run_remote(backend, payload, passphrase=pp)[1])


def _shell_apply(backend: Any, v: dict[str, str]) -> Plan:
    payload, text = shellenv.apply_preview(_yes(v.get("all_env", "")))

    def after(_pp: str | None) -> str:
        result = shellenv.apply_local(backend.paths.root, payload)
        return f"{result['output']}\n{result['changed']} file(s) changed. Undo: Mesh > Changes and undo, change {result['id']}."

    return _gated(backend, payload, text, after)


_ONLY = Fld("only", "Only", ", ".join(appconfig.CATEGORIES) + " (empty: all)")
CONFIG_OPS = [
    Op("export", "Export this Mac's config", _export, [_ONLY]),
    Op("pull", "Pull a snapshot from a Mac", _pull, [Fld("source", "From Mac", "host-a"), Fld("remote", "Remote folder", "(default)")]),
    Op("diff", "Diff a snapshot", _cdiff, [Fld("source", "From", "host-a, export, or a folder"), _ONLY]),
    Op("apply", "Apply a snapshot", _capply, [Fld("source", "From", "host-a, export, or a folder"), _ONLY]),
    Op("shell-check", "Shell environment check", _shell_check, [Fld("on", "On Mac", "(empty: this Mac)")], passphrase="one"),
    Op("shell-dry", "Shell environment dry run", _shell_dry, [Fld("on", "On Mac", "(empty: this Mac)")], passphrase="one"),
    Op("shell-apply", "Shell environment apply (this Mac)", _shell_apply, [Fld("all_env", "All env", "no", "no")]),
]


# ---- GitHub -------------------------------------------------------------


def github_overview(backend: Any) -> str:
    from sshush.keys import parse_public_key

    lines = ["GitHub SSH keys (state directory; GitHub host keys pinned). Register needs:",
             "  gh auth refresh -h github.com -s admin:public_key"]
    retired = meshplan.retired_keys(backend.paths.root)
    for label in github.labels(backend):
        for key in github.keys_for(backend, label):
            state = "retired" if key["id"] in retired else ("active" if github.active(backend, label) == key else "older")
            lines.append(f"  {label:8} {key['purpose']:12} {parse_public_key(str(key['public_text'])).fingerprint}  {state}")
    if len(lines) == 2:
        lines.append("  (no keys yet: action Create a key)")
    return "\n".join(lines)


def _gh_create(rotate: bool) -> Callable[[Any, dict[str, str]], Plan]:
    def plan(backend: Any, v: dict[str, str]) -> Plan:
        label = github.label_ok(v.get("label") or github.PRIMARY)
        if not rotate and github.active(backend, label) is not None:
            raise ValidationError(f"a GitHub key for {label} exists; use Rotate")
        purpose = github.next_purpose(backend, label)
        payload = {"action": "key.create", "purposes": [purpose]}
        text = (f"Create GitHub key {purpose} in the SSHush state directory (ed25519, 0600).\n"
                + ("The old key stays registered until you revoke it after Test.\n" if rotate else "")
                + "Passphrase below (leave both empty for none). Then: Register, Mesh > Write the client fragment, Test.\n")

        def after(pp: str | None) -> str:
            record = backend.generate_key(purpose, f"sshush-github-{label}@{_host()}", passphrase=pp, confirm_empty=not pp)
            return f"Created {purpose} {record['fingerprint']}. Next: Register."

        return _gated(backend, payload, text, after)

    return plan


def _gh_register(backend: Any, v: dict[str, str]) -> Plan:
    label = v.get("label") or github.PRIMARY
    payload, text = github.add_preview(backend, label, v.get("title") or f"SSHush {_host()} {label}")
    return _gated(backend, payload, text, lambda _p: github.run_add(backend, payload))


def _gh_revoke(backend: Any, v: dict[str, str]) -> Plan:
    payload, text = github.delete_preview(backend, v.get("label") or github.PRIMARY, v.get("fingerprint", ""))
    return _gated(backend, payload, text, lambda _p: github.run_delete(backend, payload))


def _gh_test(backend: Any, v: dict[str, str]) -> Plan:
    label = v.get("label") or github.PRIMARY

    def run() -> str:
        ok, line = github.test_login(backend, label)
        return ("PASS " if ok else "FAIL ") + line

    return _readonly(f"ssh -T git@github.com with the {label} key and the pinned GitHub host keys.", run)


_LABEL = Fld("label", "Label", github.PRIMARY, github.PRIMARY)
GITHUB_OPS = [
    Op("create", "Create a key", _gh_create(False), [_LABEL], passphrase="new"),
    Op("register", "Register on GitHub (gh)", _gh_register, [_LABEL, Fld("title", "Title", "(default)")]),
    Op("test", "Test git over SSH", _gh_test, [_LABEL]),
    Op("rotate", "Rotate (new key)", _gh_create(True), [_LABEL], passphrase="new"),
    Op("revoke", "Revoke on GitHub and retire", _gh_revoke, [_LABEL, Fld("fingerprint", "Fingerprint", "(older key)")]),
    Op("list", "List keys (and GitHub status)", lambda b, _v: _readonly("Same as `sshush github list`; asks gh, read only.",
                                                                     lambda: views.github_list(b))),
]


# ---- Changes ------------------------------------------------------------


def changes_overview(backend: Any) -> str:
    rows = changeset.list_changes(backend.paths.root)
    lines = ["SSHush 0.6 file changes (newest last):"]
    for row in rows[-10:]:
        state = "undone" if row.get("undone") else "active"
        lines.append(f"  {row['id']}  {state:6}  {row.get('kind', '')}: {row.get('title', '')}")
    if not rows:
        lines.append("  (none yet)")
    return "\n".join(lines)


def _undo(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "change")
    payload, text, conflicts = changeset.undo_preview(backend.paths.root, v["change"])
    if conflicts:
        return Plan(text, None, lambda _t, _p: "Blocked.", blocked=True)
    return _gated(backend, payload, text,
                  lambda _p: f"Undone: {changeset.apply_undo(backend.paths.root, v['change'])['restored']} file(s) restored.")


CHANGE_OPS = [Op("undo", "Undo a change", _undo, [Fld("change", "Change id", "chg_...")]),
              Op("list", "List all changes", lambda b, _v: _readonly("Same as `sshush undo list`.", lambda: views.undo_list(b)))]


# ---- Discover and policy (0.6.0rc5) -------------------------------------


def policy_overview(backend: Any) -> str:
    policy = backend.policy()
    lines = ["Approved prefixes (addresses outside them are DENIED):"]
    for e in policy.enabled:
        lines.append(f"  {e.interface:10} {e.cidr:20}" + ("  route-pinned" if getattr(e, "route_pinned", False) else ""))
    if not policy.enabled:
        lines.append("  (none yet: action Discover, then Approve a prefix)")
    return "\n".join(lines)


def _discover(backend: Any, _v: dict[str, str]) -> Plan:
    return _readonly("Numbered prefixes on this Mac (same as `sshush policy discover`).",
                     lambda: views.discover_table(backend.discover(), backend.policy()))


def _enable(backend: Any, v: dict[str, str]) -> Plan:
    import ipaddress

    found = backend.discover()
    if not found.get("ok"):
        raise ValidationError(f"discovery failed closed: {found.get('error')}")
    prefixes = found["prefixes"]
    if v.get("index"):
        if v.get("interface") or v.get("cidr"):
            raise ValidationError("give No. or Interface and CIDR, not both")
        if not v["index"].isdigit() or int(v["index"]) >= len(prefixes):
            raise ValidationError(f"No. must be 0 to {len(prefixes) - 1} (action Discover lists them)")
        item = prefixes[int(v["index"])]
        iface, network = item["interface"], item["cidr"]
    else:
        _need(v, "interface", "cidr")
        iface = v["interface"]
        try:
            network = str(ipaddress.ip_network(v["cidr"], strict=True))
        except ValueError as exc:
            raise ValidationError(f"not a CIDR prefix (host bits must be zero): {v['cidr']}") from exc
    exact = any(p["interface"] == iface and p["cidr"] == network for p in prefixes)
    if any(e.interface == iface and e.cidr == network for e in backend.policy().enabled):
        return Plan(f"{iface} {network} is already approved. Undo: action Revoke a prefix.", None,
                    lambda _t, _p: "Nothing to change.", blocked=True)
    confirmation = f"APPROVE {iface} {network}" if exact else f"APPROVE PINNED {iface} {network}"
    text = (f"Approve {iface} {network} in the local policy.\n" + (
        "  exact discovered prefix\n" if exact else
        "  ROUTE-PINNED range: an address is allowed only when the OS route for it\n"
        f"  (route -n get <ip>) uses {iface}; otherwise it stays DENIED.\n")
        + f"Undo: action Revoke a prefix ({iface} {network}).")

    def run(typed: str, _p: str | None) -> str:
        if v.get("index"):
            backend.enable_discovered(int(v["index"]), typed)
        else:
            backend.enable_interface(iface, network, typed)
        return f"Approved {iface} {network}. Next: action Check addresses. Undo: Revoke a prefix."

    return Plan(text, confirmation, run)


def _revoke(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "interface", "cidr")
    iface, cidr = v["interface"], v["cidr"]
    confirmation = f"APPROVE REVOKE {iface} {cidr}"
    if not any(e.interface == iface and e.cidr == cidr for e in backend.policy().enabled):
        raise ValidationError(f"{iface} {cidr} is not approved (see the list above)")
    return Plan(f"Revoke {iface} {cidr}: addresses in it become DENIED. Undo: approve it again.", confirmation,
                lambda typed, _p: (backend.revoke(iface, cidr, typed), f"Revoked {iface} {cidr}.")[1])


def _pcheck(backend: Any, v: dict[str, str]) -> Plan:
    _need(v, "addresses")
    return _readonly("ALLOWED or DENIED with the reason; no packets are sent (same as `sshush policy check`).",
                     lambda: views.policy_check(backend, _csv(v["addresses"].replace(" ", ","))))


def _pshow(backend: Any, _v: dict[str, str]) -> Plan:
    import json

    return _readonly("The policy file (same as `sshush policy show`).",
                     lambda: json.dumps(backend.policy().as_dict(), indent=2))


POLICY_OPS = [
    Op("discover", "Discover (numbered prefixes)", _discover),
    Op("enable", "Approve a prefix (exact or pinned)", _enable,
       [Fld("index", "No.", "from Discover, or leave empty"), Fld("interface", "Interface", "bridge0"),
        Fld("cidr", "CIDR", "169.254.77.0/24")]),
    Op("check", "Check addresses", _pcheck, [Fld("addresses", "Addresses", "169.254.77.3, 1.1.1.1")]),
    Op("revoke", "Revoke a prefix", _revoke, [Fld("interface", "Interface", "bridge0"), Fld("cidr", "CIDR", "169.254.77.0/24")]),
    Op("show", "Show the policy file", _pshow),
]


# ---- CLI parity (tested: every 0.6 CLI command has a TUI action) --------
# "command path" -> (screen class, op id). Flag modes that are separate actions
# in the TUI are listed with the flag.
PARITY: dict[str, tuple[str, str]] = {
    "mesh fleet": ("MeshScreen", "fleet"), "mesh fleet --example": ("MeshScreen", "fleet"),
    "mesh fleet --install": ("MeshScreen", "fleet-install"), "mesh fleet --save-state": ("MeshScreen", "fleet-save"),
    "mesh seed": ("MeshScreen", "seed"), "mesh unseed": ("MeshScreen", "unseed"),
    "mesh show": ("MeshScreen", "show"), "mesh keys": ("MeshScreen", "keys"),
    "mesh ops-keys": ("MeshScreen", "ops-keys"),
    "mesh ops-act": ("MeshScreen", "ops-act"),
    "mesh rekey": ("MeshScreen", "rekey"), "mesh rekey --undo": ("MeshScreen", "rekey-undo"),
    "mesh rekey --list": ("MeshScreen", "rekey-list"), "mesh hostkey": ("MeshScreen", "hostkey"),
    "mesh pin": ("MeshScreen", "pin-paste"), "mesh pin --hostkeys": ("MeshScreen", "pin"),
    "mesh config": ("MeshScreen", "fragment"),
    "mesh authkeys install": ("MeshScreen", "auth-install"), "mesh authkeys remove": ("MeshScreen", "auth-remove"),
    "mesh authkeys": ("MeshScreen", "auth-install"),
    "mesh matrix": ("MeshScreen", "matrix"), "mesh matrix --plan": ("MeshScreen", "matrix-plan"),
    "undo list": ("ChangesScreen", "list"), "undo apply": ("ChangesScreen", "undo"),
    "shellenv check": ("ConfigScreen", "shell-check"), "shellenv dry-run": ("ConfigScreen", "shell-dry"),
    "shellenv apply": ("ConfigScreen", "shell-apply"),
    "sync assign": ("SyncScreen", "assign"), "sync unassign": ("SyncScreen", "unassign"),
    "sync list": ("SyncScreen", "list"), "sync run": ("SyncScreen", "run"), "sync runs": ("SyncScreen", "runs"),
    "sync revert": ("SyncScreen", "revert"),
    "tasks add": ("TasksScreen", "add"), "tasks list": ("TasksScreen", "list"),
    "tasks uninstall": ("TasksScreen", "remove"), "tasks run": ("TasksScreen", "run"),
    "config export": ("ConfigScreen", "export"), "config pull": ("ConfigScreen", "pull"),
    "config diff": ("ConfigScreen", "diff"), "config apply": ("ConfigScreen", "apply"),
    "github create": ("GitHubScreen", "create"), "github rotate": ("GitHubScreen", "rotate"),
    "github list": ("GitHubScreen", "list"), "github register": ("GitHubScreen", "register"),
    "github revoke": ("GitHubScreen", "revoke"), "github test": ("GitHubScreen", "test"),
    "policy discover": ("PolicyScreen", "discover"), "policy enable": ("PolicyScreen", "enable"),
    "policy check": ("PolicyScreen", "check"), "policy disable": ("PolicyScreen", "revoke"),
    "policy show": ("PolicyScreen", "show"),
}

SCREEN_OPS: dict[str, list[Op]] = {}  # filled below the screen classes


# ---- the screen ---------------------------------------------------------


class ToolScreen(SSHushModal):
    """One 0.6 tool: overview, action picker, fields, preview, typed approval."""

    TITLE_TEXT = ""
    DEFAULT_CSS = """
    ToolScreen #t06-dialog { height: 92%; max-height: 92%; }
    ToolScreen #t06-scroll { height: 1fr; max-height: 100%; min-height: 3; }
    ToolScreen #t06-fields { height: auto; }
    ToolScreen #t06-overview, ToolScreen #t06-preview { height: auto; width: 100%; }
    ToolScreen #t06-status { height: auto; max-height: 3; width: 100%; color: $label-warning; }
    ToolScreen .t06-multi { height: 6; width: 1fr; }
    ToolScreen .row.labelled.t06-field { height: auto; }
    """

    def __init__(self, backend: Any, ops: list[Op], overview: Callable[[Any], str]) -> None:
        super().__init__()
        self._backend = backend
        self._ops = {op.id: op for op in ops}
        self._overview_fn = overview
        self._op = ops[0]
        self._plan: Plan | None = None
        self._busy = False

    def compose(self) -> ComposeResult:
        with Vertical(classes="dialog tall", id="t06-dialog"):
            yield Label(self.TITLE_TEXT, classes="dlg-title")
            # Everything but the title, status and buttons scrolls, so the way
            # forward (Preview/Approve) and back (Back) is always on screen.
            with VerticalScroll(id="t06-scroll"):
                yield Static("Pick an action, Preview, type the APPROVE line, Approve. Back or Esc returns.",
                             classes="hint")
                yield Static("", id="t06-overview", markup=False)
                with Horizontal(classes="row labelled"):
                    yield Label("Action", classes="field-label")
                    yield Select([(op.label, op.id) for op in self._ops.values()], value=self._op.id,
                                 allow_blank=False, id="t06-op")
                with Vertical(id="t06-fields"):
                    for op in self._ops.values():
                        for fld in op.fields:
                            with Horizontal(classes=f"row labelled t06-field op-{op.id}"):
                                yield Label(fld.label, classes="field-label")
                                if fld.multiline:
                                    yield TextArea(fld.default, id=f"t06-f-{op.id}-{fld.key}", classes="t06-multi",
                                                   soft_wrap=False, show_line_numbers=False)
                                else:
                                    yield Input(value=fld.default, placeholder=fld.placeholder,
                                                id=f"t06-f-{op.id}-{fld.key}")
                yield Static("", id="t06-preview", markup=False)
                with Horizontal(classes="row labelled", id="t06-confirm-row"):
                    yield Label("Approval", classes="field-label")
                    yield Input(placeholder="type the APPROVE line from the preview", id="t06-confirm")
                with Horizontal(classes="row labelled", id="t06-pass-row"):
                    yield Label("Passphrase", classes="field-label")
                    yield Input(password=True, placeholder="key passphrase", id="t06-pass")
                    yield Input(password=True, placeholder="again", id="t06-pass2")
            yield Static("", id="t06-status", markup=False)
            with Horizontal(classes="buttons"):
                yield Button("Preview", id="t06-preview-btn", variant="primary")
                yield Button("Approve", id="t06-approve", variant="warning", disabled=True)
                yield Button("Back", id="t06-back")

    def on_mount(self) -> None:
        super().on_mount()
        self._show_op()
        self._refresh_overview()
        self.query_one("#t06-op", Select).focus()

    # ---- state -------------------------------------------------------
    def _refresh_overview(self) -> None:
        try:
            text = self._overview_fn(self._backend)
        except SSHushError as exc:
            text = f"{exc.code}: {exc.message}"
        except Exception as exc:  # the overview must never block the screen
            text = f"Could not read the state: {type(exc).__name__}: {exc}"
        self.query_one("#t06-overview", Static).update(text)

    def _show_op(self) -> None:
        for row in self.query(".t06-field"):
            row.display = row.has_class(f"op-{self._op.id}")
        self.query_one("#t06-pass-row").display = self._op.passphrase != "none"
        self.query_one("#t06-pass2").display = self._op.passphrase == "new"
        self._drop_plan("")

    def _drop_plan(self, status: str) -> None:
        self._plan = None
        self.query_one("#t06-approve", Button).disabled = True
        self.query_one("#t06-approve", Button).label = "Approve"
        self.query_one("#t06-preview", Static).update("")
        self.query_one("#t06-status", Static).update(status)

    def _values(self) -> dict[str, str]:
        out = {}
        for fld in self._op.fields:
            widget = self.query_one(f"#t06-f-{self._op.id}-{fld.key}")
            out[fld.key] = (widget.text if isinstance(widget, TextArea) else widget.value).strip()  # type: ignore[attr-defined]
        return out

    def _status(self, text: str) -> None:
        self.query_one("#t06-status", Static).update(text)

    # ---- events ------------------------------------------------------
    @on(Select.Changed, "#t06-op")
    def _op_changed(self, event: Select.Changed) -> None:
        if isinstance(event.value, str) and event.value in self._ops and event.value != self._op.id:
            self._op = self._ops[event.value]
            self._show_op()

    @on(Input.Changed)
    def _field_changed(self, event: Input.Changed) -> None:
        if event.input.id and event.input.id.startswith("t06-f-") and self._plan is not None:
            self._drop_plan("A field changed, so the preview was dropped. Press Preview again.")

    @on(TextArea.Changed)
    def _area_changed(self, event: TextArea.Changed) -> None:
        if self._plan is not None:
            self._drop_plan("A field changed, so the preview was dropped. Press Preview again.")

    @on(Input.Submitted)
    def _submitted(self, event: Input.Submitted) -> None:
        if event.input.id in {"t06-confirm", "t06-pass", "t06-pass2"}:
            self._approve()
        else:
            self._preview()

    @on(Button.Pressed)
    def _pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "t06-back":
            self.dismiss(None)
        elif event.button.id == "t06-preview-btn":
            self._preview()
        elif event.button.id == "t06-approve":
            self._approve()

    def _preview(self) -> None:
        if self._busy:
            return
        try:
            plan = self._op.plan(self._backend, self._values())
        except SSHushError as exc:
            self._drop_plan(f"{exc.code}: {exc.message}. Nothing changed; fix the field and press Preview.")
            return
        except OSError as exc:
            self._drop_plan(f"{exc.strerror or exc}. Nothing changed.")
            return
        self._plan = plan
        approve_btn = self.query_one("#t06-approve", Button)
        approve_btn.label = "Run" if plan.confirmation is None else "Approve"
        approve_btn.disabled = plan.blocked
        tail = ("\nNothing can be approved; Back returns." if plan.blocked else
                "" if plan.confirmation is None else f"\nType exactly: {plan.confirmation}")
        self.query_one("#t06-preview", Static).update(plan.text.rstrip() + tail)
        self._status("Blocked: see the preview." if plan.blocked else
                     "Press Run." if plan.confirmation is None else "Type the approval line, then Approve.")
        target = "#t06-confirm" if plan.confirmation and not plan.blocked else "#t06-approve" if not plan.blocked else "#t06-back"
        self.query_one(target).focus()
        self.query_one("#t06-preview", Static).scroll_visible(animate=False)
        if target == "#t06-confirm":
            self.query_one("#t06-confirm").scroll_visible(animate=False)

    def _approve(self) -> None:
        plan = self._plan
        if plan is None or plan.blocked or self._busy:
            self._status("Press Preview first." if plan is None else "Blocked: nothing to approve.")
            return
        typed = self.query_one("#t06-confirm", Input).value.strip()
        if plan.confirmation is not None and typed != plan.confirmation:
            self._status(f"The approval line does not match. Type exactly: {plan.confirmation}")
            self.query_one("#t06-confirm").focus()
            return
        pp = self.query_one("#t06-pass", Input).value
        if self._op.passphrase == "new" and pp != self.query_one("#t06-pass2", Input).value:
            self._status("The two passphrases differ. Nothing changed.")
            return
        self._busy = True
        self.query_one("#t06-approve", Button).disabled = True
        self._status("Working.")
        self.run_worker(self._finish(plan, typed, pp or None), exclusive=True)

    async def _finish(self, plan: Plan, typed: str, passphrase: str | None) -> None:
        try:
            result = await asyncio.to_thread(plan.run, typed, passphrase)
        except SSHushError as exc:
            self._status(f"{exc.code}: {exc.message}. Fields are kept; fix and Preview again.")
            self._plan = None
            return
        except Exception as exc:
            self._status(f"Failed: {type(exc).__name__}: {exc}. Fields are kept; Preview again.")
            self._plan = None
            return
        finally:
            passphrase = None
            self._busy = False
            for pid in ("#t06-pass", "#t06-pass2"):
                self.query_one(pid, Input).value = ""
        self._plan = None
        self.query_one("#t06-confirm", Input).value = ""
        self.query_one("#t06-approve", Button).label = "Approve"
        self.query_one("#t06-preview", Static).update(result)
        self._status("Done. Pick another action, or Back.")
        if plan.clipboard:
            copy_to_clipboard(self.app, plan.clipboard)
        self._refresh_overview()
        self.query_one("#t06-op", Select).focus()


class MeshScreen(ToolScreen):
    TITLE_TEXT = "Mesh: fleet, roles, keys, pins, authorized_keys, matrix"

    def __init__(self, backend: Any) -> None:
        super().__init__(backend, MESH_OPS, mesh_overview)


class SyncScreen(ToolScreen):
    TITLE_TEXT = "Sync assignments (rsync, Thunderbolt first)"

    def __init__(self, backend: Any) -> None:
        super().__init__(backend, SYNC_OPS, sync_overview)


class TasksScreen(ToolScreen):
    TITLE_TEXT = "Tasks (LaunchAgents)"

    def __init__(self, backend: Any) -> None:
        super().__init__(backend, TASK_OPS, tasks_overview)


class ConfigScreen(ToolScreen):
    TITLE_TEXT = "App config sync and shell environment"

    def __init__(self, backend: Any) -> None:
        super().__init__(backend, CONFIG_OPS, config_overview)


class GitHubScreen(ToolScreen):
    TITLE_TEXT = "GitHub SSH keys"

    def __init__(self, backend: Any) -> None:
        super().__init__(backend, GITHUB_OPS, github_overview)


class ChangesScreen(ToolScreen):
    TITLE_TEXT = "Changes and undo"

    def __init__(self, backend: Any) -> None:
        super().__init__(backend, CHANGE_OPS, changes_overview)


class PolicyScreen(ToolScreen):
    TITLE_TEXT = "Discover and policy: numbered prefixes, exact or pinned approval, check"

    def __init__(self, backend: Any) -> None:
        super().__init__(backend, POLICY_OPS, policy_overview)


SCREEN_OPS.update({"MeshScreen": MESH_OPS, "SyncScreen": SYNC_OPS, "TasksScreen": TASK_OPS, "ConfigScreen": CONFIG_OPS,
                   "GitHubScreen": GITHUB_OPS, "ChangesScreen": CHANGE_OPS, "PolicyScreen": POLICY_OPS})


def copy_public_text(text: str) -> bool:
    """Copy public text only: pbcopy on macOS first, else OSC 52 written to /dev/tty
    (never stdout). Returns True if either path worked."""
    import base64
    import shutil
    import subprocess

    tool = shutil.which("pbcopy")
    if tool:
        try:
            result = subprocess.run([tool], input=text.encode("utf-8"), timeout=5, check=False)
            if result.returncode == 0:
                return True
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        with open("/dev/tty", "w", encoding="ascii") as tty:
            payload = base64.b64encode(text.encode("utf-8")).decode("ascii")
            tty.write(f"]52;c;{payload}")
            tty.flush()
        return True
    except OSError:
        return False


def copy_to_clipboard(app: Any, text: str) -> None:
    """Copy public text (a HOSTKEY line): OSC 52 for terminals that support it,
    plus pbcopy on macOS, because Terminal.app ignores OSC 52."""
    try:
        app.copy_to_clipboard(text)
    except Exception:
        pass
    copy_public_text(text)
