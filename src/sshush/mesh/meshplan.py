"""Phases 1 and 2: purpose keys, host-key pins, the client fragment, the
remote authorized_keys block (the S-1 exception) and the check matrix.

What replaces mac-ssh-mesh.zsh (parity, decision S-5):
  mac-ssh-mesh marked block in ~/.ssh/config   ->  SSHush fragment in its state dir,
                                                  pulled in by one Include line the user
                                                  adds by hand (SSHush never writes ~/.ssh).
  mac-ssh-mesh marked block in authorized_keys ->  one marked block per *source* Mac
                                                  (# >>> sshush:<source> >>>) written
                                                  over SSH with a remote backup.
  receive-only Host-R                      ->  same: it gets blocks, never a config.
Keys are never added and removed in the same step, and the mac-ssh-mesh block
is left in place until you retire it (see docs/Retire-mac-ssh-mesh.md).

1.1.0 (Ops Centre S4): three restricted Ops keys (``ops-read``, ``ops-act``, ``ops-models``) ride in the same marked
block with forced commands and restrictions (``OPS_OPTIONS``), and get their own client stanzas (``IdentitiesOnly yes``,
``BatchMode yes``, ``ForwardAgent no``, ``ConnectTimeout 3``). Mesh lines and stanzas are unchanged.
"""

from __future__ import annotations

import os
import re
import shlex
from pathlib import Path
from typing import Any

from sshush.errors import SSHushError, ValidationError
from sshush.keys import parse_public_key
from sshush.mesh.changeset import ChangePlan, FileChange
from sshush.mesh.common import digest
from sshush.mesh.fleet import (
    FULL,
    INVENTORY_ONLY,
    RECEIVE_ONLY,
    fleet_entry,
    fleet_members,
    load_mesh,
    member,
    require_this,
)
from sshush.ssh import host_alias, quote_config_token

PURPOSES = ("mesh-admin", "mesh-sync", "mesh-tasks")
UNATTENDED = ("mesh-sync", "mesh-tasks")
# 1.1.0: the restricted Ops Centre keys (Spec 2.1 §5.4). Passphrase-free, never used for a shell. The forced commands
# match ops-agent 0.1.2 (`read-only` runs only sample/health; `act-gate` refuses everything). ops-models has no command
# access at all and may only open the two loopback model ports.
OPS_PURPOSES = ("ops-read", "ops-act", "ops-models")
OPS_ACT_COMMANDS = ("act-gate", "act")
# Option strings for ops-read / ops-act are built at install time from the destination home
# (see sshush.mesh.opsagent). The 1.1.1 bare name ``ops-agent`` is no longer generated or accepted.
# ops-models has no ops-agent command (already an absolute /usr/bin/false) and stays unchanged.
OPS_OPTIONS = {
    "ops-models": 'restrict,port-forwarding,permitopen="127.0.0.1:11434",permitopen="127.0.0.1:1234",'
                  'command="/usr/bin/false"',
}
ALL_PURPOSES = PURPOSES + OPS_PURPOSES
OPS_CONNECT_TIMEOUT = 3
OPS_NOTES = {
    "ops-read": "forced command: <HOME>/.local/bin/ops-agent read-only (sample and health only)",
    "ops-act": "forced command: <HOME>/.local/bin/ops-agent act-gate (refuses everything in ops-agent 0.1.x)",
    "ops-models": "no command access; may open only 127.0.0.1:11434 and 127.0.0.1:1234",
}


def ops_keys_text(create: list[str]) -> str:
    """The preview for creating the Ops Centre keys (CLI ``mesh ops-keys`` and the TUI action share it)."""
    text = "Create restricted Ops Centre ed25519 keys in the SSHush state directory (0600), passphrase-free:\n"
    text += "".join(f"  {p}  ({OPS_NOTES[p]})\n" for p in create)
    return text + ("No pty, no agent or X11 forwarding on any of them. They reach other Macs only when you run\n"
                   "`sshush mesh authkeys install --to <mac>` (same marked block); `sshush mesh config` adds their"
                   " stanzas.\nUndo: keys are never deleted.\n")
FRAGMENT_NAME = "sshush.conf"
_SOURCE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_KEY = r"ssh-ed25519 [A-Za-z0-9+/=]{40,200} sshush:[a-z0-9-]{1,32}:"
# One alternative per allowed line shape (a plain or ``restrict`` line is a mesh-* key; an ops-* key needs its options). The pattern is valid Python ``re`` and POSIX ERE (the remote script uses the
# same text with grep -E): an Ops option string is only accepted on a line tagged with its own purpose.
def _ak_alternatives() -> list[str]:
    from sshush.mesh.opsagent import ops_ak_alternatives

    alts = [f"(restrict )?{_KEY}mesh-[a-z0-9-]{{1,27}}"]  # mesh lines: unchanged shape, never an ops-* tag
    alts.extend(ops_ak_alternatives(_KEY))
    models = OPS_OPTIONS["ops-models"].replace(".", r"\.")
    alts.append(models + f" {_KEY}ops-models")
    return alts


AK_PATTERN = "^(" + "|".join(_ak_alternatives()) + ")$"
_AK_LINE = re.compile(AK_PATTERN)


def begin_mark(source: str) -> str:
    return f"# >>> sshush:{source} >>>"


def end_mark(source: str) -> str:
    return f"# <<< sshush:{source} <<<"


# ----------------------------------------------------------------- keys -----
def key_status_path(root: Path) -> Path:
    return root / "key-status.json"


def retired_keys(root: Path) -> set[str]:
    from sshush.mesh.common import read_json

    return set(read_json(key_status_path(root), {"retired": []}).get("retired", []))


def active_key(backend: Any, purpose: str) -> dict[str, Any] | None:
    retired = retired_keys(backend.paths.root)
    rows = [k for k in backend.inventory.list_user_keys() if k["purpose"] == purpose and k["id"] not in retired]
    return rows[-1] if rows else None


def missing_purposes(backend: Any) -> list[str]:
    return [p for p in PURPOSES if active_key(backend, p) is None]


def missing_ops_purposes(backend: Any) -> list[str]:
    return [p for p in OPS_PURPOSES if active_key(backend, p) is None]


# ------------------------------------------------------------ host keys -----
def local_host_key_line() -> str:
    path = Path(os.environ.get("SSHUSH_HOST_KEY_PUB", "/etc/ssh/ssh_host_ed25519_key.pub"))
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise SSHushError("host_key_unreadable", f"cannot read {path}: is Remote Login on?") from exc
    parts = text.split()
    return " ".join(parts[:2])


def parse_hostkeys_file(text: str, backend: Any = None) -> dict[str, str]:
    """Lines: HOSTKEY <name> ssh-ed25519 <base64>  (as printed by `sshush mesh hostkey`).

    With a backend, names are checked against the fleet; pin_plan checks them anyway."""
    found: dict[str, str] = {}
    for raw in text.splitlines():
        parts = raw.strip().split()
        if not parts or parts[0] != "HOSTKEY":
            continue
        if len(parts) < 4:
            raise ValidationError(f"bad HOSTKEY line: {raw.strip()[:60]}")
        name = fleet_entry(backend, parts[1])["name"] if backend is not None else parts[1].lower()
        line = f"{parts[2]} {parts[3]}"
        parse_public_key(line)
        if name in found and found[name] != line:
            raise ValidationError(f"two different host keys for {name}; refusing to guess")
        found[name] = line
    if not found:
        raise ValidationError("no HOSTKEY lines found; paste the output of `sshush mesh hostkey` from each Mac")
    return found


def pin_plan(backend: Any, hostkeys: dict[str, str], **net: Any) -> tuple[dict[str, Any], str, list[Any]]:
    """Address pins and host-key enrollments for every remote mesh member listed."""
    mesh = load_mesh(backend.paths.root)
    this = require_this(mesh)
    previews: list[Any] = []
    lines = ["Pin host keys read on each Mac", ""]
    for name, line in sorted(hostkeys.items()):
        if name == this:
            continue
        entry = member(mesh, name)
        if entry["role"] == INVENTORY_ONLY:
            lines.append(f"  skip {name}: inventory only (S-3)")
            continue
        parsed = parse_public_key(line)
        device = backend.inventory.get_device(entry["device_id"])
        for ep in device["endpoints"]:
            dns = backend.preview_dns(entry["device_id"], ep["id"], **net)
            if not dns.executable:
                lines.append(f"  {name} {ep['host']}: {dns.block_reason} (approve its prefix first)")
                continue
            enroll = backend.preview_enroll(entry["device_id"], ep["id"], parsed.fingerprint, line, **net)
            if not enroll.executable:
                lines.append(f"  {name} {ep['host']}: refused: {enroll.block_reason}")
                continue
            previews += [dns, enroll]
            lines.append(f"  {name} {ep['host']}:{ep['port']} pin {dns.payload['pinned']} key {parsed.fingerprint}")
    body = [p.payload for p in previews]
    payload = {"action": "mesh.pin", "items": len(previews), "plan_sha256": digest(body)}
    lines += ["", "Writes SSHush's private known_hosts only. A different key already pinned is refused."]
    return payload, "\n".join(lines) + "\n", previews


def apply_pins(backend: Any, previews: list[Any]) -> list[str]:
    results = []
    for preview in previews:
        job = backend.run_foreground(preview, preview.confirmation)
        results.append(f"{preview.payload['action']} {preview.payload.get('host', '')}: {job['status']}"
                       + (f" {job.get('error_message')}" if job.get("error_message") else ""))
    return results


# ------------------------------------------------------------- fragment -----
def _host_block(alias: str, address: str, device_id: str, user: str, identity: Path, known_hosts: Path) -> list[str]:
    return [
        f"Host {alias}",
        f"  HostName {address}",
        f"  HostKeyAlias {host_alias(device_id)}",
        f"  User {user}",
        "  Port 22",
        f"  IdentityFile {quote_config_token(str(identity))}",
        "  IdentitiesOnly yes",
        f"  UserKnownHostsFile {quote_config_token(str(known_hosts))}",
        "  StrictHostKeyChecking yes",
        "  UpdateHostKeys no",
        "  ForwardAgent no",
        "  ConnectTimeout 8",
        "",
    ]


def _ops_block(alias: str, address: str, device_id: str, user: str, identity: Path, known_hosts: Path) -> list[str]:
    """1.1.0: a stanza for one restricted Ops key. Only that key is ever offered (IdentitiesOnly, no agent)."""
    return [
        f"Host {alias}",
        f"  HostName {address}",
        f"  HostKeyAlias {host_alias(device_id)}",
        f"  User {user}",
        "  Port 22",
        f"  IdentityFile {quote_config_token(str(identity))}",
        "  IdentitiesOnly yes",
        "  IdentityAgent none",
        f"  UserKnownHostsFile {quote_config_token(str(known_hosts))}",
        "  StrictHostKeyChecking yes",
        "  UpdateHostKeys no",
        "  BatchMode yes",
        "  ForwardAgent no",
        f"  ConnectTimeout {OPS_CONNECT_TIMEOUT}",
        "",
    ]


def render_fragment(backend: Any) -> str:
    from sshush.mesh import github

    mesh = load_mesh(backend.paths.root)
    this = mesh.get("this", "")
    out = [
        "# Generated by SSHush 0.6. Rewritten by `sshush mesh config`; edits here are lost.",
        "# SSHush never writes ~/.ssh. Add this once, by hand, at the TOP of ~/.ssh/config:",
        f"#   Include {quote_config_token(str(fragment_path(backend)))}",
        "",
    ]
    role = mesh["devices"].get(this, {}).get("role", "")
    admin = active_key(backend, "mesh-admin")
    ops_keys = [(p, k) for p, k in ((p, active_key(backend, p)) for p in OPS_PURPOSES) if k is not None]
    if this and role == RECEIVE_ONLY:
        out += [f"# {this} is receive-only (S-4): no mesh hosts are configured here.", ""]
    elif this and role == FULL:
        if admin is None:
            out += ["# No mesh-admin key yet: run `sshush mesh keys`.", ""]
        for item in fleet_members(backend):
            name = item["name"]
            if name == this or name not in mesh["devices"]:
                continue
            entry = mesh["devices"][name]
            if entry["role"] == INVENTORY_ONLY:
                out += [f"# {item['display']}: inventory only (S-3), not configured.", ""]
                continue
            device = backend.inventory.get_device(entry["device_id"])
            pinned = {e["id"]: e for e in device["endpoints"] if e.get("hostkey_status") == "hostkey_pinned"}
            if admin is None and not ops_keys:
                continue
            for ep_key, suffix in (("lan_endpoint_id", ""), ("tb_endpoint_id", "-tb")):
                ep_id = entry.get(ep_key) or ""
                if not ep_id:
                    continue
                ep = next((e for e in device["endpoints"] if e["id"] == ep_id), None)
                if ep is None:
                    continue
                if ep_id not in pinned:
                    out += [f"# {name}{suffix} ({ep['host']}): host key not pinned yet; run `sshush mesh pin`.", ""]
                    continue
                address = str(ep["pinned_address"] or ep["host"])
                if admin is not None:
                    out += _host_block(
                        name + suffix, address, entry["device_id"],
                        str(device["ssh_username"]), Path(str(admin["private_path"])), backend.paths.known_hosts,
                    )
                for purpose, key in ops_keys:
                    out += _ops_block(
                        f"{name}{suffix}-{purpose}", address, entry["device_id"], str(device["ssh_username"]),
                        Path(str(key["private_path"])), backend.paths.known_hosts,
                    )
    out += github.fragment_lines(backend)
    return "\n".join(out).rstrip("\n") + "\n"


def fragment_path(backend: Any) -> Path:
    path: Path = backend.paths.ssh_config_dir / FRAGMENT_NAME
    return path


def fragment_plan(backend: Any) -> ChangePlan:
    from sshush.mesh import github

    text = render_fragment(backend)
    path = fragment_path(backend)
    changes = [FileChange(path, text.encode("utf-8"), 0o600, note="state directory, not ~/.ssh")]
    gh_hosts = github.known_hosts_change(backend)
    if gh_hosts is not None:
        changes.append(gh_hosts)
    return ChangePlan(
        kind="mesh.config",
        title="SSHush client fragment",
        changes=changes,
        notes=[
            "",
            "To use it from your terminal, add this line by hand at the top of ~/.ssh/config (once):",
            f"  Include {quote_config_token(str(path))}",
        ],
        allow_state_root=backend.paths.root,
    )


# ------------------------------------------------- authorized_keys block -----
def ops_act_state_path(root: Path) -> Path:
    return root / "ops-act.json"


def load_ops_act_commands(root: Path) -> dict[str, str]:
    from sshush.mesh.common import read_json

    raw = read_json(ops_act_state_path(root), {"commands": {}})
    commands = raw.get("commands", {}) if isinstance(raw, dict) else {}
    if not isinstance(commands, dict):
        return {}
    return {str(k): str(v) for k, v in commands.items() if v in OPS_ACT_COMMANDS and _SOURCE.fullmatch(str(k))}


def ops_act_command(root: Path, dst: str | None = None) -> str:
    if dst:
        saved = load_ops_act_commands(root).get(dst)
        if saved in OPS_ACT_COMMANDS:
            return saved
    return "act-gate"


def ops_act_option(root: Path, dst: str | None = None, dest_home: str = "") -> str:
    from sshush.mesh.opsagent import ops_agent_option

    return ops_agent_option(dest_home, ops_act_command(root, dst))


def block_lines(backend: Any, source: str, dst: str | None = None, dest_home: str | None = None) -> list[str]:
    from sshush.mesh.opsagent import ops_agent_option, option_has_dotdot

    needs_home = any(active_key(backend, p) is not None for p in ("ops-read", "ops-act"))
    if needs_home and not dest_home:
        raise ValidationError("destination home is required to write Ops forced commands; nothing was changed")
    lines = []
    for purpose in ALL_PURPOSES:
        key = active_key(backend, purpose)
        if key is None:
            continue
        parsed = parse_public_key(str(key["public_text"]))
        prefix = "restrict " if purpose in UNATTENDED else ""
        if purpose == "ops-act":
            prefix = ops_act_option(backend.paths.root, dst, dest_home or "") + " "
        elif purpose == "ops-read":
            prefix = ops_agent_option(dest_home or "", "read-only") + " "
        elif purpose in OPS_OPTIONS:
            prefix = OPS_OPTIONS[purpose] + " "
        lines.append(f"{prefix}ssh-ed25519 {parsed.blob_b64} sshush:{source}:{purpose}")
    for line in lines:
        if not _AK_LINE.fullmatch(line) or option_has_dotdot(line):
            raise ValidationError("generated authorized_keys line failed validation")
    return lines


def merge_block(existing: str, source: str, lines: list[str]) -> str:
    """Replace (or add) only this source's marked block. Everything else is kept byte for byte."""
    if not _SOURCE.fullmatch(source):
        raise ValidationError("bad source name")
    kept = strip_block(existing, source)
    if not lines:
        return kept
    if kept and not kept.endswith("\n"):
        kept += "\n"
    return kept + begin_mark(source) + "\n" + "".join(line + "\n" for line in lines) + end_mark(source) + "\n"


def strip_block(existing: str, source: str) -> str:
    out: list[str] = []
    inside = False
    for raw in existing.splitlines(keepends=True):
        line = raw.rstrip("\n")
        if line == begin_mark(source):
            inside = True
            continue
        if line == end_mark(source) and inside:
            inside = False
            continue
        if not inside:
            out.append(raw)
    return "".join(out)


# Runs on the destination as /bin/sh -c. Data arrives on stdin, never in argv:
#   MODE install|remove / SOURCE <name> / key lines ... / END
# SSHUSH_AK_FILE exists only for disposable test sshd fixtures (sshd SetEnv).
REMOTE_BLOCK_SCRIPT = r"""set -eu
umask 077
ak="${SSHUSH_AK_FILE:-$HOME/.ssh/authorized_keys}"
dir=$(dirname "$ak")
[ -L "$dir" ] && { echo "refused: symlinked dir" >&2; exit 3; }
mkdir -p "$dir"; chmod 700 "$dir"
[ -L "$ak" ] && { echo "refused: symlink" >&2; exit 3; }
[ -e "$ak" ] && [ ! -f "$ak" ] && { echo "refused: not a file" >&2; exit 3; }
IFS= read -r modeline; IFS= read -r srcline
mode=${modeline#MODE }; src=${srcline#SOURCE }
case "$mode" in install|remove) ;; *) echo "bad mode" >&2; exit 2;; esac
case "$src" in ""|*[!a-z0-9-]*) echo "bad source" >&2; exit 2;; esac
keys=""
while IFS= read -r line; do
  [ "$line" = "END" ] && break
  printf '%s\n' "$line" | grep -Eq '@AK_PATTERN@' || { echo "bad key line" >&2; exit 2; }
  echo "$line" | grep -E 'command="[^"]*\.\.' >/dev/null && { echo "bad key line" >&2; exit 2; }
  keys="$keys$line
"
done
lock="$dir/.sshush-ak.lock"
mkdir "$lock" 2>/dev/null || { echo "busy" >&2; exit 4; }
trap 'rmdir "$lock" 2>/dev/null || true' EXIT
touch "$ak"; chmod 600 "$ak"
tmp=$(mktemp "$dir/.sshush-ak.XXXXXX")
begin="# >>> sshush:$src >>>"; end="# <<< sshush:$src <<<"
awk -v b="$begin" -v e="$end" '$0==b{s=1;next} s&&$0==e{s=0;next} !s{print}' "$ak" > "$tmp"
if [ "$mode" = install ] && [ -n "$keys" ]; then
  if [ -s "$tmp" ] && [ "$(tail -c 1 "$tmp" | od -An -c | tr -d ' ')" != '\n' ]; then printf '\n' >> "$tmp"; fi
  { printf '%s\n' "$begin"; printf '%s' "$keys"; printf '%s\n' "$end"; } >> "$tmp"
fi
if cmp -s "$tmp" "$ak"; then rm -f "$tmp"; echo "unchanged"; exit 0; fi
bak="$ak.sshush-bak.$(date -u +%Y%m%dT%H%M%SZ)"
cp -p "$ak" "$bak"
chmod 600 "$tmp"; mv "$tmp" "$ak"
echo "changed $(basename "$bak")"
""".replace("@AK_PATTERN@", AK_PATTERN)



def _marked_lines(text: str, source: str) -> list[str]:
    lines: list[str] = []
    inside = False
    for raw in text.splitlines():
        if raw == begin_mark(source):
            inside = True
            continue
        if raw == end_mark(source) and inside:
            break
        if inside and raw and not raw.startswith("#"):
            lines.append(raw)
    return lines


def _ssh_on_payload(backend: Any, payload: dict[str, Any], remote_command: str, *,
                    stdin: bytes = b"", passphrase: str | None = None, runner: Any = None,
                    timeout: int = 20) -> Any:
    """One SSH hop using the same pin, identity and bind path as run_block."""
    import threading

    from sshush.executors import ExecContext, _bind_address, _prepared_identity, _run_ssh
    from sshush.ssh import allocate_client_config, build_ssh_argv, release_client_config
    from sshush.stage2exec import _remote_target

    kwargs = {"runner": runner} if runner else {}
    ctx = ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), "probe",
                      passphrase=passphrase, **kwargs)
    _device, _ep, resolution, decision, discovery = _remote_target(ctx, payload)
    if payload.get("bootstrap_key"):
        identity_file, encrypted = Path(payload["bootstrap_key"]), False
    else:
        identity_file, encrypted = _prepared_identity(ctx, str(payload["identity_key_id"]))
    cfg_dir, config = allocate_client_config(backend.paths.known_hosts, identity_file, batch_mode=not encrypted)
    try:
        argv = build_ssh_argv(
            address=resolution.pinned, port=int(payload["port"]), user=str(payload["username"]),
            config_path=config, host_alias_value=str(payload["host_alias"]),
            bind_address=_bind_address(discovery, decision.interface, resolution.pinned),
            remote_command=remote_command, batch_mode=not encrypted,
        )
        return _run_ssh(ctx, argv, encrypted=encrypted, identity_file=identity_file, timeout=timeout, stdin=stdin)
    finally:
        release_client_config(cfg_dir)


def probe_destination(backend: Any, payload: dict[str, Any], *,
                      passphrase: str | None = None, runner: Any = None) -> tuple[str, bool, str, str]:
    """Resolve the destination account home and whether ops-agent is present. Never uses the source home."""
    from sshush.mesh.opsagent import REMOTE_PROBE_SCRIPT, validate_dest_home

    completed = _ssh_on_payload(
        backend, payload, "/bin/sh -c " + shlex.quote(REMOTE_PROBE_SCRIPT),
        passphrase=passphrase, runner=runner,
    )
    out = completed.stdout.decode("utf-8", "replace")
    err = completed.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or ["no output"]
    if completed.returncode != 0:
        raise SSHushError("dest_home_unreadable", f"could not resolve the destination home: {err[0][:200]}")
    home = ""
    present = False
    block_lines_out: list[str] = []
    in_block = False
    for raw in out.splitlines():
        if raw.startswith("HOME ") and not in_block:
            home = raw[5:].strip()
        elif raw.startswith("AGENT ") and not in_block:
            present = raw[6:].strip() == "yes"
        elif raw == "BEGIN_BLOCK":
            in_block = True
        elif raw == "END_BLOCK":
            in_block = False
        elif in_block:
            block_lines_out.append(raw)
    try:
        home = validate_dest_home(home)
    except ValidationError as exc:
        raise SSHushError("dest_home_unreadable", str(getattr(exc, "message", exc))) from exc
    warning = ""
    if not present:
        warning = (
            f"ops-agent is not present (or not a usable executable) at {home}/.local/bin/ops-agent; "
            "the forced-command line will still be written"
        )
    return home, present, warning, "\n".join(block_lines_out) + ("\n" if block_lines_out else "")


def block_plan(backend: Any, dst: str, *, mode: str, bootstrap_key: str = "", endpoint: str = "lan",
              dest_home: str = "", agent_present: bool | None = None,
              probe_out: dict[str, Any] | None = None) -> tuple[dict[str, Any], str]:
    """Plan an authorized_keys block change. ``probe_out`` (optional) receives ``old_block`` (the remote
    authorized_keys text seen by the destination probe) and ``warning`` when this call had to probe."""
    mesh = load_mesh(backend.paths.root)
    this = require_this(mesh)
    if mesh["devices"][this]["role"] != FULL:
        raise ValidationError(f"{this} is {mesh['devices'][this]['role']}: it never installs keys elsewhere (S-4)")
    entry = member(mesh, dst)
    if dst == this:
        raise ValidationError("SSHush never writes this Mac's own ~/.ssh (S-1); install from another Mac")
    if entry["role"] == INVENTORY_ONLY:
        raise ValidationError(f"{dst} is inventory only (S-3)")
    if mode not in {"install", "remove"}:
        raise ValidationError("mode is install or remove")
    from sshush.mesh.opsagent import inspect_ops_agent, validate_dest_home

    warning = ""
    old_block = ""
    home = dest_home
    present = bool(agent_present) if agent_present is not None else False
    if mode == "install" and any(active_key(backend, p) is not None for p in ("ops-read", "ops-act")):
        if home:
            home = validate_dest_home(home)
            if agent_present is None:
                present, warning = inspect_ops_agent(home)
        else:
            # Connection fields are filled below; probe after we have address/pins.
            home = ""
    lines: list[str] = []
    if mode == "install" and not any(active_key(backend, p) for p in ALL_PURPOSES):
        raise ValidationError("no mesh keys yet: run `sshush mesh keys` first")
    ep_id = entry["lan_endpoint_id"] if endpoint == "lan" else entry.get("tb_endpoint_id", "")
    if not ep_id:
        raise ValidationError(f"{dst} has no {endpoint} endpoint")
    admin = active_key(backend, "mesh-admin")
    if admin is None:
        raise ValidationError("no mesh-admin key yet: run `sshush mesh keys` first")
    boot = ""
    if bootstrap_key:
        boot = str(_check_bootstrap_key(bootstrap_key))
    base = backend._read_payload(mesh["devices"][this]["device_id"], entry["device_id"], ep_id, "authkeys.block")
    base["identity_key_id"] = admin["id"]
    payload = dict(base)
    key_ids = [k["id"] for k in (active_key(backend, p) for p in ALL_PURPOSES) if k] if mode == "install" else []
    payload.update({"dst_name": dst, "source": this, "mode": mode, "lines": lines, "bootstrap_key": boot,
                    "path": endpoint, "key_ids": key_ids})
    if mode == "install" and any(active_key(backend, p) is not None for p in ("ops-read", "ops-act")):
        if not home:
            home, present, warning, old_block = probe_destination(backend, payload)
            if probe_out is not None:
                probe_out["old_block"] = old_block
                probe_out["warning"] = warning
        payload["dest_home"] = home
        payload["agent_present"] = present
        lines = block_lines(backend, this, dst=dst, dest_home=home)
        payload["lines"] = lines
        payload["key_ids"] = [k["id"] for k in (active_key(backend, p) for p in ALL_PURPOSES) if k]
    elif mode == "install":
        lines = block_lines(backend, this, dst=dst, dest_home=home or None)
        payload["lines"] = lines
        if not lines:
            raise ValidationError("no mesh keys yet: run `sshush mesh keys` first")
    payload["plan_sha256"] = digest({k: v for k, v in payload.items() if k != "plan_sha256"})
    text = [
        f"{'Install' if mode == 'install' else 'Remove'} the sshush:{this} block in {dst}'s ~/.ssh/authorized_keys",
        f"  over {payload['address']}:{payload['port']} as {payload['username']}, pinned host key",
        f"  authenticating with {'the existing key ' + boot if boot else 'the SSHush mesh-admin key'}",
    ]
    if old_block:
        old_lines = _marked_lines(old_block, this)
        if old_lines:
            text += ["  current lines in the marked block:"]
            text += [f"    {line}" for line in old_lines]
            text += ["  new lines:"]
    text += [f"    {line}" for line in lines]
    if warning:
        text += ["  warning: " + warning]
    text += [
        "Only lines between '# >>> sshush:" + this + " >>>' and its end mark change. The mac-ssh-mesh block,",
        "bot@box and every other line stay byte for byte. The remote file is copied to",
        "authorized_keys.sshush-bak.<time> first. Undo: `sshush mesh authkeys remove --to " + dst + "`.",
    ]
    return payload, "\n".join(text) + "\n"


def _check_bootstrap_key(path_text: str) -> Path:
    import stat

    path = Path(path_text).expanduser()
    if path.is_symlink() or not path.is_file():
        raise ValidationError("bootstrap key must be a regular private key file")
    if stat.S_IMODE(path.stat().st_mode) & 0o077:
        raise ValidationError("bootstrap key is group or world readable; ssh would refuse it too")
    if path.stat().st_uid != os.getuid():
        raise ValidationError("bootstrap key is not owned by you")
    if not Path(str(path) + ".pub").exists():
        raise ValidationError("bootstrap key has no .pub next to it")
    return path


def run_block(backend: Any, payload: dict[str, Any], *, passphrase: str | None = None,
              runner: Any = None) -> dict[str, Any]:
    """Execute an approved authorized_keys block change over SSH."""
    import threading

    from sshush.executors import ExecContext, _bind_address, _prepared_identity, _run_ssh
    from sshush.ssh import allocate_client_config, build_ssh_argv, release_client_config
    from sshush.stage2exec import _remote_target

    live, _ = block_plan(backend, payload["dst_name"], mode=payload["mode"], bootstrap_key=payload["bootstrap_key"],
                         endpoint=payload["path"], dest_home=str(payload.get("dest_home") or ""),
                         agent_present=payload.get("agent_present"))
    if live["plan_sha256"] != payload["plan_sha256"]:
        raise SSHushError("plan_drift", "keys, pins or policy changed after the preview")
    job = backend.jobs.create_job(action="authkeys.block", status="running", payload=_job_view(payload), approval_id=None)
    kwargs = {"runner": runner} if runner else {}
    ctx = ExecContext(backend.paths, backend.inventory, backend.jobs, threading.Event(), str(job["id"]),
                      passphrase=passphrase, **kwargs)
    try:
        _device, _ep, resolution, decision, discovery = _remote_target(ctx, payload)
        if payload["bootstrap_key"]:
            identity_file, encrypted = Path(payload["bootstrap_key"]), False
        else:
            identity_file, encrypted = _prepared_identity(ctx, str(payload["identity_key_id"]))
        cfg_dir, config = allocate_client_config(backend.paths.known_hosts, identity_file, batch_mode=not encrypted)
        try:
            argv = build_ssh_argv(
                address=resolution.pinned, port=int(payload["port"]), user=str(payload["username"]),
                config_path=config, host_alias_value=str(payload["host_alias"]),
                bind_address=_bind_address(discovery, decision.interface, resolution.pinned),
                remote_command="/bin/sh -c " + shlex.quote(REMOTE_BLOCK_SCRIPT), batch_mode=not encrypted,
            )
            data = f"MODE {payload['mode']}\nSOURCE {payload['source']}\n" + "".join(row + "\n" for row in payload["lines"]) + "END\n"
            if any(line.split()[-2] in " ".join(argv) for line in payload["lines"] if len(line.split()) > 2):
                raise SSHushError("unsafe_argv", "keys must travel on stdin")
            completed = _run_ssh(ctx, argv, encrypted=encrypted, identity_file=identity_file, timeout=20, stdin=data.encode())
        finally:
            release_client_config(cfg_dir)
    except SSHushError as exc:
        finished: dict[str, Any] = backend.jobs.finish(str(job["id"]), "failed", error_code=exc.code, error_message=exc.message)
        return finished
    out = completed.stdout.decode("utf-8", "replace").strip()
    if completed.returncode == 0 and (out == "unchanged" or out.startswith("changed ")):
        finished = backend.jobs.finish(str(job["id"]), "succeeded", error_message=out)
        return finished
    err = completed.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or ["no output"]
    finished = backend.jobs.finish(str(job["id"]), "failed", error_code="remote_block_failed", error_message=err[0][:200])
    return finished


def _job_view(payload: dict[str, Any]) -> dict[str, Any]:
    view = {k: v for k, v in payload.items() if k != "lines"}
    view["key_count"] = len(payload.get("lines", []))
    return view


# ---------------------------------------------------------------- matrix -----
def matrix_pairs(backend: Any) -> list[tuple[str, str, str]]:
    """All directed (src, dst, path) checks of the acceptance matrix.

    Every full member to every other full member over Thunderbolt (when both
    have a Thunderbolt address) and LAN, plus every full member into each
    receive-only member over LAN (receive-only members never initiate).
    """
    members = fleet_members(backend)
    full = [i for i in members if i["role"] == FULL]
    pairs = []
    for src in full:
        for dst in full:
            if src is dst:
                continue
            if src["tb"] and dst["tb"]:
                pairs.append((src["name"], dst["name"], "tb"))
            pairs.append((src["name"], dst["name"], "lan"))
    for src in full:
        pairs += [(src["name"], r["name"], "lan") for r in members if r["role"] == RECEIVE_ONLY]
    return pairs


def matrix_preview(backend: Any, purpose: str = "mesh-admin", **net: Any) -> tuple[dict[str, Any] | None, str, Any]:
    mesh = load_mesh(backend.paths.root)
    this = require_this(mesh)
    if mesh["devices"][this]["role"] != FULL:
        return None, f"{this} is {mesh['devices'][this]['role']}: it never initiates connections, so it runs no checks.\n", None
    admin = active_key(backend, purpose)
    if admin is None:
        raise ValidationError(f"no {purpose} key yet: run `sshush mesh keys`")
    checks = []
    skipped = []
    for src, dst, path in matrix_pairs(backend):
        if src != this:
            continue
        entry = mesh["devices"].get(dst)
        if entry is None:
            skipped.append(f"{dst} {path}: not in this mesh")
            continue
        ep_id = entry["lan_endpoint_id"] if path == "lan" else entry.get("tb_endpoint_id", "")
        device = backend.inventory.get_device(entry["device_id"])
        ep = next((e for e in device["endpoints"] if e["id"] == ep_id), None)
        if ep is None or ep.get("hostkey_status") != "hostkey_pinned":
            skipped.append(f"{dst} {path}: host key not pinned")
            continue
        checks.append({"src_device_id": mesh["devices"][this]["device_id"], "dst_device_id": entry["device_id"],
                       "endpoint_id": ep_id, "identity_key_id": admin["id"], "label": f"{this}->{dst} {path}"})
    if not checks:
        return None, "No pinned destinations to check.\n" + "".join(f"  skipped {s}\n" for s in skipped), None
    first, rest = checks[0], checks[1:]
    preview = backend.preview_connect(first["src_device_id"], first["dst_device_id"], first["endpoint_id"],
                                      first["identity_key_id"], extra_checks=rest, **net)
    payload = {"action": "mesh.matrix", "this": this, "purpose": purpose, "plan_sha256": digest(preview.payload)}
    text = preview.text + "".join(f"  {c['label']}\n" for c in checks) + "".join(f"  skipped {s}\n" for s in skipped)
    return payload, text, preview
