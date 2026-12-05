"""Phase 0: the fleet (your Macs), their roles, and address checks.

The fleet comes from a user-editable file, ``<state>/fleet.json``; start from
``examples/fleet.example.json`` (`sshush mesh fleet --example`). Nothing about
any real network is built into SSHush.

Roles (decisions S-3 and S-4):
  full            connect to and accept from the mesh.
  receive-only    accepts SSH from the full members, never connects out,
                  never gets a client config, never a sync source.
  inventory-only  listed, left out of the matrix, keys and sync.
Tailscale (100.64.0.0/10) is deferred and is never an approved prefix here.

Migration (0.6.0): a state seeded by an earlier 0.6 release has no fleet.json.
Its fleet is then read, unchanged, from mesh.json and the inventory (names,
roles, display names, LAN/Thunderbolt endpoints, SSH user). Nothing is written
until you choose `sshush mesh fleet --save-state`.
"""

from __future__ import annotations

import ipaddress
import json
import re
from pathlib import Path
from typing import Any

from sshush.errors import SSHushError, ValidationError
from sshush.mesh.common import digest, read_json, write_json
from sshush.validate import username

FULL = "full"
RECEIVE_ONLY = "receive-only"
INVENTORY_ONLY = "inventory-only"
ROLES = (FULL, RECEIVE_ONLY, INVENTORY_ONLY)
PORT = 22
DEFERRED_PREFIX = "100.64.0.0/10"
_NAME = re.compile(r"[a-z][a-z0-9-]{0,31}")
EXAMPLE_PATH = Path(__file__).resolve().parents[1] / "data" / "fleet.example.json"


def fleet_path(root: Path) -> Path:
    return root / "fleet.json"


def example_text() -> str:
    return EXAMPLE_PATH.read_text(encoding="utf-8")


def validate_fleet(data: Any) -> dict[str, Any]:
    """Check a fleet file and return it normalised. Raises ValidationError."""
    if not isinstance(data, dict) or not isinstance(data.get("members"), list):
        raise ValidationError("fleet file: expected an object with a members list")
    user = username(str(data.get("user") or ""))
    members, names, displays = [], set(), set()
    for raw in data["members"]:
        if not isinstance(raw, dict):
            raise ValidationError("fleet file: each member is an object")
        name = str(raw.get("name", "")).lower()
        if not _NAME.fullmatch(name):
            raise ValidationError(f"fleet member name {name!r}: lowercase letters, digits and dashes")
        display = str(raw.get("display") or name)
        if not (0 < len(display) <= 40) or any(c in display for c in "\n\r\t"):
            raise ValidationError(f"fleet member {name}: display name of 1-40 characters")
        role = str(raw.get("role", ""))
        if role not in ROLES:
            raise ValidationError(f"fleet member {name}: role is one of " + ", ".join(ROLES))
        addrs: dict[str, str | None] = {}
        for key in ("lan", "tb"):
            value = raw.get(key)
            if value in (None, ""):
                if key == "lan":
                    raise ValidationError(f"fleet member {name}: lan address is required")
                addrs[key] = None
                continue
            try:
                addrs[key] = str(ipaddress.ip_address(str(value)))
            except ValueError as exc:
                raise ValidationError(f"fleet member {name}: {key} is not an IP address: {value}") from exc
        if name in names or display.lower() in displays:
            raise ValidationError(f"fleet member {name} is listed twice")
        names.add(name)
        displays.add(display.lower())
        members.append({"name": name, "display": display, "role": role, **addrs})
    if not any(m["role"] == FULL for m in members):
        raise ValidationError("fleet file: at least one member must be full")
    prefixes = [str(p) for p in data.get("approve", []) if isinstance(p, str)][:8]
    return {"version": 1, "user": user, "members": members, "approve": prefixes}


def _from_state(backend: Any) -> dict[str, Any] | None:
    """Rebuild the fleet of a state seeded before fleet.json existed (no writes)."""
    mesh = load_mesh(backend.paths.root)
    if not mesh.get("devices"):
        return None
    members, user = [], ""
    for name, entry in mesh["devices"].items():
        try:
            device = backend.inventory.get_device(entry["device_id"])
        except SSHushError:
            continue
        hosts = {e["id"]: e["host"] for e in device["endpoints"]}
        user = user or str(device.get("ssh_username") or "")
        members.append({"name": name, "display": device["display_name"], "role": entry["role"],
                        "lan": hosts.get(entry.get("lan_endpoint_id", ""), ""),
                        "tb": hosts.get(entry.get("tb_endpoint_id", "")) or None})
    if not members:
        return None
    return {"version": 1, "user": user, "members": members, "approve": []}


def _fallback() -> dict[str, Any] | None:
    """No built-in fleet. (The test suite points this at the placeholder example.)"""
    return None


def load_fleet(backend: Any) -> dict[str, Any]:
    """The fleet: fleet.json, else the fleet an earlier seed recorded in state."""
    path = fleet_path(backend.paths.root)
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValidationError(f"{path}: not valid JSON ({exc}); it was left untouched") from exc
        return {**validate_fleet(data), "source": str(path)}
    derived = _from_state(backend)
    if derived is not None:
        return {**derived, "source": "state (mesh.json and inventory; no fleet.json yet)"}
    fallback = _fallback()
    if fallback is not None:
        return {**validate_fleet(fallback), "source": "fallback"}
    raise ValidationError(f"no fleet yet: copy the example to {path} and edit it "
                          f"(`sshush mesh fleet --example > {path}`), then preview again")


def fleet_members(backend: Any) -> list[dict[str, Any]]:
    return list(load_fleet(backend)["members"])


def fleet_entry(backend: Any, name: str) -> dict[str, Any]:
    members = fleet_members(backend)
    for item in members:
        if item["name"] == name.lower():
            return dict(item)
    raise ValidationError(f"unknown mesh member {name!r}; use one of: " + ", ".join(i["name"] for i in members))


def fleet_user(backend: Any) -> str:
    return str(load_fleet(backend)["user"])


def approved_prefixes(backend: Any) -> list[str]:
    try:
        listed = load_fleet(backend).get("approve") or []
    except ValidationError:
        listed = []
    return list(listed) or ["your LAN prefix (Wi-Fi or Ethernet)",
                            "bridge0 169.254.0.0/16 (Thunderbolt Bridge, as macOS reports it)",
                            "a route-pinned bridge0 range for the Thunderbolt addresses"]


def fleet_text(backend: Any) -> str:
    fl = load_fleet(backend)
    lines = [f"Fleet from {fl['source']}", f"  SSH user: {fl['user']}"]
    for m in fl["members"]:
        lines.append(f"  {m['name']:14} {m['display']:14} {m['role']:15} lan {m['lan']}" + (f"  tb {m['tb']}" if m["tb"] else ""))
    return "\n".join(lines)


def save_plan(backend: Any, source: str = "") -> Any:
    """Change plan that writes <state>/fleet.json: from a file you edited, or from the state."""
    from sshush.mesh.changeset import ChangePlan, FileChange

    if source:
        try:
            data = json.loads(Path(source).expanduser().read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ValidationError(f"cannot read {source}: {exc}") from exc
        clean = validate_fleet(data)
        title = f"Install the fleet file from {source}"
    else:
        derived = _from_state(backend)
        if derived is None:
            raise ValidationError("this state has no seeded mesh to save; install a fleet file instead")
        clean = validate_fleet(derived)
        title = "Save this state's fleet to fleet.json (same members, roles and addresses)"
    text = json.dumps(clean, indent=2) + "\n"
    return ChangePlan(kind="mesh.fleet", title=title,
                      changes=[FileChange(fleet_path(backend.paths.root), text.encode(), 0o600)],
                      notes=["Only the fleet file changes; inventory, keys, pins and mesh.json are untouched."],
                      allow_state_root=backend.paths.root)


def mesh_path(root: Path) -> Path:
    return root / "mesh.json"


def load_mesh(root: Path) -> dict[str, Any]:
    data = read_json(mesh_path(root), {"version": 1, "this": "", "devices": {}})
    if not isinstance(data, dict) or "devices" not in data:
        raise SSHushError("state_corrupt", "mesh.json has an unexpected shape; it was left untouched")
    return data


def _endpoints(item: dict[str, Any]) -> list[dict[str, Any]]:
    eps = [{"host": item["lan"], "port": PORT, "family_preference": "ipv4", "interface_preference": ""}]
    if item["tb"]:
        # Thunderbolt first for sync, LAN as the fallback; order is kept per device.
        eps.insert(0, {"host": item["tb"], "port": PORT, "family_preference": "ipv4", "interface_preference": ""})
    return eps


def seed_plan(backend: Any, this: str) -> tuple[dict[str, Any], str]:
    this = fleet_entry(backend, this)["name"]
    existing = {d["display_name"].lower(): d for d in backend.inventory.list_devices()}
    mesh = load_mesh(backend.paths.root)
    if mesh.get("this") and mesh["this"] != this:
        raise ValidationError(f"this state already belongs to {mesh['this']}; run unseed first")
    steps = []
    local = next((d for d in existing.values() if d["origin"] == "local"), None)
    for item in fleet_members(backend):
        origin = "local" if item["name"] == this else "remote"
        found = existing.get(item["display"].lower())
        if found is not None:
            if found["origin"] != origin:
                raise ValidationError(
                    f"{item['display']} is already in inventory as {found['origin']}; edit or remove it first"
                )
            action = "adopt"
        else:
            if origin == "local" and local is not None:
                raise ValidationError(f"{local['display_name']} is already marked as this machine")
            action = "add"
        steps.append(
            {
                "name": item["name"],
                "display": item["display"],
                "role": item["role"],
                "origin": origin,
                "action": action,
                "endpoints": [f"{e['host']}:{e['port']}" for e in _endpoints(item)],
            }
        )
    body = {"this": this, "steps": steps}
    payload = {"action": "mesh.seed", "this": this, "steps": steps, "plan_sha256": digest(body)}
    lines = [f"Mesh inventory for this Mac: {this}", ""]
    for step in steps:
        lines.append(
            f"  {step['action']:5} {step['display']:12} {step['role']:15} {step['origin']:6} "
            + ", ".join(step["endpoints"])
        )
    lines += [
        "",
        "Writes inventory rows and mesh.json in the SSHush state directory only.",
        "No host is contacted. Undo: sshush mesh unseed (removes only the devices this seed added).",
        "Next: approve " + " and ".join(approved_prefixes(backend)) + " with `sshush policy discover/enable`.",
    ]
    return payload, "\n".join(lines) + "\n"


def apply_seed(backend: Any, payload: dict[str, Any]) -> dict[str, Any]:
    live, _ = seed_plan(backend, payload["this"])
    if live["plan_sha256"] != payload["plan_sha256"]:
        raise SSHushError("plan_drift", "inventory changed after the preview; preview again")
    mesh = load_mesh(backend.paths.root)
    mesh["this"] = payload["this"]
    existing = {d["display_name"].lower(): d for d in backend.inventory.list_devices()}
    for step in payload["steps"]:
        item = fleet_entry(backend, step["name"])
        if step["action"] == "add":
            record = backend.add_device(
                display=item["display"], origin_value=step["origin"], user=fleet_user(backend),
                endpoints=_endpoints(item), notes=f"sshush mesh {item['role']}",
            )
            seeded = True
        else:
            record = existing[item["display"].lower()]
            seeded = False
        eps = {e["host"]: e["id"] for e in record["endpoints"]}
        mesh["devices"][item["name"]] = {
            "device_id": record["id"],
            "role": item["role"],
            "seeded": seeded,
            "lan_endpoint_id": eps.get(item["lan"], ""),
            "tb_endpoint_id": eps.get(item["tb"], "") if item["tb"] else "",
        }
    write_json(mesh_path(backend.paths.root), mesh)
    backend.jobs.audit("mesh.seed", {"this": payload["this"], "plan": payload["plan_sha256"][:12]})
    return mesh


def unseed_plan(backend: Any) -> tuple[dict[str, Any], str]:
    mesh = load_mesh(backend.paths.root)
    remove = sorted(n for n, d in mesh["devices"].items() if d.get("seeded"))
    body = {"remove": remove, "this": mesh.get("this", "")}
    payload = {"action": "mesh.unseed", "remove": remove, "plan_sha256": digest(body)}
    text = "Undo the mesh seed\n" + "".join(f"  remove {n}\n" for n in remove)
    text += "Devices that existed before the seed stay. Keys and pins in other files are not deleted.\n"
    return payload, text


def apply_unseed(backend: Any, payload: dict[str, Any]) -> None:
    live, _ = unseed_plan(backend)
    if live["plan_sha256"] != payload["plan_sha256"]:
        raise SSHushError("plan_drift", "mesh.json changed after the preview")
    mesh = load_mesh(backend.paths.root)
    for name in payload["remove"]:
        entry = mesh["devices"].pop(name)
        device = backend.inventory.get_device(entry["device_id"])
        backend.remove_device(entry["device_id"], device["display_name"])
    if not mesh["devices"]:
        mesh["this"] = ""
    write_json(mesh_path(backend.paths.root), mesh)


def member(mesh: dict[str, Any], name: str) -> dict[str, Any]:
    entry = mesh["devices"].get(name)
    if entry is None:
        raise ValidationError(f"{name} is not in this mesh; run `sshush mesh seed --this <name>` first")
    found: dict[str, Any] = entry
    return found


def require_this(mesh: dict[str, Any]) -> str:
    if not mesh.get("this"):
        raise ValidationError("no mesh yet: run `sshush mesh seed --this <this Mac's name>`")
    return str(mesh["this"])


def address_report(backend: Any, extra: list[str] | None = None, *, discovery: Any = None,
                   routes: Any = None) -> list[tuple[str, str, str]]:
    """ALLOWED/DENIED for every mesh endpoint plus extra addresses (Phase 0 check)."""
    from sshush.policy import evaluate_with_host

    policy = backend.policy()
    rows = []
    members = fleet_members(backend)
    targets = [(f"{i['display']} LAN", i["lan"]) for i in members]
    targets += [(f"{i['display']} Thunderbolt", i["tb"]) for i in members if i["tb"]]
    targets += [("extra", a) for a in (extra or [])]
    for label, address in targets:
        decision = evaluate_with_host(address, policy, discovery=discovery, routes=routes)
        rows.append((label, address, ("ALLOWED " if decision.allowed else "DENIED ") + decision.reason))
    return rows
