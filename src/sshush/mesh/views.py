"""Read-only text views shared by the CLI and the TUI (0.6.0rc5).

Each function only reads state and returns the exact text the CLI prints, so
the TUI shows the same thing as `sshush ...` without a second implementation.
"""

from __future__ import annotations

import json
from typing import Any

from sshush.errors import SSHushError
from sshush.mesh import changeset, fleet, github, meshplan, syncjobs, tasks


def mesh_show(backend: Any, extra: list[str] | None = None) -> str:
    mesh = fleet.load_mesh(backend.paths.root)
    out = [f"This Mac: {mesh.get('this') or '(not seeded)'}"]
    for name, entry in mesh["devices"].items():
        device = backend.inventory.get_device(entry["device_id"])
        pins = ", ".join(f"{e['host']}={e['hostkey_status']}" for e in device["endpoints"])
        out.append(f"  {name:12} {entry['role']:15} {pins}")
    out.append("Addresses (Phase 0 check):")
    for label, address, verdict in fleet.address_report(backend, extra if extra is not None else ["8.8.8.8", "100.100.1.1"]):
        out.append(f"  {label:24} {address:16} {verdict}")
    missing = meshplan.missing_purposes(backend)
    out.append("Keys: " + ("all present" if not missing else "missing " + ", ".join(missing)))
    for purpose in meshplan.PURPOSES:
        key = meshplan.active_key(backend, purpose)
        if key:
            out.append(f"  {purpose:10} active {key['fingerprint']}  has_passphrase={int(key['has_passphrase'])}  {key['id']}")
    return "\n".join(out)


def rekey_list(backend: Any) -> str:
    from sshush.mesh import rekey

    rows = rekey.list_rekeys(backend)
    if not rows:
        return "No rekeys yet."
    return "\n".join(f"{row['id']}  {row['at']}  {row['purpose']:10} new {row['new_fingerprint']}"
                     f"  passphrase={'yes' if row['new_has_passphrase'] else 'no'}{'  undone' if row['undone'] else ''}"
                     for row in rows)


def matrix_plan(backend: Any) -> str:
    lines = [f"  {src:10} -> {dst:10} {path}" for src, dst, path in meshplan.matrix_pairs(backend)]
    lines.append("Receive-only and inventory-only members never initiate. Run `sshush mesh matrix` on each full Mac.")
    return "\n".join(lines)


def undo_list(backend: Any) -> str:
    rows = changeset.list_changes(backend.paths.root)
    if not rows:
        return "No SSHush 0.6 changes yet."
    return "\n".join(f"{row['id']}  {row.get('created_at', '')}  {'undone' if row.get('undone') else 'active':6}"
                     f"  {row.get('kind', '')}: {row.get('title', '')}" for row in rows)


def sync_list(backend: Any) -> str:
    table = syncjobs.load_table(backend.paths.root)["assignments"]
    if not table:
        return "No sync assignments. Add one with: sshush sync assign --id ... --source ... --to ... --local ..."
    return "\n".join(f"{item['id']:16} {item['source']} -> {','.join(item['members'])}  {item['local_path']} -> "
                     f"{item['remote_path']}  delete={'on' if item['delete'] else 'off'}  excludes={item['excludes']}"
                     for item in table.values())


def sync_runs(backend: Any) -> str:
    folder = backend.paths.root / "sync-runs"
    rows = sorted(folder.glob("run-*.json")) if folder.exists() else []
    if not rows:
        return "No sync runs yet."
    out = []
    for path in rows:
        run = json.loads(path.read_text())
        out.append(f"{run['run_id']}  {run['at']}  {run['assignment']} -> {run['to']}  {run['status']}"
                   f"  created={len(run['created'])} updated={len(run['updated'])}{'  reverted' if run['reverted'] else ''}")
    return "\n".join(out)


def tasks_list(backend: Any) -> str:
    rows = tasks.load_tasks(backend.paths.root)["tasks"]
    if not rows:
        return "No tasks. Add one with: sshush tasks add <id> --kind matrix --at 03:30"
    return "\n".join(f"{task['id']:16} {task['kind']:15} {task['schedule']} {task['args'] or ''}"
                     f"  plist={tasks.plist_path(task['id']).exists()}" for task in rows.values())


def github_list(backend: Any) -> str:
    from sshush.keys import parse_public_key

    labels = github.labels(backend)
    if not labels:
        return "No GitHub keys. Create one: sshush github create"
    out = []
    retired = meshplan.retired_keys(backend.paths.root)
    try:
        remote = github.remote_keys()
    except SSHushError as exc:
        remote = None
        out.append(f"(GitHub status unknown: {exc.message})")
    for label in labels:
        for key in github.keys_for(backend, label):
            fp = parse_public_key(str(key["public_text"])).fingerprint
            on_gh = "?" if remote is None else ("registered" if github.remote_id_for(key, remote) else "not on GitHub")
            state = "retired" if key["id"] in retired else ("active" if github.active(backend, label) == key else "older")
            out.append(f"  {label:8} {key['purpose']:14} {fp}  {state:7} {on_gh}")
    return "\n".join(out)


def discover_table(found: dict[str, Any], policy: Any) -> str:
    if not found.get("ok"):
        return f"Discovery failed closed: {found.get('error')}"
    approved = {(e.interface, e.cidr) for e in policy.enabled}
    lines = [f"Source: {found['source']}. Index is 0-based; use it with `sshush policy enable --index N`.",
             f"{'index':>5}  {'interface':10} {'cidr':26} {'address':28} state"]
    for item in found["prefixes"]:
        state = "APPROVED" if (item["interface"], item["cidr"]) in approved else ("link-local" if item["link_local"] else "")
        lines.append(f"{item['index']:>5}  {item['interface']:10} {item['cidr']:26} {item['address']:28} {state}".rstrip())
    lines.append("Approve one:      sshush policy enable --index N --confirm \"APPROVE <interface> <cidr>\"")
    lines.append("  or by name:     sshush policy enable --interface <interface> --cidr <cidr> --confirm \"APPROVE <interface> <cidr>\"")
    lines.append("Narrower range:   sshush policy enable --interface bridge0 --cidr 169.254.77.0/24 "
                 "--confirm \"APPROVE PINNED bridge0 169.254.77.0/24\"")
    lines.append("  (route-pinned: allowed only when `route -n get <ip>` uses that interface)")
    for entry in [e for e in policy.enabled if getattr(e, "route_pinned", False)]:
        lines.append(f"Route-pinned approval: {entry.interface} {entry.cidr}")
    return "\n".join(lines)


def policy_check(backend: Any, addresses: list[str]) -> str:
    from sshush import policy as pol

    policy_now = backend.policy()
    out = []
    for address in addresses:
        decision = pol.evaluate_with_host(address, policy_now)
        out.append(f"{address}: {'ALLOWED' if decision.allowed else 'DENIED'} ({decision.reason})")
    return "\n".join(out)


def include_line(backend: Any) -> str:
    from sshush.ssh import quote_config_token

    return f"Include {quote_config_token(str(meshplan.fragment_path(backend)))}"


def include_present() -> bool:
    """Read-only: does ~/.ssh/config already have an Include for the SSHush fragment?"""
    from pathlib import Path

    try:
        text = (Path.home() / ".ssh" / "config").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return any(line.strip().lower().startswith("include") and "sshush/ssh_config.d/sshush.conf" in line
               for line in text.splitlines())
