"""Rebuild every SSH command from validated fields. Stored argv is ignored."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sshush.discover import Discovery, MainRoute
from sshush.dnsguard import resolve_and_pin
from sshush.errors import SSHushError
from sshush.fsutil import atomic_write
from sshush.jobs import JobStore
from sshush.keys import parse_public_key, update_authorized_keys
from sshush.paths import StatePaths
from sshush.policy import Policy, evaluate_address, load_policy
from sshush.ssh import (
    CONNECT_MARK,
    PassphraseAskpass,
    allocate_client_config,
    build_fetch_argv,
    build_install_argv,
    build_keyscan_argv,
    build_ssh_argv,
    clean_ssh_env,
    release_client_config,
    render_known_hosts,
    retarget_identity_file,
    run_bounded,
    ssh_bin,
)
from sshush.ssh import host_alias as alias_for
from sshush.storage import Inventory

Runner = Callable[..., Any]
BLOCKED = frozenset(
    {
        "dns.pin",
        "ssh.enroll",
        "ssh.connect_check",
        "ssh.fetch_pubkey",
        "authkeys.local",
        "authkeys.remote",
        "sync.apply",
        "sync.batch",
        "brew.inventory",
        "brew.compare",
        "brew.install",
        "hostcfg.read",
        "hostcfg.transfer",
        "metrics.collect",
        "metrics.fleet",
    }
)


@dataclass
class ExecContext:
    paths: StatePaths
    inventory: Inventory
    jobs: JobStore
    cancel: threading.Event
    job_id: str
    discovery: Discovery | None = None
    routes: list[MainRoute] | None = None
    resolver: Callable[[str, int], list[str]] | None = None
    runner: Runner = run_bounded
    passphrase: str | None = None
    clock: object | None = None


def _result(status: str, code: str | None = None, message: str | None = None) -> dict[str, str | None]:
    return {"status": status, "error_code": code, "error_message": message}


def _exact(payload: dict[str, Any], keys: set[str]) -> None:
    if set(payload) != keys:
        extra = set(payload) - keys
        missing = keys - set(payload)
        raise SSHushError(
            "payload_schema", f"payload schema mismatch extra={sorted(extra)} missing={sorted(missing)}"
        )


def _policy(ctx: ExecContext, addresses: list[str] | None = None) -> tuple[Policy, Discovery, list[MainRoute]]:
    from sshush.policy import discover_host, observe_routes

    policy = load_policy(ctx.paths.policy_json)
    discovery = ctx.discovery or discover_host()
    if ctx.routes is not None:
        return policy, discovery, ctx.routes
    try:
        routes = observe_routes(addresses or [], 22, ctx.resolver, ctx.clock)
    except SSHushError as exc:
        if exc.code == "timeout":
            raise
        raise SSHushError("route_unsupported", str(exc)) from exc
    except Exception as exc:
        raise SSHushError("route_unsupported", str(exc)) from exc
    return policy, discovery, routes


def _require_policy(payload: dict[str, Any], policy: Policy) -> None:
    if payload.get("policy_hash") != policy.fingerprint():
        raise SSHushError("policy_changed", "network policy changed after the preview")


def _identity_file(ctx: ExecContext, key_id: str) -> Path:
    record = ctx.inventory.get_user_key(key_id)
    path = Path(str(record["private_path"]))
    if path.is_symlink() or not path.is_file():
        raise SSHushError("identity_path", "identity file is missing or a symlink")
    root = ctx.paths.keys_dir.resolve()
    resolved = path.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise SSHushError("identity_path", "identity file is outside the state key directory") from exc
    import stat

    if stat.S_IMODE(path.lstat().st_mode) & 0o077:
        raise SSHushError("identity_path", "identity file is group or world accessible")
    return path


def _prepared_identity(ctx: ExecContext, key_id: str) -> tuple[Path, bool]:
    record = ctx.inventory.get_user_key(key_id)
    encrypted = bool(record["has_passphrase"])
    if encrypted and not ctx.passphrase:
        raise SSHushError(
            "encrypted_identity",
            "this key has a passphrase; unlock it in the foreground check. The background queue cannot store it",
        )
    return _identity_file(ctx, key_id), encrypted


def _run_ssh(
    ctx: ExecContext,
    argv: list[str],
    *,
    encrypted: bool,
    identity_file: Path | None,
    timeout: float,
    stdin: bytes | None = None,
) -> Any:
    askpass = None
    child_env = clean_ssh_env(ctx.paths.root)
    if encrypted:
        if identity_file is None or ctx.passphrase is None:
            raise SSHushError("identity_required", "an encrypted key needs a path and a foreground passphrase")
        askpass = PassphraseAskpass(str(ctx.passphrase), identity_file)
        child_env.update(askpass.child_env())
        try:
            index = argv.index("-F")
            retarget_identity_file(Path(argv[index + 1]), askpass.presented)
        except (ValueError, IndexError) as exc:
            askpass.close()
            raise SSHushError("ssh_config", "ssh argv has no private config") from exc
    try:
        return ctx.runner(
            argv,
            env=child_env,
            timeout=timeout,
            stdin=stdin,
            cancel_event=ctx.cancel,
        )
    finally:
        if askpass is not None:
            askpass.close()


def _bind_address(discovery: Discovery, interface: str, destination: str) -> str | None:
    dest_v6 = ":" in destination.split("%", 1)[0]
    for prefix in discovery.prefixes:
        if prefix.interface != interface:
            continue
        candidate = prefix.address
        candidate_v6 = ":" in candidate.split("%", 1)[0]
        if candidate_v6 == dest_v6:
            return candidate
    return None


def _rewrite_known_hosts(ctx: ExecContext) -> None:
    entries: list[tuple[str, str]] = []
    for device in ctx.inventory.list_devices():
        identity = device.get("identity")
        if identity:
            entries.append((alias_for(device["id"]), str(identity["public_key"])))
    atomic_write(ctx.paths.known_hosts, render_known_hosts(entries).encode("utf-8"), 0o600)


def _parse_keyscan(output: bytes) -> list[str]:
    found: list[str] = []
    for line in output.decode("utf-8", errors="replace").splitlines():
        if not line or line.startswith("#") or line.startswith("|"):
            continue
        parts = line.split()
        if len(parts) < 3 or parts[-2] != "ssh-ed25519":
            continue
        found.append(f"ssh-ed25519 {parts[-1]}")
    return found


def execute(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    action = str(payload.get("action", ""))
    if ctx.paths.demo and action in BLOCKED:
        return _result("blocked", "demo_blocked", "demo state cannot perform network or credential mutations")
    if payload.get("dry_run") is True:
        return _result("dry_run", None, "dry-run did not execute")
    try:
        if action == "dns.pin":
            return _dns(ctx, payload)
        if action == "ssh.enroll":
            return _enroll(ctx, payload)
        if action == "ssh.connect_check":
            return _connect(ctx, payload)
        if action == "ssh.fetch_pubkey":
            return _fetch(ctx, payload)
        if action == "authkeys.local":
            return _local_keys(ctx, payload)
        if action == "authkeys.remote":
            return _remote_keys(ctx, payload)
        from sshush.stage2exec import dispatch

        handled = dispatch(ctx, payload)
        if handled is not None:
            return handled
        return _result("failed", "unknown_action", "action is not part of this stage")
    except SSHushError as exc:
        return _result("failed", exc.code, exc.message)


def _dns(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    _exact(
        payload,
        {
            "action",
            "dry_run",
            "policy_hash",
            "device_id",
            "endpoint_id",
            "host",
            "port",
            "family_preference",
            "interface_preference",
            "resolved_addresses",
            "pinned",
        },
    )
    policy, discovery, routes = _policy(ctx, [str(payload["host"])])
    _require_policy(payload, policy)
    device = ctx.inventory.get_device(str(payload["device_id"]))
    endpoint = _endpoint(device, str(payload["endpoint_id"]))
    if endpoint["host"] != payload["host"] or int(endpoint["port"]) != int(payload["port"]):
        raise SSHushError("preview_mismatch", "endpoint changed after approval")
    resolution = resolve_and_pin(
        str(payload["host"]),
        int(payload["port"]),
        policy,
        discovery,
        routes,
        family=str(payload["family_preference"]),
        interface_preference=str(payload["interface_preference"]),
        resolver=ctx.resolver,
        expected_addresses=tuple(payload["resolved_addresses"]),
        expected_pin=str(payload["pinned"]),
    )
    ctx.inventory.set_address_pin(str(payload["endpoint_id"]), resolution.pinned, "address_pinned")
    return _result("succeeded")


def _endpoint(device: dict[str, Any], endpoint_id: str) -> dict[str, Any]:
    for item in device["endpoints"]:
        if item["id"] == endpoint_id:
            found: dict[str, Any] = item
            return found
    raise SSHushError("not_found", "endpoint not found")


def _enroll(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    _exact(
        payload,
        {
            "action",
            "dry_run",
            "policy_hash",
            "device_id",
            "endpoint_id",
            "host",
            "port",
            "address",
            "fingerprint",
            "public_key",
            "resolved_addresses",
            "key_source",
        },
    )
    if payload["key_source"] not in {"pasted", "scanned"}:
        raise SSHushError("payload_schema", "key source must be pasted or scanned")
    policy, discovery, routes = _policy(ctx, [str(payload["address"])])
    _require_policy(payload, policy)
    device = ctx.inventory.get_device(str(payload["device_id"]))
    endpoint = _endpoint(device, str(payload["endpoint_id"]))
    if endpoint["host"] != payload["host"] or int(endpoint["port"]) != int(payload["port"]):
        raise SSHushError("preview_mismatch", "endpoint changed after approval")
    resolution = resolve_and_pin(
        str(payload["host"]),
        int(payload["port"]),
        policy,
        discovery,
        routes,
        family=str(endpoint["family_preference"]),
        interface_preference=str(endpoint["interface_preference"]),
        resolver=ctx.resolver,
        expected_addresses=tuple(payload["resolved_addresses"]),
        expected_pin=str(payload["address"]),
    )
    parsed = parse_public_key(str(payload["public_key"]))
    if parsed.fingerprint != payload["fingerprint"]:
        raise SSHushError("fingerprint_mismatch", "public key does not match the approved fingerprint")
    existing = device.get("identity")
    if existing is not None and existing["fingerprint"] != parsed.fingerprint:
        ctx.inventory.set_hostkey_status(str(payload["endpoint_id"]), "rejected")
        raise SSHushError("host_key_changed", "refusing to replace a pinned host key")
    if payload["key_source"] == "scanned":
        scanned = _scan(ctx, resolution.pinned, int(payload["port"]))
        if parsed.text.split()[1] not in {item.split()[1] for item in scanned}:
            raise SSHushError("scan_mismatch", "keyscan result does not match the approved key")
    ctx.inventory.write_identity(
        device_id=str(payload["device_id"]),
        endpoint_id=str(payload["endpoint_id"]),
        address=resolution.pinned,
        port=int(payload["port"]),
        public_key=parsed.text,
        fingerprint=parsed.fingerprint,
        approval_id=ctx.job_id,
    )
    _rewrite_known_hosts(ctx)
    return _result("succeeded")


def _scan(ctx: ExecContext, address: str, port: int) -> list[str]:
    env = clean_ssh_env(ctx.paths.root)
    argv = build_keyscan_argv(address, port)
    completed = ctx.runner(argv, env=env, timeout=8, stdin=None, cancel_event=ctx.cancel)
    if completed.cancelled:
        raise SSHushError("cancelled", "scan cancelled")
    if completed.timed_out or completed.returncode != 0:
        raise SSHushError("scan_failed", "ssh-keyscan failed")
    return _parse_keyscan(completed.stdout)


def _connect(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    _exact(payload, {"action", "dry_run", "policy_hash", "checks"})
    checks = payload["checks"]
    if not isinstance(checks, list) or not checks:
        raise SSHushError("payload_schema", "connect check list is empty")
    policy, discovery, routes = _policy(ctx, [str(item.get("address", "")) for item in checks])
    _require_policy(payload, policy)
    outcomes: list[str] = []
    for check in checks:
        if ctx.cancel.is_set() or ctx.jobs.cancel_requested(ctx.job_id):
            return _result("cancelled", "cancelled", "cancelled")
        outcomes.append(_one_connect(ctx, check, policy, discovery, routes))
        if outcomes[-1] == "cancelled":
            return _result("cancelled", "cancelled", "cancelled")
    if all(item == "verified" for item in outcomes):
        return _result("succeeded")
    if any(item == "verified" for item in outcomes) and any(item != "verified" for item in outcomes):
        return _result("partial", "partial", "only some directed checks succeeded")
    return _result("failed", "connect_failed", "no directed check succeeded")


def _one_connect(
    ctx: ExecContext,
    check: dict[str, Any],
    policy: Policy,
    discovery: Discovery,
    routes: list[MainRoute],
) -> str:
    expected = {
        "src_device_id",
        "dst_device_id",
        "endpoint_id",
        "address",
        "port",
        "username",
        "identity_key_id",
        "host_alias",
        "resolved_addresses",
    }
    _exact(check, expected)
    source = ctx.inventory.get_device(str(check["src_device_id"]))
    if source["origin"] != "local":
        raise SSHushError(
            "not_local_origin",
            "this process only measures links that start at the designated local machine",
        )
    device = ctx.inventory.get_device(str(check["dst_device_id"]))
    endpoint = _endpoint(device, str(check["endpoint_id"]))
    identity = device.get("identity")
    if identity is None or endpoint["hostkey_status"] != "hostkey_pinned":
        raise SSHushError("host_key_not_pinned", "refusing to connect without a pinned host key")
    if alias_for(device["id"]) != check["host_alias"]:
        raise SSHushError("preview_mismatch", "host alias changed")
    if device["ssh_username"] != check["username"]:
        raise SSHushError("preview_mismatch", "username changed")
    addresses = device.get("identity_addresses") or []
    match = next((item for item in addresses if item["endpoint_id"] == check["endpoint_id"]), None)
    if match is None or match["address"] != check["address"] or int(match["port"]) != int(check["port"]):
        raise SSHushError("preview_mismatch", "pinned address changed")
    resolution = resolve_and_pin(
        str(endpoint["host"]),
        int(check["port"]),
        policy,
        discovery,
        routes,
        family=str(endpoint["family_preference"]),
        interface_preference=str(endpoint["interface_preference"]),
        resolver=ctx.resolver,
        expected_addresses=tuple(check["resolved_addresses"]),
        expected_pin=str(check["address"]),
    )
    decision = evaluate_address(
        resolution.pinned,
        policy,
        discovery,
        routes,
        interface_preference=str(endpoint["interface_preference"]),
    )
    if not decision.allowed:
        ctx.inventory.upsert_link(
            str(check["src_device_id"]), str(check["dst_device_id"]), "untested", decision.reason
        )
        return "denied"
    if not check["identity_key_id"]:
        raise SSHushError("identity_required", "select a purpose-specific identity before connecting")
    identity_record = ctx.inventory.get_user_key(str(check["identity_key_id"]))
    identity_file = _identity_file(ctx, str(check["identity_key_id"]))
    encrypted = bool(identity_record["has_passphrase"])
    if encrypted and not ctx.passphrase:
        raise SSHushError(
            "encrypted_identity",
            "this key has a passphrase; unlock it in the foreground check. The background queue cannot store it",
        )
    cfg_dir, config = allocate_client_config(
        ctx.paths.known_hosts, identity_file, batch_mode=not encrypted
    )
    try:
        argv = build_ssh_argv(
            address=resolution.pinned,
            port=int(check["port"]),
            user=str(check["username"]),
            config_path=config,
            host_alias_value=str(check["host_alias"]),
            bind_address=_bind_address(discovery, decision.interface, resolution.pinned),
            remote_command="echo sshush-ok",
            batch_mode=not encrypted,
        )
        if "StrictHostKeyChecking=no" in argv or "accept-new" in " ".join(argv):
            raise SSHushError("unsafe_argv", "refusing to run an unsafe ssh command")
        completed = _run_ssh(ctx, argv, encrypted=encrypted, identity_file=identity_file, timeout=12)
    finally:
        release_client_config(cfg_dir)
    if completed.cancelled:
        ctx.inventory.upsert_link(
            str(check["src_device_id"]), str(check["dst_device_id"]), "untested", "cancelled"
        )
        return "cancelled"
    if completed.timed_out:
        ctx.inventory.upsert_link(
            str(check["src_device_id"]), str(check["dst_device_id"]), "offline", "timeout"
        )
        return "offline"
    if completed.returncode == 0 and completed.stdout == CONNECT_MARK:
        ctx.inventory.upsert_link(
            str(check["src_device_id"]), str(check["dst_device_id"]), "verified", "measured"
        )
        return "verified"
    ctx.inventory.upsert_link(
        str(check["src_device_id"]),
        str(check["dst_device_id"]),
        "failed",
        _failure_detail(completed.returncode, completed.stderr),
    )
    return "failed"


def _failure_detail(returncode: int, stderr: bytes) -> str:
    """A short reason from fixed OpenSSH messages. Raw stderr is not stored."""
    text = (stderr or b"").decode("utf-8", "replace").lower()
    for needle, reason in (
        ("host key verification failed", "host key does not match the pin"),
        ("remote host identification has changed", "host key does not match the pin"),
        ("permission denied", "authentication refused (key not accepted or wrong passphrase)"),
        ("connection refused", "connection refused"),
        ("no route to host", "no route to host"),
        ("connection timed out", "connection timed out"),
        ("connection closed", "connection closed by the host"),
    ):
        if needle in text:
            return f"{reason}, exit {returncode}"
    return f"exit {returncode}"


def _fetch(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    _exact(
        payload,
        {
            "action",
            "dry_run",
            "policy_hash",
            "device_id",
            "endpoint_id",
            "address",
            "port",
            "username",
            "identity_key_id",
            "fingerprint",
        },
    )
    policy, discovery, routes = _policy(ctx, [str(payload["address"])])
    _require_policy(payload, policy)
    device = ctx.inventory.get_device(str(payload["device_id"]))
    identity = device.get("identity")
    if identity is None or identity["fingerprint"] != payload["fingerprint"]:
        raise SSHushError("host_key_not_pinned", "fetch requires the approved host-key fingerprint")
    endpoint = _endpoint(device, str(payload["endpoint_id"]))
    if endpoint["hostkey_status"] != "hostkey_pinned":
        raise SSHushError("host_key_not_pinned", "endpoint host key is not pinned")
    if device["ssh_username"] != payload["username"] or int(endpoint["port"]) != int(payload["port"]):
        raise SSHushError("preview_mismatch", "username or port changed after approval")
    addresses = device.get("identity_addresses") or []
    match = next((item for item in addresses if item["endpoint_id"] == payload["endpoint_id"]), None)
    if match is None or match["address"] != payload["address"] or int(match["port"]) != int(payload["port"]):
        raise SSHushError("preview_mismatch", "fetch address is not the pinned endpoint address")
    resolution = resolve_and_pin(
        str(endpoint["host"]),
        int(payload["port"]),
        policy,
        discovery,
        routes,
        family=str(endpoint["family_preference"]),
        interface_preference=str(endpoint["interface_preference"]),
        resolver=ctx.resolver,
        expected_pin=str(payload["address"]),
    )
    decision = evaluate_address(
        resolution.pinned,
        policy,
        discovery,
        routes,
        interface_preference=str(endpoint["interface_preference"]),
    )
    if not decision.allowed:
        raise SSHushError("policy_denied", decision.reason)
    identity_file, encrypted = _prepared_identity(ctx, str(payload["identity_key_id"]))
    cfg_dir, config = allocate_client_config(
        ctx.paths.known_hosts, identity_file, batch_mode=not encrypted
    )
    try:
        argv = build_fetch_argv(
        address=resolution.pinned,
        port=int(payload["port"]),
        user=str(payload["username"]),
        config_path=config,
        host_alias_value=alias_for(device["id"]),
        bind_address=_bind_address(discovery, decision.interface, resolution.pinned),
        batch_mode=not encrypted,
        )
        completed = _run_ssh(ctx, argv, encrypted=encrypted, identity_file=identity_file, timeout=12)
    finally:
        release_client_config(cfg_dir)
    if completed.cancelled:
        return _result("cancelled", "cancelled", "cancelled")
    if completed.timed_out or completed.returncode != 0:
        return _result("failed", "fetch_failed", "remote public key was not read")
    text = completed.stdout.decode("utf-8", errors="replace").strip()
    parsed = parse_public_key(text)
    ctx.jobs.event(ctx.job_id, "info", f"fetched {parsed.fingerprint}")
    return _result("succeeded")


def _local_keys(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    _exact(payload, {"action", "dry_run", "policy_hash", "dst_device_id", "user_key_id", "fingerprint"})
    key = ctx.inventory.get_user_key(str(payload["user_key_id"]))
    parsed = parse_public_key(str(key["public_text"]))
    if parsed.fingerprint != payload["fingerprint"]:
        raise SSHushError("fingerprint_mismatch", "key fingerprint changed")
    path = ctx.paths.authorized_dir / str(payload["dst_device_id"])
    status = update_authorized_keys(path, parsed.text, allowed_root=ctx.paths.root)
    ctx.inventory.add_grant(
        str(payload["dst_device_id"]),
        str(payload["dst_device_id"]),
        str(payload["user_key_id"]),
        "applied",
        ctx.job_id,
    )
    return _result("succeeded", None, status)


def _remote_keys(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    _exact(
        payload,
        {
            "action",
            "dry_run",
            "policy_hash",
            "src_device_id",
            "dst_device_id",
            "endpoint_id",
            "user_key_id",
            "fingerprint",
            "address",
            "port",
            "username",
            "identity_key_id",
        },
    )
    policy, discovery, routes = _policy(ctx, [str(payload["address"])])
    _require_policy(payload, policy)
    device = ctx.inventory.get_device(str(payload["dst_device_id"]))
    identity = device.get("identity")
    if (
        identity is None
        or device["endpoints"]
        and _endpoint(device, str(payload["endpoint_id"]))["hostkey_status"] != "hostkey_pinned"
    ):
        raise SSHushError("host_key_not_pinned", "remote install requires a pinned host key")
    decision = evaluate_address(str(payload["address"]), policy, discovery, routes)
    if not decision.allowed:
        raise SSHushError("policy_denied", decision.reason)
    user_key = ctx.inventory.get_user_key(str(payload["user_key_id"]))
    parsed = parse_public_key(str(user_key["public_text"]))
    if parsed.fingerprint != payload["fingerprint"]:
        raise SSHushError("fingerprint_mismatch", "public key fingerprint changed")
    identity_file = _identity_file(ctx, str(payload["identity_key_id"]))
    cfg_dir, config = allocate_client_config(ctx.paths.known_hosts, identity_file, batch_mode=True)
    try:
        argv = build_install_argv(
            address=str(payload["address"]),
            port=int(payload["port"]),
            user=str(payload["username"]),
            config_path=config,
            host_alias_value=alias_for(device["id"]),
            bind_address=_bind_address(discovery, decision.interface, str(payload["address"])),
        )
        if parsed.text in " ".join(argv):
            raise SSHushError("unsafe_argv", "public key must travel on stdin, not argv")
        completed = ctx.runner(
            argv,
            env=clean_ssh_env(ctx.paths.root),
            timeout=15,
            stdin=(parsed.text + "\n").encode("utf-8"),
            cancel_event=ctx.cancel,
        )
    finally:
        release_client_config(cfg_dir)
    if completed.cancelled:
        ctx.inventory.add_grant(
            str(payload["src_device_id"]),
            str(payload["dst_device_id"]),
            str(payload["user_key_id"]),
            "cancelled",
            ctx.job_id,
        )
        return _result("cancelled", "cancelled", "cancelled")
    text = completed.stdout.decode("utf-8", errors="replace").strip()
    if completed.returncode == 0 and text in {"installed", "present"}:
        ctx.inventory.add_grant(
            str(payload["src_device_id"]),
            str(payload["dst_device_id"]),
            str(payload["user_key_id"]),
            "applied",
            ctx.job_id,
        )
        return _result("succeeded", None, text)
    ctx.inventory.add_grant(
        str(payload["src_device_id"]),
        str(payload["dst_device_id"]),
        str(payload["user_key_id"]),
        "failed",
        ctx.job_id,
    )
    return _result("failed", "remote_install_failed", "remote authorized_keys update failed")


def ssh_available() -> str:
    return ssh_bin()
