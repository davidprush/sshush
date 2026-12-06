"""Stage 2 SSH actions. Every one rebuilds its command from checked fields.

A stored command string is ignored. The runner is not called until the source
is the local machine, the remote address is the pinned one, and policy allows it.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from sshush.dnsguard import resolve_and_pin
from sshush.errors import SSHushError
from sshush.executors import (
    ExecContext,
    _bind_address,
    _endpoint,
    _exact,
    _policy,
    _prepared_identity,
    _require_policy,
    _result,
    _run_ssh,
)
from sshush.ops import brew as brewop
from sshush.ops import hostcfg
from sshush.ops import metrics as metricsop
from sshush.ops import sync as syncop
from sshush.policy import evaluate_address
from sshush.ssh import allocate_client_config, build_ssh_argv, clean_ssh_env, release_client_config
from sshush.ssh import host_alias as alias_for

_SYNC_KEYS = {
    "action",
    "dry_run",
    "policy_hash",
    "src_device_id",
    "device_id",
    "endpoint_id",
    "address",
    "port",
    "username",
    "identity_key_id",
    "host_alias",
    "resolved_addresses",
    "local_path",
    "remote_path",
    "direction",
    "includes",
    "excludes",
    "delete",
    "conflict",
    "allow_secrets",
    "itemize_sha256",
    "content_sha256",
}
_READ_KEYS = {
    "action",
    "dry_run",
    "policy_hash",
    "src_device_id",
    "device_id",
    "endpoint_id",
    "address",
    "port",
    "username",
    "identity_key_id",
    "host_alias",
    "resolved_addresses",
}


def _local_src(local_path: Path, payload: dict[str, Any]) -> str:
    """A trailing slash on the approved local path means "the folder's contents" (0.6 assignments)."""
    return str(local_path) + ("/" if str(payload["local_path"]).endswith("/") else "")


def itemize_sync(ctx: ExecContext, payload: dict[str, Any]) -> str:
    """Run rsync --dry-run and return stdout. Does not copy files."""
    local_path = syncop.local_directory(str(payload["local_path"]), must_exist=payload["direction"] == "push")
    remote_path = syncop.validate_path(str(payload["remote_path"]))
    binary = syncop.which_rsync()
    if not binary:
        raise SSHushError("rsync_missing", "rsync is not available")
    code, version_text, _err = _local_capture([binary, "--version"])
    cap = syncop.rsync_capability(version_text if code == 0 else "")
    if not cap["supported"]:
        raise SSHushError("rsync_unsupported", str(cap["reason"]))
    _require_remote_rsync(ctx, payload)
    _device, _ep, resolution, _decision, _discovery, identity_file, encrypted = _remote(ctx, payload)
    bridge = Path(tempfile.mkdtemp(prefix="sshush-rsh-", dir="/tmp"))
    cfg_dir: Path | None = None
    try:
        os.chmod(bridge, 0o700)
        cfg_dir, config = allocate_client_config(
            ctx.paths.known_hosts, identity_file, batch_mode=not encrypted
        )
        wrapper = syncop.write_ssh_wrapper(
            bridge,
            _ssh_bin(),
            config,
            batch_mode=not encrypted,
            host_alias=str(payload["host_alias"]),
            port=int(payload["port"]),
            bind_address=_bind_address(_discovery, _decision.interface, resolution.pinned),
        )
        remote_spec = syncop.remote_spec(str(payload["username"]), resolution.pinned, remote_path)
        source, dest = (_local_src(local_path, payload), remote_spec) if payload["direction"] == "push" else (remote_spec, str(local_path))
        argv = syncop.build_rsync_argv(
            binary=binary,
            dry_run=True,
            delete=bool(payload["delete"]),
            conflict=str(payload.get("conflict", "update")),
            includes=list(payload["includes"]),
            excludes=list(payload["excludes"]),
            source=source,
            destination=dest,
            rsh=str(wrapper),
            protect_args=bool(cap["protect_args"]),
            allow_secrets=bool(payload["allow_secrets"]),
        )
        if "--dry-run" not in argv:
            raise SSHushError("unsafe_argv", "preview lost --dry-run")
        completed = _run_tool(ctx, argv, encrypted, identity_file, config)
    finally:
        shutil.rmtree(bridge, ignore_errors=True)
        if cfg_dir is not None:
            release_client_config(cfg_dir)
    if completed.cancelled:
        raise SSHushError("cancelled", "cancelled")
    if completed.returncode != 0:
        raise SSHushError("sync_preview_failed", "rsync --dry-run failed")
    return str(completed.stdout.decode("utf-8", errors="replace"))


def dispatch(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None] | None:
    action = str(payload.get("action", ""))
    if action == "brew.install":
        return _result("blocked", "brew_network_unscoped", brewop.network_block_reason())
    if action == "sync.apply":
        return _sync(ctx, payload)
    if action == "sync.batch":
        return _sync_batch(ctx, payload)
    if action == "brew.inventory":
        return _brew_inventory(ctx, payload)
    if action == "brew.compare":
        return _brew_compare(ctx, payload)
    if action == "hostcfg.read":
        return _host_read(ctx, payload)
    if action == "hostcfg.transfer":
        return _host_transfer(ctx, payload)
    if action == "metrics.collect":
        return _metrics(ctx, payload)
    if action == "metrics.fleet":
        return _metrics_fleet(ctx, payload)
    return None


def _remote(ctx: ExecContext, payload: dict[str, Any]) -> Any:
    device, endpoint, resolution, decision, discovery = _remote_target(ctx, payload)
    identity_file, encrypted = _prepared_identity(ctx, str(payload["identity_key_id"]))
    return device, endpoint, resolution, decision, discovery, identity_file, encrypted


def _remote_target(ctx: ExecContext, payload: dict[str, Any]) -> Any:
    """Every remote check except the identity: local source, pinned key, pinned address, policy."""
    policy, discovery, routes = _policy(ctx, [str(payload.get("address", ""))])
    _require_policy(payload, policy)
    source = ctx.inventory.get_device(str(payload["src_device_id"]))
    if source["origin"] != "local":
        raise SSHushError("not_local_origin", "SSH starts only from the device marked as this machine")
    device = ctx.inventory.get_device(str(payload["device_id"]))
    endpoint = _endpoint(device, str(payload["endpoint_id"]))
    if device["origin"] == "local":
        raise SSHushError("not_remote_target", "this read is local; SSH was not used")
    identity = device.get("identity")
    if identity is None or endpoint["hostkey_status"] != "hostkey_pinned":
        raise SSHushError("host_key_not_pinned", "the remote host key is not pinned")
    if alias_for(device["id"]) != payload.get("host_alias"):
        raise SSHushError("preview_mismatch", "host alias changed")
    if device["ssh_username"] != payload["username"] or int(endpoint["port"]) != int(payload["port"]):
        raise SSHushError("preview_mismatch", "username or port changed")
    addresses = device.get("identity_addresses") or []
    match = next((item for item in addresses if item["endpoint_id"] == payload["endpoint_id"]), None)
    if match is None or match["address"] != payload["address"]:
        raise SSHushError("preview_mismatch", "address is not the pinned endpoint address")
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
        expected_addresses=tuple(payload.get("resolved_addresses") or ()),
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
    return device, endpoint, resolution, decision, discovery


def _ssh_stdout(
    ctx: ExecContext, payload: dict[str, Any], command: str, *, stdin: bytes | None = None
) -> str:
    if command not in _fixed_commands():
        raise SSHushError("unsafe_command", "refusing a command that is not a fixed stage 2 read")
    _device, _endpoint_row, resolution, decision, discovery, identity_file, encrypted = _remote(ctx, payload)
    cfg_dir, config = allocate_client_config(
        ctx.paths.known_hosts, identity_file, batch_mode=not encrypted
    )
    try:
        argv = build_ssh_argv(
            address=resolution.pinned,
            port=int(payload["port"]),
            user=str(payload["username"]),
            config_path=config,
            host_alias_value=str(payload["host_alias"]),
            bind_address=_bind_address(discovery, decision.interface, resolution.pinned),
            remote_command=command,
            batch_mode=not encrypted,
        )
        completed = _run_ssh(
            ctx, argv, encrypted=encrypted, identity_file=identity_file, timeout=12, stdin=stdin
        )
    finally:
        release_client_config(cfg_dir)
    if completed.cancelled:
        raise SSHushError("cancelled", "the ssh process group was signalled")
    if completed.timed_out or completed.returncode != 0:
        text = completed.stderr.decode("utf-8", errors="replace")
        if "permission" in text.lower():
            raise SSHushError("permission", "the remote command was not permitted")
        raise SSHushError("remote_read_failed", "the remote read did not succeed")
    return str(completed.stdout.decode("utf-8", errors="replace"))


def _require_remote_rsync(ctx: ExecContext, payload: dict[str, Any]) -> None:
    """Refuse the copy unless the remote rsync binary itself is new enough."""
    text = _ssh_stdout(ctx, payload, "rsync --version")
    cap = syncop.rsync_capability(text)
    if not cap["supported"]:
        raise SSHushError(
            "rsync_unsupported",
            "remote rsync " + str(cap["reason"]) + " A newer local rsync is not a substitute, and there is no older-shell fallback.",
        )


# Constant remote classifier. The path is base64 on stdin and is never interpolated.
_DEST_KIND = (
    "python3 -c '"
    "import base64,os,stat,sys\n"
    "raw=base64.b64decode(sys.stdin.buffer.readline().strip())\n"
    "def kind(p):\n"
    "    if (not p.startswith(b\"/\")) or (b\"\\x00\" in p) or (b\"\\n\" in p):\n"
    "        return \"other\"\n"
    "    try:\n"
    "        st=os.lstat(p)\n"
    "    except FileNotFoundError:\n"
    "        return \"missing\"\n"
    "    if stat.S_ISLNK(st.st_mode):\n"
    "        return \"symlink\"\n"
    "    if stat.S_ISREG(st.st_mode):\n"
    "        return \"regular\"\n"
    "    return \"other\"\n"
    "print(kind(raw))\n'"
)


def _fixed_commands() -> set[str]:
    return {
        *metricsop.LINUX_COMMANDS,
        *metricsop.DARWIN_COMMANDS,
        "uname -s",
        "uname -srm",
        "hostname",
        "date +%Z",
        "sw_vers",
        "rsync --version",
        _DEST_KIND,
        " ".join(brewop.FORMULA_ARGV),
        " ".join(brewop.CASK_ARGV),
        " ".join(brewop.PREFIX_ARGV),
    }


def _local_capture(argv: list[str]) -> tuple[int, str, str]:
    try:
        proc = __import__("subprocess").run(
            argv, check=False, capture_output=True, text=True, timeout=8, stdin=__import__("subprocess").DEVNULL
        )
    except (OSError, __import__("subprocess").TimeoutExpired) as exc:
        return 127, "", str(exc)
    return proc.returncode, proc.stdout, proc.stderr


def _sync(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    # 0.6 sync assignments add one key: the per-run --backup-dir used for revert.
    _exact(payload, _SYNC_KEYS | ({"backup_dir"} if "backup_dir" in payload else set()))
    backup_dir = payload.get("backup_dir")
    if payload["direction"] not in {"push", "pull"}:
        raise SSHushError("payload_schema", "direction must be push or pull")
    if payload["delete"] not in {True, False} or payload["allow_secrets"] not in {True, False}:
        raise SSHushError("payload_schema", "delete and allow_secrets must be booleans")
    local_path = syncop.local_directory(str(payload["local_path"]), must_exist=payload["direction"] == "push")
    remote_path = syncop.validate_path(str(payload["remote_path"]))
    includes = syncop.validate_patterns(list(payload["includes"]))
    excludes = syncop.validate_patterns(list(payload["excludes"]))
    binary = syncop.which_rsync()
    if not binary:
        return _result("failed", "rsync_missing", "rsync is not available")
    code, version_text, _err = _local_capture([binary, "--version"])
    cap = syncop.rsync_capability(version_text if code == 0 else "")
    if not cap["supported"]:
        return _result("failed", "rsync_unsupported", str(cap["reason"]))
    if payload["conflict"] not in {"update", "skip"}:
        return _result("failed", "payload_schema", "conflict must be update or skip")
    try:
        _require_remote_rsync(ctx, payload)
    except SSHushError as exc:
        return _result("failed", exc.code, exc.message)
    _device, _ep, resolution, _decision, _discovery, identity_file, encrypted = _remote(ctx, payload)
    from sshush.fsutil import exclusive_lock

    with exclusive_lock(ctx.paths.root / "sync.lock"):
        bridge = Path(tempfile.mkdtemp(prefix="sshush-rsh-", dir="/tmp"))
        cfg_dir: Path | None = None
        try:
            os.chmod(bridge, 0o700)
            cfg_dir, config = allocate_client_config(
                ctx.paths.known_hosts, identity_file, batch_mode=not encrypted
            )
            wrapper = syncop.write_ssh_wrapper(
                bridge,
                _ssh_bin(),
                config,
                batch_mode=not encrypted,
                host_alias=str(payload["host_alias"]),
                port=int(payload["port"]),
                bind_address=_bind_address(_discovery, _decision.interface, resolution.pinned),
            )
            remote_spec = syncop.remote_spec(str(payload["username"]), resolution.pinned, remote_path)
            source, dest = (_local_src(local_path, payload), remote_spec) if payload["direction"] == "push" else (remote_spec, str(local_path))
            dry_argv = syncop.build_rsync_argv(
                binary=binary,
                dry_run=True,
                delete=bool(payload["delete"]),
                conflict=str(payload["conflict"]),
                includes=includes,
                excludes=excludes,
                source=source,
                destination=dest,
                rsh=str(wrapper),
                protect_args=bool(cap["protect_args"]),
                allow_secrets=bool(payload["allow_secrets"]),
            )
            dry = _run_tool(ctx, dry_argv, encrypted, identity_file, config)
            if dry.cancelled:
                return _result("cancelled", "cancelled", "cancelled. rsync does not roll back files already copied")
            if dry.timed_out or dry.returncode != 0:
                return _result(
                    "failed",
                    "sync_preview_failed",
                    "the dry-run did not succeed, so the copy was not started",
                )
            digest = syncop.itemize_digest(dry.stdout.decode("utf-8", errors="replace"))
            if digest != payload["itemize_sha256"]:
                return _result("failed", "plan_drift", "the file listing changed after the preview; the approval expired")
            if syncop.content_checksum(local_path) != payload["content_sha256"]:
                return _result(
                    "failed",
                    "plan_drift",
                    "file contents changed after the preview. The itemize line can stay the same when only bytes change.",
                )
            _remote(ctx, payload)
            live_argv = syncop.build_rsync_argv(
                backup_dir=str(backup_dir) if backup_dir else None,
                binary=binary,
                dry_run=False,
                delete=bool(payload["delete"]),
                conflict=str(payload["conflict"]),
                includes=includes,
                excludes=excludes,
                source=source,
                destination=dest,
                rsh=str(wrapper),
                protect_args=bool(cap["protect_args"]),
                allow_secrets=bool(payload["allow_secrets"]),
            )
            live = _run_tool(ctx, live_argv, encrypted, identity_file, config)
        finally:
            shutil.rmtree(bridge, ignore_errors=True)
            if cfg_dir is not None:
                release_client_config(cfg_dir)
    if live.cancelled:
        return _result("cancelled", "cancelled", "cancelled. rsync does not roll back files already copied")
    if live.returncode != 0:
        return _result("failed", "sync_failed", "rsync failed. files already copied were not rolled back")
    return _result("succeeded", None, "rsync finished. this is not a transaction and there is no rollback")


def _run_tool(ctx: ExecContext, argv: list[str], encrypted: bool, identity_file: Path, config: Path) -> Any:
    from sshush.ssh import PassphraseAskpass, retarget_identity_file

    env = clean_ssh_env(ctx.paths.root)
    askpass = None
    if encrypted:
        if not ctx.passphrase:
            raise SSHushError("encrypted_identity", "enter the key passphrase in the foreground. It is not queued")
        askpass = PassphraseAskpass(str(ctx.passphrase), identity_file)
        retarget_identity_file(config, askpass.presented)
        env.update(askpass.child_env())
    try:
        return ctx.runner(argv, env=env, timeout=20, stdin=None, cancel_event=ctx.cancel)
    finally:
        if askpass is not None:
            askpass.close()


def _ssh_bin() -> str:
    from sshush.ssh import ssh_bin

    return ssh_bin()


def _brew_inventory(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    _exact(payload, _READ_KEYS)
    device = ctx.inventory.get_device(str(payload["device_id"]))
    if device["origin"] == "local":
        if payload["src_device_id"] != payload["device_id"]:
            raise SSHushError("not_local_origin", "a local inventory does not SSH anywhere")
        binary = os.environ.get("SSHUSH_BREW") or shutil.which("brew")
        if not binary:
            return _result("failed", "brew_missing", "Homebrew is not installed here")
        text = ""
        for args in (brewop.FORMULA_ARGV, brewop.CASK_ARGV):
            code, out, err = _local_capture([binary, *args[1:]])
            if code != 0 and "command not found" in err.lower():
                return _result("failed", "brew_missing", "Homebrew is not installed here")
            text += out
        ctx.jobs.event(ctx.job_id, "info", f"brew inventory {len(brewop.parse_list(text))} packages")
        return _result("succeeded", None, text[:4000])
    chunks = []
    for command in (" ".join(brewop.FORMULA_ARGV), " ".join(brewop.CASK_ARGV), " ".join(brewop.PREFIX_ARGV)):
        try:
            chunks.append(_ssh_stdout(ctx, payload, command))
        except SSHushError as exc:
            if exc.code in {"not_local_origin", "preview_mismatch", "policy_denied", "host_key_not_pinned"}:
                raise
            return _result("failed", exc.code, exc.message)
    return _result("succeeded", None, "\n".join(chunks)[:4000])


def _host_read(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    _exact(payload, _READ_KEYS | {"category"})
    policy = hostcfg.category_policy(str(payload["category"]))
    if policy["transfer"]:
        return _result("failed", "category_readonly", "use the transfer action for a file category")
    device = ctx.inventory.get_device(str(payload["device_id"]))
    if device["origin"] == "local":
        code, uname, _err = _local_capture(["uname", "-srm"])
        host_code, hostname, _ = _local_capture(["hostname"])
        zone_code, zone, _ = _local_capture(["date", "+%Z"])
        sw = ""
        if uname.split(" ", 1)[0] == "Darwin":
            _code, sw, _ = _local_capture(["sw_vers"])
        else:
            sw = ""
        parsed = hostcfg.parse_identity(uname if code == 0 else "", sw, hostname if host_code == 0 else "")
        parsed["timezone"] = hostcfg.parse_timezone(zone if zone_code == 0 else "")
        if parsed["platform_state"] != "darwin":
            parsed["sw_vers"] = "not_darwin"
        ctx.jobs.event(ctx.job_id, "info", f"host report {parsed['platform_state']}")
        return _result("succeeded", None, str(parsed))
    uname = _ssh_stdout(ctx, payload, "uname -srm")
    hostname = _ssh_stdout(ctx, payload, "hostname")
    zone = _ssh_stdout(ctx, payload, "date +%Z")
    sw = ""
    if uname.split(" ", 1)[0] == "Darwin":
        sw = _ssh_stdout(ctx, payload, "sw_vers")
    parsed = hostcfg.parse_identity(uname, sw, hostname)
    parsed["timezone"] = hostcfg.parse_timezone(zone)
    if parsed["platform_state"] != "darwin":
        parsed["sw_vers"] = "not_darwin"
    return _result("succeeded", None, str(parsed))


_TRANSFER_KEYS = _READ_KEYS | {
    "category",
    "basename",
    "local_file",
    "remote_file",
    "direction",
    "content_sha256",
    "itemize_sha256",
    "backup_path",
}


def _checked_backup(ctx: ExecContext, payload: dict[str, Any]) -> Path:
    backup = Path(syncop.validate_path(str(payload["backup_path"])))
    root = ctx.paths.root / "config-backups"
    if backup.name != ".editorconfig":
        raise SSHushError("backup_path", "the backup file must be named .editorconfig")
    if root.is_symlink() or (backup.parent.exists() and backup.parent.is_symlink()):
        raise SSHushError("symlink_refused", "the backup directory is a symlink")
    try:
        backup.resolve().relative_to(root.resolve())
    except ValueError as exc:
        raise SSHushError("backup_path", "the backup must stay under config-backups") from exc
    if backup.exists() or backup.is_symlink():
        raise SSHushError("backup_exists", "refusing to clobber an existing backup")
    backup.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(backup.parent, 0o700)
    if backup.parent.is_symlink():
        raise SSHushError("symlink_refused", "the backup directory is a symlink")
    return backup


def _destination_kind(ctx: ExecContext, payload: dict[str, Any], remote_file: str) -> str:
    """Classify the remote destination. The path travels as base64 stdin, not in the command."""
    import base64

    if remote_file.encode("utf-8") in _DEST_KIND.encode("utf-8"):
        raise SSHushError("unsafe_command", "the destination path leaked into the remote command")
    encoded = base64.b64encode(remote_file.encode("utf-8")) + b"\n"
    text = _ssh_stdout(ctx, payload, _DEST_KIND, stdin=encoded).strip()
    if text not in {"missing", "symlink", "regular", "other"}:
        raise SSHushError("remote_read_failed", "destination check did not return a known kind")
    return text


def _copy_one(ctx: ExecContext, payload: dict[str, Any], source: str, dest: str) -> dict[str, str | None]:
    """One live single-file rsync. The ssh config is private to this process."""
    binary = syncop.which_rsync()
    if not binary:
        return _result("failed", "rsync_missing", "rsync is not available")
    code, version_text, _err = _local_capture([binary, "--version"])
    cap = syncop.rsync_capability(version_text if code == 0 else "")
    if not cap["supported"]:
        return _result("failed", "rsync_unsupported", str(cap["reason"]))
    try:
        _require_remote_rsync(ctx, payload)
    except SSHushError as exc:
        return _result("failed", exc.code, exc.message)
    _device, _ep, resolution, decision, discovery, identity_file, encrypted = _remote(ctx, payload)
    bridge = Path(tempfile.mkdtemp(prefix="sshush-rsh-", dir="/tmp"))
    cfg_dir: Path | None = None
    try:
        os.chmod(bridge, 0o700)
        cfg_dir, config = allocate_client_config(
            ctx.paths.known_hosts, identity_file, batch_mode=not encrypted
        )
        wrapper = syncop.write_ssh_wrapper(
            bridge,
            _ssh_bin(),
            config,
            batch_mode=not encrypted,
            host_alias=str(payload["host_alias"]),
            port=int(payload["port"]),
            bind_address=_bind_address(discovery, decision.interface, resolution.pinned),
        )
        argv = syncop.build_rsync_argv(
            binary=binary,
            dry_run=False,
            delete=False,
            includes=[],
            excludes=[],
            source=source,
            destination=dest,
            rsh=str(wrapper),
            protect_args=True,
            allow_secrets=False,
        )
        live = _run_tool(ctx, argv, encrypted, identity_file, config)
    finally:
        shutil.rmtree(bridge, ignore_errors=True)
        if cfg_dir is not None:
            release_client_config(cfg_dir)
    if live.cancelled:
        return _result("cancelled", "cancelled", "cancelled. rsync does not roll back a partial copy")
    if live.returncode != 0 or live.timed_out:
        return _result("failed", "sync_failed", "the config copy did not succeed")
    return _result("succeeded", None, "copied")


def _host_transfer(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    """Copy only `.editorconfig`. Back up the destination file before replacing it."""
    _exact(payload, _TRANSFER_KEYS)
    policy = hostcfg.category_policy(str(payload["category"]))
    if not policy["transfer"] or payload["basename"] != ".editorconfig":
        return _result("blocked", "category_readonly", "only .editorconfig can be transferred")
    if payload["direction"] not in {"push", "pull"}:
        return _result("failed", "payload_schema", "direction must be push or pull")
    local_file = Path(syncop.validate_path(str(payload["local_file"])))
    remote_file = syncop.validate_path(str(payload["remote_file"]))
    if local_file.name != ".editorconfig" or not remote_file.endswith("/.editorconfig"):
        return _result("blocked", "category_readonly", "the path is not the whitelisted basename")
    try:
        backup = _checked_backup(ctx, payload)
        _device, _ep, resolution, _decision, _discovery, _identity, _encrypted = _remote(ctx, payload)
        remote_side = syncop.remote_spec(str(payload["username"]), resolution.pinned, remote_file)
    except SSHushError as exc:
        return _result("failed", exc.code, exc.message)
    had_backup = False
    absent_note = ""
    if payload["direction"] == "pull":
        if local_file.is_symlink():
            return _result("failed", "symlink_refused", "the local destination is a symlink and was not replaced")
        if local_file.exists() and not local_file.is_file():
            return _result("failed", "symlink_refused", "the local destination is not a regular file")
        if local_file.is_file():
            try:
                hostcfg.backup_regular_file(local_file, backup)
            except SSHushError as exc:
                return _result("failed", exc.code, exc.message)
            had_backup = True
        else:
            absent_note = "No existing local destination file, so there is no prior-content backup."
    else:
        if syncop.file_checksum(local_file) != payload["content_sha256"]:
            return _result("failed", "plan_drift", "the config file changed after the preview")
        try:
            kind = _destination_kind(ctx, payload, remote_file)
        except SSHushError as exc:
            return _result("failed", exc.code, exc.message)
        if kind in {"symlink", "other"}:
            return _result(
                "failed",
                "symlink_refused",
                "the remote destination is not a regular file and was not replaced",
            )
        if kind == "regular":
            pulled = _copy_one(ctx, payload, remote_side, str(backup))
            if pulled["status"] != "succeeded":
                return pulled
            if backup.is_symlink() or not backup.is_file():
                if backup.is_symlink():
                    backup.unlink()
                return _result(
                    "failed",
                    "symlink_refused",
                    "the pulled destination was not a regular file and was not replaced",
                )
            had_backup = True
        elif kind == "missing":
            absent_note = "The remote destination had no file, so there is no prior-content backup."
        else:
            return _result("failed", "remote_read_failed", "destination check did not return a known kind")
    file_payload = dict(payload)
    file_payload["local_path"] = str(local_file.parent if local_file.is_file() else local_file)
    file_payload["remote_path"] = remote_file
    file_payload["includes"] = []
    file_payload["excludes"] = []
    file_payload["delete"] = False
    file_payload["allow_secrets"] = False
    file_payload["action"] = "sync.apply"
    result = _sync_files(ctx, file_payload, local_file, remote_file)
    if result["status"] != "succeeded" and had_backup and payload["direction"] == "push":
        restored = _copy_one(ctx, payload, str(backup), remote_side)
        kept = f" Previous destination bytes remain at {backup}."
        if restored["status"] == "succeeded":
            result["error_message"] = (result.get("error_message") or "") + f" Restored the previous destination from {backup}."
        else:
            result["error_message"] = (result.get("error_message") or "") + " Restore did not succeed." + kept
        return result
    if result["status"] == "succeeded" and had_backup:
        result["error_message"] = f"editorconfig copied. Previous destination bytes are at {backup}."
    elif result["status"] == "succeeded":
        result["error_message"] = absent_note or "editorconfig copied."
    return result


def itemize_file(ctx: ExecContext, payload: dict[str, Any]) -> str:
    local_file = Path(str(payload["local_file"]))
    remote_file = str(payload["remote_file"])
    binary = syncop.which_rsync()
    if not binary:
        raise SSHushError("rsync_missing", "rsync is not available")
    code, version_text, _err = _local_capture([binary, "--version"])
    cap = syncop.rsync_capability(version_text if code == 0 else "")
    if not cap["supported"]:
        raise SSHushError("rsync_unsupported", str(cap["reason"]))
    _require_remote_rsync(ctx, payload)
    _device, _ep, resolution, decision, discovery, identity_file, encrypted = _remote(ctx, payload)
    bridge = Path(tempfile.mkdtemp(prefix="sshush-rsh-", dir="/tmp"))
    cfg_dir: Path | None = None
    try:
        os.chmod(bridge, 0o700)
        cfg_dir, config = allocate_client_config(
            ctx.paths.known_hosts, identity_file, batch_mode=not encrypted
        )
        wrapper = syncop.write_ssh_wrapper(
            bridge, _ssh_bin(), config, batch_mode=not encrypted,
            host_alias=str(payload["host_alias"]), port=int(payload["port"]),
            bind_address=_bind_address(discovery, decision.interface, resolution.pinned),
        )
        remote_side = syncop.remote_spec(str(payload["username"]), resolution.pinned, remote_file)
        source, dest = (str(local_file), remote_side) if payload["direction"] == "push" else (remote_side, str(local_file))
        argv = syncop.build_rsync_argv(
            binary=binary, dry_run=True, delete=False, includes=[], excludes=[],
            source=source, destination=dest, rsh=str(wrapper), protect_args=True, allow_secrets=False,
        )
        completed = _run_tool(ctx, argv, encrypted, identity_file, config)
    finally:
        shutil.rmtree(bridge, ignore_errors=True)
        if cfg_dir is not None:
            release_client_config(cfg_dir)
    if completed.returncode != 0 or completed.timed_out:
        raise SSHushError("sync_preview_failed", "editorconfig dry-run failed")
    return str(completed.stdout.decode("utf-8", errors="replace"))


def _sync_files(ctx: ExecContext, payload: dict[str, Any], local_file: Path, remote_file: str) -> dict[str, str | None]:
    binary = syncop.which_rsync()
    if not binary:
        return _result("failed", "rsync_missing", "rsync is not available")
    code, version_text, _err = _local_capture([binary, "--version"])
    cap = syncop.rsync_capability(version_text if code == 0 else "")
    if not cap["supported"]:
        return _result("failed", "rsync_unsupported", str(cap["reason"]))
    try:
        _require_remote_rsync(ctx, payload)
    except SSHushError as exc:
        return _result("failed", exc.code, exc.message)
    _device, _ep, resolution, decision, discovery, identity_file, encrypted = _remote(ctx, payload)
    bridge = Path(tempfile.mkdtemp(prefix="sshush-rsh-", dir="/tmp"))
    cfg_dir: Path | None = None
    try:
        os.chmod(bridge, 0o700)
        cfg_dir, config = allocate_client_config(
            ctx.paths.known_hosts, identity_file, batch_mode=not encrypted
        )
        wrapper = syncop.write_ssh_wrapper(
            bridge,
            _ssh_bin(),
            config,
            batch_mode=not encrypted,
            host_alias=str(payload["host_alias"]),
            port=int(payload["port"]),
            bind_address=_bind_address(discovery, decision.interface, resolution.pinned),
        )
        remote_side = syncop.remote_spec(str(payload["username"]), resolution.pinned, remote_file)
        local_side = str(local_file)
        source, dest = (local_side, remote_side) if payload["direction"] == "push" else (remote_side, local_side)
        dry_argv = syncop.build_rsync_argv(
            binary=binary, dry_run=True, delete=False, includes=[], excludes=[],
            source=source, destination=dest, rsh=str(wrapper), protect_args=True, allow_secrets=False,
        )
        dry = _run_tool(ctx, dry_argv, encrypted, identity_file, config)
        if dry.cancelled:
            return _result("cancelled", "cancelled", "cancelled")
        if dry.timed_out or dry.returncode != 0:
            return _result("failed", "sync_preview_failed", "the config dry-run failed; the file was not replaced")
        if syncop.itemize_digest(dry.stdout.decode("utf-8", errors="replace")) != payload["itemize_sha256"]:
            return _result("failed", "plan_drift", "the config listing changed")
        _remote(ctx, payload)
        live_argv = syncop.build_rsync_argv(
            binary=binary, dry_run=False, delete=False, includes=[], excludes=[],
            source=source, destination=dest, rsh=str(wrapper), protect_args=True, allow_secrets=False,
        )
        live = _run_tool(ctx, live_argv, encrypted, identity_file, config)
    finally:
        shutil.rmtree(bridge, ignore_errors=True)
        if cfg_dir is not None:
            release_client_config(cfg_dir)
    if live.cancelled:
        return _result("cancelled", "cancelled", "cancelled. rsync does not roll back a partial copy")
    if live.returncode != 0:
        return _result("failed", "sync_failed", "config copy failed. rsync does not roll back")
    return _result("succeeded", None, "editorconfig copied. rsync does not roll back")


def _metric_freshness(exc: SSHushError) -> str:
    if exc.code == "cancelled":
        return "cancelled"
    if exc.code == "permission":
        return "permission"
    return "offline"


def _metrics(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    try:
        return _metrics_body(ctx, payload)
    except SSHushError as exc:
        freshness = _metric_freshness(exc)
        try:
            ctx.inventory.add_metric(
                str(payload["device_id"]),
                "unknown",
                freshness,
                metricsop.empty_sample("unknown", freshness, exc.message),
            )
        except SSHushError:
            pass
        return _result("cancelled" if exc.code == "cancelled" else "failed", exc.code, exc.message)


def _metrics_body(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    _exact(payload, _READ_KEYS)
    device = ctx.inventory.get_device(str(payload["device_id"]))
    if ctx.cancel.is_set():
        sample = metricsop.empty_sample("unknown", "cancelled", "cancelled before the read")
        ctx.inventory.add_metric(device["id"], "unknown", "cancelled", sample)
        return _result("cancelled", "cancelled", str(sample["detail"]))
    if device["origin"] == "local":
        if payload["src_device_id"] != payload["device_id"]:
            raise SSHushError("not_local_origin", "local metrics do not SSH")
        sample = _local_metrics()
        if ctx.cancel.is_set():
            sample = metricsop.empty_sample(
                "unknown",
                "cancelled",
                "cancelled after the local commands returned. Those commands were not killed mid-run.",
            )
    else:
        try:
            kernel = _ssh_stdout(ctx, payload, "uname -s").strip()
        except SSHushError as exc:
            freshness = _metric_freshness(exc)
            sample = metricsop.empty_sample("unknown", freshness, exc.message)
            ctx.inventory.add_metric(device["id"], "unknown", freshness, sample)
            status = "cancelled" if exc.code == "cancelled" else "failed"
            return _result(status, exc.code, exc.message)
        if kernel == "Linux":
            sample = metricsop.parse_linux(
                _ssh_stdout(ctx, payload, "cat /proc/loadavg"),
                _ssh_stdout(ctx, payload, "cat /proc/meminfo"),
                _ssh_stdout(ctx, payload, "df -P -k /"),
                _ssh_stdout(ctx, payload, "cat /proc/net/dev"),
            )
        elif kernel == "Darwin":
            sample = metricsop.parse_darwin(
                _ssh_stdout(ctx, payload, "sysctl -n hw.ncpu vm.loadavg hw.memsize"),
                _ssh_stdout(ctx, payload, "df -k /"),
                _ssh_stdout(ctx, payload, "netstat -ib"),
            )
        else:
            sample = metricsop.empty_sample("unknown", "unknown", f"no adapter for {kernel or 'empty'}")
    ctx.inventory.add_metric(device["id"], str(sample["source"]), str(sample["freshness"]), sample)
    if str(sample["freshness"]) == "cancelled":
        return _result("cancelled", "cancelled", str(sample["detail"]))
    return _result("succeeded", None, f"metrics {sample['freshness']}")


def _local_metrics() -> dict[str, object]:
    code, uname, _err = _local_capture(["uname", "-s"])
    kernel = uname.strip() if code == 0 else ""
    if kernel == "Linux":
        return metricsop.assemble_local(
            "Linux",
            Path("/proc/loadavg").read_text(encoding="utf-8", errors="replace") if Path("/proc/loadavg").is_file() else "",
            Path("/proc/meminfo").read_text(encoding="utf-8", errors="replace") if Path("/proc/meminfo").is_file() else "",
            _local_capture(["df", "-P", "-k", "/"])[1],
            Path("/proc/net/dev").read_text(encoding="utf-8", errors="replace") if Path("/proc/net/dev").is_file() else "",
        )
    if kernel == "Darwin":
        return metricsop.assemble_local(
            "Darwin",
            _local_capture(["sysctl", "-n", "hw.ncpu", "vm.loadavg", "hw.memsize"])[1],
            "",
            _local_capture(["df", "-k", "/"])[1],
            _local_capture(["netstat", "-ib"])[1],
            _local_capture(["vm_stat"])[1],
        )
    return metricsop.assemble_local(kernel, "", "", "", "")


_BATCH_KEYS = {
    "action",
    "dry_run",
    "policy_hash",
    "src_device_id",
    "local_path",
    "content_sha256",
    "batch_sha256",
    "allow_secrets",
    "clients",
}
_CLIENT_KEYS = {
    "device_id",
    "endpoint_id",
    "address",
    "port",
    "username",
    "identity_key_id",
    "host_alias",
    "resolved_addresses",
    "remote_path",
    "includes",
    "excludes",
    "delete",
    "conflict",
    "itemize_sha256",
}


def _push_one(ctx: ExecContext, single: dict[str, Any], conflict: str) -> dict[str, str | None]:
    """One local-to-remote push. Re-checks policy, then dry-run, then the copy."""
    try:
        return _sync_with_conflict(ctx, single, conflict)
    except SSHushError as exc:
        return _result("failed", exc.code, exc.message)


def _sync_with_conflict(ctx: ExecContext, payload: dict[str, Any], conflict: str) -> dict[str, str | None]:
    local_path = syncop.local_directory(str(payload["local_path"]), must_exist=True)
    remote_path = syncop.validate_path(str(payload["remote_path"]))
    if syncop.content_checksum(local_path) != payload["content_sha256"]:
        return _result("failed", "plan_drift", "local file bytes changed before this client")
    binary = syncop.which_rsync()
    if not binary:
        return _result("failed", "rsync_missing", "rsync is not available")
    code, version_text, _err = _local_capture([binary, "--version"])
    cap = syncop.rsync_capability(version_text if code == 0 else "")
    if not cap["supported"]:
        return _result("failed", "rsync_unsupported", str(cap["reason"]))
    if conflict not in {"update", "skip"}:
        return _result("failed", "payload_schema", "conflict must be update or skip")
    try:
        _require_remote_rsync(ctx, payload)
    except SSHushError as exc:
        return _result("failed", exc.code, exc.message)
    _device, _ep, resolution, decision, discovery, identity_file, encrypted = _remote(ctx, payload)
    bridge = Path(tempfile.mkdtemp(prefix="sshush-rsh-", dir="/tmp"))
    cfg_dir: Path | None = None
    try:
        os.chmod(bridge, 0o700)
        cfg_dir, config = allocate_client_config(
            ctx.paths.known_hosts, identity_file, batch_mode=not encrypted
        )
        wrapper = syncop.write_ssh_wrapper(
            bridge,
            _ssh_bin(),
            config,
            batch_mode=not encrypted,
            host_alias=str(payload["host_alias"]),
            port=int(payload["port"]),
            bind_address=_bind_address(discovery, decision.interface, resolution.pinned),
        )
        remote_side = syncop.remote_spec(str(payload["username"]), resolution.pinned, remote_path)
        source, dest = str(local_path), remote_side
        dry_argv = syncop.build_rsync_argv(
            binary=binary,
            dry_run=True,
            delete=bool(payload["delete"]),
            conflict=conflict,
            includes=list(payload["includes"]),
            excludes=list(payload["excludes"]),
            source=source,
            destination=dest,
            rsh=str(wrapper),
            protect_args=True,
            allow_secrets=bool(payload["allow_secrets"]),
        )
        dry = _run_tool(ctx, dry_argv, encrypted, identity_file, config)
        if dry.cancelled:
            return _result("cancelled", "cancelled", "cancelled")
        if dry.timed_out or dry.returncode != 0:
            return _result("failed", "sync_preview_failed", "dry-run failed for this client; it was not copied")
        if syncop.itemize_digest(dry.stdout.decode("utf-8", errors="replace")) != payload["itemize_sha256"]:
            return _result("failed", "plan_drift", "this client's listing changed")
        _remote(ctx, payload)
        live_argv = syncop.build_rsync_argv(
            binary=binary,
            dry_run=False,
            delete=bool(payload["delete"]),
            conflict=conflict,
            includes=list(payload["includes"]),
            excludes=list(payload["excludes"]),
            source=source,
            destination=dest,
            rsh=str(wrapper),
            protect_args=True,
            allow_secrets=bool(payload["allow_secrets"]),
        )
        live = _run_tool(ctx, live_argv, encrypted, identity_file, config)
    finally:
        shutil.rmtree(bridge, ignore_errors=True)
        if cfg_dir is not None:
            release_client_config(cfg_dir)
    if live.cancelled:
        return _result("cancelled", "cancelled", "cancelled. rsync does not roll back files already copied")
    if live.returncode != 0:
        return _result("failed", "sync_failed", "rsync failed for this client. earlier clients were not rolled back")
    return _result("succeeded", None, "copied")


def _sync_batch(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    _exact(payload, _BATCH_KEYS)
    clients = payload["clients"]
    if not isinstance(clients, list) or len(clients) < 2:
        return _result("failed", "payload_schema", "a batch needs at least two clients")
    source = ctx.inventory.get_device(str(payload["src_device_id"]))
    if source["origin"] != "local":
        return _result("failed", "not_local_origin", "the batch source must be this machine")
    lines: list[str] = []
    saw_ok = False
    saw_bad = False
    for index, client in enumerate(clients):
        if ctx.cancel.is_set():
            lines.append(f"{index} cancelled not started")
            saw_bad = True
            continue
        if not isinstance(client, dict) or set(client) != _CLIENT_KEYS:
            lines.append(f"{index} failed schema")
            saw_bad = True
            continue
        if client["conflict"] not in {"update", "skip"} or client["delete"] not in {True, False}:
            lines.append(f"{index} failed policy")
            saw_bad = True
            continue
        single = {
            "action": "sync.apply",
            "dry_run": False,
            "policy_hash": payload["policy_hash"],
            "src_device_id": payload["src_device_id"],
            "device_id": client["device_id"],
            "endpoint_id": client["endpoint_id"],
            "address": client["address"],
            "port": client["port"],
            "username": client["username"],
            "identity_key_id": client["identity_key_id"],
            "host_alias": client["host_alias"],
            "resolved_addresses": client["resolved_addresses"],
            "local_path": payload["local_path"],
            "remote_path": client["remote_path"],
            "direction": "push",
            "includes": client["includes"],
            "excludes": client["excludes"],
            "delete": client["delete"],
            "allow_secrets": payload["allow_secrets"],
            "itemize_sha256": client["itemize_sha256"],
            "content_sha256": payload["content_sha256"],
        }
        result = _push_one(ctx, single, str(client["conflict"]))
        lines.append(f"{index} {client['remote_path']} {result['status']} {result.get('error_code') or ''}".rstrip())
        if result["status"] == "succeeded":
            saw_ok = True
        else:
            saw_bad = True
            if result["status"] == "cancelled":
                ctx.cancel.set()
    if saw_ok and saw_bad:
        status = "partial"
    elif saw_ok:
        status = "succeeded"
    elif any(line.endswith("cancelled") or " cancelled" in line for line in lines):
        status = "cancelled"
    else:
        status = "failed"
    note = "rsync does not roll back files already copied. " + " | ".join(lines)
    code = None if status == "succeeded" else ("partial" if status == "partial" else "sync_batch")
    return _result(status, code, note)


def _brew_compare(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    keys = _READ_KEYS | {"left_device_id", "right_device_id"}
    _exact(payload, keys)
    if payload["left_device_id"] == payload["right_device_id"]:
        return _result("failed", "payload_schema", "compare two different machines")
    texts = []
    for label, device_id in (("left", payload["left_device_id"]), ("right", payload["right_device_id"])):
        side = dict(payload)
        side["action"] = "brew.inventory"
        side["device_id"] = device_id
        if device_id != payload["device_id"]:
            device = ctx.inventory.get_device(str(device_id))
            endpoint = device["endpoints"][0]
            side["endpoint_id"] = endpoint["id"]
            side["address"] = endpoint.get("pinned_address") or endpoint["host"]
            side["port"] = endpoint["port"]
            side["username"] = device["ssh_username"]
            side["host_alias"] = alias_for(device["id"])
            side["resolved_addresses"] = [side["address"]]
            if device["origin"] == "local":
                side["src_device_id"] = device["id"]
        result = _brew_inventory(ctx, {key: side[key] for key in _READ_KEYS})
        texts.append((label, result))
    left = brewop.parse_list(str(texts[0][1].get("error_message") or ""))
    right = brewop.parse_list(str(texts[1][1].get("error_message") or ""))
    diff = brewop.diff_inventory(left, right)
    if texts[0][1]["status"] != "succeeded" or texts[1][1]["status"] != "succeeded":
        return _result(
            "partial",
            "brew_partial",
            f"{texts[0][1]['status']} vs {texts[1][1]['status']}\n{diff}",
        )
    return _result("succeeded", None, f"formula diff {diff}")


def _metrics_fleet(ctx: ExecContext, payload: dict[str, Any]) -> dict[str, str | None]:
    keys = {
        "action",
        "dry_run",
        "policy_hash",
        "src_device_id",
        "identity_key_id",
        "fields",
        "fleet_sha256",
        "targets",
    }
    _exact(payload, keys)
    targets = payload["targets"]
    fields = list(payload["fields"])
    if not isinstance(targets, list) or len(targets) < 2:
        return _result("failed", "payload_schema", "a fleet snapshot needs at least two machines")
    allowed = set(metricsop.FIELDS)
    if not fields or any(field not in allowed for field in fields):
        return _result("failed", "payload_schema", "choose metric fields from the known list")
    from concurrent.futures import ThreadPoolExecutor

    def one(target: dict[str, Any]) -> str:
        if ctx.cancel.is_set():
            ctx.inventory.add_metric(
                str(target["device_id"]),
                "unknown",
                "cancelled",
                metricsop.empty_sample("unknown", "cancelled", "cancelled before this machine was read"),
            )
            device = ctx.inventory.get_device(str(target["device_id"]))
            return f"{device['display_name']} cancelled"
        single = {
            "action": "metrics.collect",
            "dry_run": False,
            "policy_hash": payload["policy_hash"],
            "src_device_id": payload["src_device_id"],
            "device_id": target["device_id"],
            "endpoint_id": target["endpoint_id"],
            "address": target["address"],
            "port": target["port"],
            "username": target["username"],
            "identity_key_id": payload["identity_key_id"],
            "host_alias": target["host_alias"],
            "resolved_addresses": target["resolved_addresses"],
        }
        device = ctx.inventory.get_device(str(target["device_id"]))
        if device["origin"] == "local":
            single["src_device_id"] = device["id"]
        try:
            result = _metrics_body(ctx, single)
        except SSHushError as exc:
            freshness = _metric_freshness(exc)
            ctx.inventory.add_metric(
                str(target["device_id"]),
                "unknown",
                freshness,
                metricsop.empty_sample("unknown", freshness, exc.message),
            )
            result = _result("cancelled" if exc.code == "cancelled" else "failed", exc.code, exc.message)
        latest = ctx.inventory.latest_metric(str(target["device_id"])) or {}
        sample = latest.get("payload") or metricsop.empty_sample("unknown", "unknown", "")
        bits = [f"{field}={'unknown' if sample.get(field) is None else sample.get(field)}" for field in fields]
        return (
            f"{device['display_name']} {latest.get('freshness', result['status'])} "
            f"at {latest.get('collected_at', 'unknown')} " + " ".join(bits)
        )

    rows: list[str] = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        for row in pool.map(one, targets):
            rows.append(row)
    failed = [
        row
        for row in rows
        if (row.split()[1:2] or [""])[0] in {"offline", "unknown", "cancelled", "permission"}
        or row.endswith("cancelled")
    ]
    if rows and len(failed) == len(rows):
        return _result("failed", "metrics_fleet", "multi-target snapshot\n" + "\n".join(rows))
    if failed:
        return _result("partial", "partial", "multi-target snapshot\n" + "\n".join(rows))
    return _result("succeeded", None, "multi-target snapshot\n" + "\n".join(rows))
