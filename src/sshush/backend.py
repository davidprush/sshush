"""Shared operations for the TUI and the helper CLI."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sshush.approvals import consume, create_approval, expected_confirmation, get_approval
from sshush.capabilities import probe
from sshush.discover import Discovery, MainRoute, discover_host
from sshush.dnsguard import resolve_and_pin
from sshush.errors import DemoBlocked, SSHushError, ValidationError
from sshush.executors import BLOCKED
from sshush.jobs import JobStore
from sshush.keys import generate_ed25519, parse_public_key
from sshush.ops import brew as brewop
from sshush.ops import hostcfg
from sshush.ops import metrics as metricsop
from sshush.ops import sync as syncop
from sshush.paths import StatePaths, open_state
from sshush.policy import (
    Policy,
    disable_prefix,
    enable_prefix,
    load_policy,
    save_policy,
)
from sshush.service import start_service, status_service, stop_service
from sshush.settings import Settings
from sshush.ssh import host_alias, render_client_fragment
from sshush.storage import Inventory
from sshush.summary import summarize_jobs
from sshush.themes import DEFAULT, get, resolve
from sshush.topology import render_topology

# 0.6 actions shown in the Jobs tab next to the retained ones.
MESH_ACTIONS = frozenset(
    {"authkeys.block", "shellenv.read", "sync.apply", "sync.revert", "task.run"}
)
# Operations this release offers. Rows and payloads of deferred features are
# kept on disk but are neither displayed as jobs nor executed.
RETAINED_ACTIONS = frozenset(
    {"keys.generate", "ssh.enroll", "ssh.connect_check", "authkeys.local", "dns.pin", "policy.enable"}
)


@dataclass
class Preview:
    payload: dict[str, Any]
    text: str
    executable: bool
    block_reason: str | None = None

    @property
    def confirmation(self) -> str:
        if not self.executable:
            return ""
        return expected_confirmation(self.payload)


class Backend:
    def __init__(self, root: Path | None = None, *, demo: bool = False) -> None:
        self.paths: StatePaths = open_state(root, demo=demo)
        self.inventory = Inventory(self.paths.inventory_db)
        self.jobs = JobStore(self.paths.jobs_db)
        from sshush.workflows import WorkflowEngine

        self.workflows = WorkflowEngine(self.paths.jobs_db)
        self.settings = Settings(self.paths.settings_json)
        if demo:
            self._seed_demo()

    @property
    def demo(self) -> bool:
        return self.paths.demo

    def theme_id(self) -> str:
        if not self.settings.exists():
            return DEFAULT
        return str(self.settings.load()["theme"])

    def set_theme(self, theme_id: str) -> str:
        # 1.0.1: an alias ("gods-eye-hud") is saved as its palette id ("huddy").
        resolved = resolve(theme_id)
        if resolved is None:
            raise ValidationError("unknown theme")
        palette = get(resolved)
        self.settings.save({"theme": palette.id})
        return palette.id

    def set_ascii(self, enabled: bool) -> None:
        self.settings.save({"ascii": enabled})

    def set_color_mode(self, mode: str) -> None:
        self.settings.save({"color_mode": mode})

    def add_device(self, **kwargs: Any) -> dict[str, Any]:
        record = self.inventory.add_device(**kwargs)
        if not kwargs.get("dry_run"):
            self.jobs.audit(
                "device.add", {"id": record["id"], "name": record["display_name"], "origin": record["origin"]}
            )
        return record

    def edit_device(self, device_id: str, **kwargs: Any) -> dict[str, Any]:
        record = self.inventory.replace_device(device_id, **kwargs)
        self.refresh_known_hosts()
        self.jobs.audit("device.edit", {"id": device_id, "name": record["display_name"]})
        return record

    def remove_device(self, device_id: str, confirm_name: str) -> None:
        self.inventory.remove_device(device_id, confirm_name)
        self.refresh_known_hosts()
        self.jobs.audit("device.remove", {"id": device_id})

    def refresh_known_hosts(self) -> None:
        from sshush.fsutil import atomic_write
        from sshush.ssh import render_known_hosts

        entries = []
        for device in self.inventory.list_devices():
            identity = device.get("identity")
            if identity:
                entries.append((host_alias(device["id"]), str(identity["public_key"])))
        atomic_write(self.paths.known_hosts, render_known_hosts(entries).encode("utf-8"), 0o600)

    def discover(self) -> dict[str, Any]:
        try:
            found = discover_host()
        except Exception as exc:
            return {"ok": False, "error": str(exc), "prefixes": []}
        return {"ok": True, "source": found.source,
                "prefixes": [{"index": i, **item.as_dict()} for i, item in enumerate(found.prefixes)]}

    def policy(self) -> Policy:
        return load_policy(self.paths.policy_json)

    def enable_discovered(self, index: int, typed: str, *, discovery: Discovery | None = None) -> Policy:
        if self.demo:
            raise DemoBlocked("demo state does not enable host prefixes")
        found = discovery or discover_host()
        if index < 0 or index >= len(found.prefixes):
            raise ValidationError("discovered prefix index is out of range")
        prefix = found.prefixes[index]
        expected = f"APPROVE {prefix.interface} {prefix.cidr}"
        if typed != expected:
            raise ValidationError("type the interface and CIDR confirmation exactly")
        updated = enable_prefix(self.policy(), found, prefix.interface, prefix.cidr)
        save_policy(self.paths.policy_json, updated)
        self.jobs.audit("policy.enable", prefix.as_dict())
        return updated

    def enable_interface(
        self, interface: str, cidr: str, typed: str, *, discovery: Discovery | None = None
    ) -> Policy:
        """Approve by name instead of index.

        An exact discovered prefix needs ``APPROVE <iface> <cidr>``. A narrower
        range inside a prefix that interface holds (e.g. bridge0 169.254.77.0/24,
        or a /32 host) is route-pinned and needs ``APPROVE PINNED <iface> <cidr>``.
        """
        import ipaddress

        from sshush.policy import enable_pinned, pinned_holder

        if self.demo:
            raise DemoBlocked("demo state does not enable host prefixes")
        found = discovery or discover_host()
        try:
            network = str(ipaddress.ip_network(cidr, strict=True))
        except ValueError as exc:
            raise ValidationError(f"not a CIDR prefix (host bits must be zero): {cidr}") from exc
        exact = next((p for p in found.prefixes if p.interface == interface and p.cidr == network), None)
        if exact is not None:
            expected = f"APPROVE {interface} {network}"
            if typed != expected:
                raise ValidationError(f"type the confirmation exactly: {expected}")
            updated = enable_prefix(self.policy(), found, interface, network)
            detail = exact.as_dict()
        else:
            if pinned_holder(found, interface, network) is None:
                raise ValidationError(f"{interface} holds no discovered prefix that contains {network}; run policy discover")
            expected = f"APPROVE PINNED {interface} {network}"
            if typed != expected:
                raise ValidationError(f"type the confirmation exactly: {expected}")
            updated = enable_pinned(self.policy(), found, interface, network)
            detail = {"interface": interface, "cidr": network, "route_pinned": True}
        save_policy(self.paths.policy_json, updated)
        self.jobs.audit("policy.enable", detail)
        return updated

    def revoke(self, interface: str, cidr: str, typed: str) -> Policy:
        """Undo of an approval: ``APPROVE REVOKE <iface> <cidr>`` (0.6.0rc5)."""
        if not any(e.interface == interface and e.cidr == cidr for e in self.policy().enabled):
            raise ValidationError(f"{interface} {cidr} is not approved")
        expected = f"APPROVE REVOKE {interface} {cidr}"
        if typed != expected:
            raise ValidationError(f"type the confirmation exactly: {expected}")
        return self.disable(interface, cidr)

    def disable(self, interface: str, cidr: str) -> Policy:
        updated = disable_prefix(self.policy(), interface, cidr)
        save_policy(self.paths.policy_json, updated)
        self.jobs.audit("policy.disable", {"interface": interface, "cidr": cidr})
        return updated

    def _routes(
        self,
        routes: list[MainRoute] | None,
        targets: list[str],
        port: int,
        resolver: Any,
        clock: Any = None,
    ) -> list[MainRoute]:
        if routes is not None:
            return routes
        from sshush.policy import observe_routes

        return observe_routes(targets, port, resolver, clock)

    def preview_dns(
        self,
        device_id: str,
        endpoint_id: str,
        *,
        discovery: Discovery | None = None,
        routes: list[MainRoute] | None = None,
        resolver: Any = None,
    ) -> Preview:
        device = self.inventory.get_device(device_id)
        endpoint = _ep(device, endpoint_id)
        policy = self.policy()
        if self.demo:
            return _blocked(
                "dns.pin",
                "DEMO blocks name resolution. No address was pinned.",
            )
        found = discovery or discover_host()
        route_table = self._routes(routes, [str(endpoint["host"])], int(endpoint["port"]), resolver)
        try:
            resolution = resolve_and_pin(
                endpoint["host"],
                int(endpoint["port"]),
                policy,
                found,
                route_table,
                family=endpoint["family_preference"],
                interface_preference=endpoint["interface_preference"],
                resolver=resolver,
            )
        except SSHushError as exc:
            return Preview(
                payload={},
                text=f"Address pin preview refused.\n{exc.code}: {exc.message}\nNothing was pinned.",
                executable=False,
                block_reason=exc.code,
            )
        payload = {
            "action": "dns.pin",
            "dry_run": False,
            "policy_hash": policy.fingerprint(),
            "device_id": device_id,
            "endpoint_id": endpoint_id,
            "host": endpoint["host"],
            "port": int(endpoint["port"]),
            "family_preference": endpoint["family_preference"],
            "interface_preference": endpoint["interface_preference"],
            "resolved_addresses": list(resolution.addresses),
            "pinned": resolution.pinned,
        }
        lines = [
            f"Host {endpoint['host']} port {endpoint['port']}",
            "Every DNS answer was inside an explicitly enabled prefix.",
            "Answers: " + ", ".join(resolution.addresses),
            f"Pinned address: {resolution.pinned}",
            "This does not trust a host key and does not mark the link verified.",
        ]
        return Preview(payload, _text("Address pin", lines), True)

    def preview_enroll(
        self,
        device_id: str,
        endpoint_id: str,
        fingerprint: str,
        public_key: str,
        *,
        key_source: str = "pasted",
        discovery: Discovery | None = None,
        routes: list[MainRoute] | None = None,
        resolver: Any = None,
    ) -> Preview:
        from sshush.validate import fingerprint as check_fp

        device = self.inventory.get_device(device_id)
        endpoint = _ep(device, endpoint_id)
        check_fp(fingerprint)
        parsed = parse_public_key(public_key)
        if parsed.fingerprint != fingerprint:
            return Preview(
                {},
                "The pasted key does not match the committed fingerprint.\nNothing was trusted.",
                False,
                "fingerprint_mismatch",
            )
        if self.demo:
            return _blocked("ssh.enroll", "DEMO does not pin host keys.")
        policy = self.policy()
        found = discovery or discover_host()
        try:
            resolution = resolve_and_pin(
                endpoint["host"],
                int(endpoint["port"]),
                policy,
                found,
                self._routes(routes, [str(endpoint["host"])], int(endpoint["port"]), resolver),
                family=endpoint["family_preference"],
                interface_preference=endpoint["interface_preference"],
                resolver=resolver,
            )
        except SSHushError as exc:
            return Preview(
                {},
                f"Enrollment preview refused.\n{exc.code}: {exc.message}\nThe host key was not pinned.",
                False,
                exc.code,
            )
        existing = device.get("identity")
        if existing is not None and existing["fingerprint"] != fingerprint:
            return Preview(
                {}, "A different host key is already pinned. It was not replaced.", False, "host_key_changed"
            )
        payload = {
            "action": "ssh.enroll",
            "dry_run": False,
            "policy_hash": policy.fingerprint(),
            "device_id": device_id,
            "endpoint_id": endpoint_id,
            "host": endpoint["host"],
            "port": int(endpoint["port"]),
            "address": resolution.pinned,
            "fingerprint": fingerprint,
            "public_key": parsed.text,
            "resolved_addresses": list(resolution.addresses),
            "key_source": key_source,
        }
        lines = [
            f"Device {device['display_name']} user {device['ssh_username']}",
            f"Endpoint {endpoint['host']}:{endpoint['port']}",
            f"Pinned address {resolution.pinned}",
            f"Fingerprint {fingerprint}",
            f"Key source {key_source}. Keyscan alone is not authentication.",
            f"Public key {parsed.text}",
            "Approving writes a private known_hosts pin. It does not mark connectivity verified.",
        ]
        return Preview(payload, _text("Host key enrollment", lines), True)

    def preview_connect(
        self,
        src_device_id: str,
        dst_device_id: str,
        endpoint_id: str,
        identity_key_id: str = "",
        *,
        extra_checks: list[dict[str, Any]] | None = None,
        discovery: Discovery | None = None,
        routes: list[MainRoute] | None = None,
        resolver: Any = None,
    ) -> Preview:
        if self.demo:
            return _blocked("ssh.connect_check", "DEMO does not open SSH connections.")
        self._require_local_origin(src_device_id)
        for item in extra_checks or []:
            self._require_local_origin(str(item["src_device_id"]))
        if not identity_key_id:
            raise ValidationError("select a purpose-specific identity before a directed check")
        checks = [
            self._connect_check(
                src_device_id, dst_device_id, endpoint_id, identity_key_id, discovery, routes, resolver
            )
        ]
        for item in extra_checks or []:
            checks.append(
                self._connect_check(
                    item["src_device_id"],
                    item["dst_device_id"],
                    item["endpoint_id"],
                    item.get("identity_key_id", ""),
                    discovery,
                    routes,
                    resolver,
                )
            )
        policy = self.policy()
        payload = {
            "action": "ssh.connect_check",
            "dry_run": False,
            "policy_hash": policy.fingerprint(),
            "checks": checks,
        }
        lines = ["Explicit directed checks. This does not claim a full mesh."]
        for check in checks:
            lines.append(
                f"{check['src_device_id']} -> {check['dst_device_id']} {check['address']}:{check['port']} alias {check['host_alias']}"
            )
        lines.append("Each check names a purpose-specific identity. Default ~/.ssh keys are not used.")
        lines.append("An encrypted key is unlocked only for this run and is not written to the job database.")
        lines.append("Command is fixed: echo sshush-ok. StrictHostKeyChecking stays yes.")
        return Preview(payload, _text("Directed connectivity check", lines), True)

    def _require_local_origin(self, device_id: str) -> None:
        source = self.inventory.get_device(device_id)
        if source["origin"] != "local":
            raise ValidationError(
                "the source must be the device explicitly marked as this machine; remote devices are not executed from here"
            )

    def _connect_check(
        self,
        src_device_id: str,
        dst_device_id: str,
        endpoint_id: str,
        identity_key_id: str,
        discovery: Discovery | None,
        routes: list[MainRoute] | None,
        resolver: Any,
    ) -> dict[str, Any]:
        if not identity_key_id:
            raise ValidationError("select a purpose-specific identity before a directed check")
        device = self.inventory.get_device(dst_device_id)
        endpoint = _ep(device, endpoint_id)
        identity = device.get("identity")
        if identity is None or endpoint["hostkey_status"] != "hostkey_pinned":
            raise ValidationError("the destination host key is not pinned")
        addresses = device.get("identity_addresses") or []
        match = next((item for item in addresses if item["endpoint_id"] == endpoint_id), None)
        if match is None:
            raise ValidationError("the endpoint has no pinned address")
        found = discovery or discover_host()
        resolution = resolve_and_pin(
            endpoint["host"],
            int(endpoint["port"]),
            self.policy(),
            found,
            self._routes(routes, [str(endpoint["host"])], int(endpoint["port"]), resolver),
            family=endpoint["family_preference"],
            interface_preference=endpoint["interface_preference"],
            resolver=resolver,
            expected_pin=str(match["address"]),
        )
        return {
            "src_device_id": src_device_id,
            "dst_device_id": dst_device_id,
            "endpoint_id": endpoint_id,
            "address": resolution.pinned,
            "port": int(endpoint["port"]),
            "username": device["ssh_username"],
            "identity_key_id": identity_key_id,
            "host_alias": host_alias(dst_device_id),
            "resolved_addresses": list(resolution.addresses),
        }

    def preview_local_authorized_key(self, dst_device_id: str, user_key_id: str) -> Preview:
        if self.demo:
            return _blocked("authkeys.local", "DEMO does not write authorized_keys material.")
        key = self.inventory.get_user_key(user_key_id)
        parsed = parse_public_key(str(key["public_text"]))
        payload = {
            "action": "authkeys.local",
            "dry_run": False,
            "policy_hash": self.policy().fingerprint(),
            "dst_device_id": dst_device_id,
            "user_key_id": user_key_id,
            "fingerprint": parsed.fingerprint,
        }
        lines = [
            f"File {self.paths.authorized_dir / dst_device_id}",
            f"Fingerprint {parsed.fingerprint}",
            "The write is idempotent and stays inside this state directory.",
            "This does not modify ~/.ssh/authorized_keys.",
        ]
        return Preview(payload, _text("Local authorized_keys copy", lines), True)

    def preview_remote_authorized_key(
        self,
        src_device_id: str,
        dst_device_id: str,
        endpoint_id: str,
        user_key_id: str,
        identity_key_id: str,
    ) -> Preview:
        if self.demo:
            return _blocked("authkeys.remote", "DEMO does not install remote keys.")
        device = self.inventory.get_device(dst_device_id)
        endpoint = _ep(device, endpoint_id)
        if endpoint["hostkey_status"] != "hostkey_pinned":
            return Preview(
                {},
                "Remote install requires a pinned host key. Nothing was sent.",
                False,
                "host_key_not_pinned",
            )
        key = self.inventory.get_user_key(user_key_id)
        parsed = parse_public_key(str(key["public_text"]))
        addresses = device.get("identity_addresses") or []
        match = next((item for item in addresses if item["endpoint_id"] == endpoint_id), None)
        if match is None:
            return Preview({}, "No pinned address for that endpoint.", False, "not_pinned")
        payload = {
            "action": "authkeys.remote",
            "dry_run": False,
            "policy_hash": self.policy().fingerprint(),
            "src_device_id": src_device_id,
            "dst_device_id": dst_device_id,
            "endpoint_id": endpoint_id,
            "user_key_id": user_key_id,
            "fingerprint": parsed.fingerprint,
            "address": match["address"],
            "port": int(match["port"]),
            "username": device["ssh_username"],
            "identity_key_id": identity_key_id,
        }
        lines = [
            f"{src_device_id} grants {parsed.fingerprint} to {device['display_name']}",
            f"Address {match['address']}:{match['port']} user {device['ssh_username']}",
            "The remote command is a fixed script. The public key is stdin, not a shell argument.",
            "Password bootstrap and ssh-copy-id are not used.",
        ]
        return Preview(payload, _text("Directed remote authorized_keys grant", lines), True)

    def run_directed_check(
        self,
        preview: Preview,
        typed: str,
        passphrase: str | None = None,
        cancel: Any = None,
    ) -> dict[str, Any]:
        """Approve and run one directed check.

        Unencrypted keys are queued for the background service. Encrypted keys run
        in this process so the passphrase is never written to SQLite, argv, or the environment.
        """
        from threading import Event

        from sshush.executors import ExecContext, execute

        approval = self.approve(preview, typed)
        payload = dict(approval["payload"])
        needs_passphrase = False
        for check in payload.get("checks", []):
            key_id = str(check.get("identity_key_id") or "")
            if not key_id:
                raise ValidationError("select a purpose-specific identity before a directed check")
            if self.inventory.get_user_key(key_id)["has_passphrase"]:
                needs_passphrase = True
        if needs_passphrase and not passphrase:
            raise ValidationError("enter the key passphrase. It is not saved, and an empty passphrase is not assumed")
        if not needs_passphrase:
            passphrase = None
        # Both kinds run in this process. This release has no background
        # service, so a queued check would never run.
        consume(self.paths.inventory_db, approval["id"], approval["payload"])
        job = self.jobs.create_job(action="ssh.connect_check", status="running", payload=payload, approval_id=approval["id"])
        ctx = ExecContext(
            paths=self.paths,
            inventory=self.inventory,
            jobs=self.jobs,
            cancel=cancel or Event(),
            job_id=str(job["id"]),
            passphrase=passphrase,
        )
        try:
            result = execute(ctx, payload)
        finally:
            ctx.passphrase = None
            passphrase = None
        return self.jobs.finish(
            str(job["id"]),
            str(result["status"]),
            error_code=result.get("error_code"),
            error_message=result.get("error_message"),
        )

    def run_foreground(
        self,
        preview: Preview,
        typed: str,
        passphrase: str | None = None,
        cancel: Any = None,
        clock: Any = None,
    ) -> dict[str, Any]:
        """Approve and run in this process. The passphrase is not written down.

        A workflow step passes its clock so executor revalidation uses the same
        deadline. A standalone apply leaves the clock unset and keeps the
        in-process resolver.
        """
        from sshush.executors import ExecContext, execute

        approval = self.approve(preview, typed)
        payload = dict(approval["payload"])
        consume(self.paths.inventory_db, approval["id"], approval["payload"])
        job = self.jobs.create_job(
            action=str(payload.get("action") or "stage2"),
            status="running",
            payload=payload,
            approval_id=approval["id"],
        )
        if clock is None:
            ctx = ExecContext(
                paths=self.paths,
                inventory=self.inventory,
                jobs=self.jobs,
                cancel=cancel or threading.Event(),
                job_id=str(job["id"]),
                passphrase=passphrase,
            )
        else:
            ctx = self._workflow_context(cancel or threading.Event(), str(job["id"]), passphrase, clock)
        try:
            result = execute(ctx, payload)
        finally:
            ctx.passphrase = None
            passphrase = None
        return self.jobs.finish(
            str(job["id"]),
            str(result["status"]),
            error_code=result.get("error_code"),
            error_message=result.get("error_message"),
        )

    def approve(self, preview: Preview, typed: str) -> dict[str, Any]:
        if not preview.executable:
            raise ValidationError(preview.block_reason or "preview is not executable")
        approval = create_approval(self.paths.inventory_db, preview.payload, preview.text, typed)
        self.jobs.audit("approval.create", {"id": approval["id"], "action": preview.payload.get("action")})
        return approval

    def submit(self, approval_id: str, *, dry_run: bool = False) -> dict[str, Any]:
        approval = get_approval(self.paths.inventory_db, approval_id)
        payload = dict(approval["payload"])
        if dry_run:
            payload["dry_run"] = True
        action = str(payload.get("action"))
        if self.demo and action in BLOCKED:
            consume(self.paths.inventory_db, approval_id, approval["payload"])
            job = self.jobs.create_job(
                action=action,
                status="blocked",
                payload=payload,
                approval_id=approval_id,
                error_code="demo_blocked",
                error_message="demo state cannot perform network or credential mutations",
            )
            return job
        if payload.get("dry_run") is True:
            consume(self.paths.inventory_db, approval_id, approval["payload"])
            return self.jobs.create_job(
                action=action, status="dry_run", payload=payload, approval_id=approval_id
            )
        consume(self.paths.inventory_db, approval_id, approval["payload"])
        job = self.jobs.create_job(action=action, status="queued", payload=payload, approval_id=approval_id)
        self.jobs.audit("job.queue", {"id": job["id"], "action": action})
        return job

    def run_approved(self, preview: Preview, typed: str, cancel: Any = None) -> dict[str, Any]:
        """Approve and execute a retained action now, in this process.

        Used for pins and local authorized_keys copies from the TUI. The
        background service is not part of this release, so queueing would
        leave the job waiting forever.
        """
        action = str(preview.payload.get("action") or "")
        if action not in RETAINED_ACTIONS:
            raise ValidationError("this action is not part of this release")
        return self.run_foreground(preview, typed, None, cancel)

    def generate_key(
        self, purpose: str, comment: str, *, passphrase: str | None, confirm_empty: bool
    ) -> dict[str, Any]:
        if self.demo:
            self.jobs.create_job(
                action="keys.generate",
                status="blocked",
                payload={"action": "keys.generate", "purpose": purpose},
                approval_id=None,
                error_code="demo_blocked",
                error_message="demo state does not generate keys",
            )
            raise DemoBlocked()
        from sshush.validate import purpose as validate_purpose

        wanted = validate_purpose(purpose)
        from sshush.mesh.meshplan import retired_keys

        # A purpose whose only keys are retired (key-status.json) may get a new
        # key: that is how `sshush mesh rekey` replaces one. Retired keys are kept.
        retired = retired_keys(self.paths.root)
        if any(item["purpose"] == wanted and item["id"] not in retired for item in self.inventory.list_user_keys()):
            raise ValidationError(f"a key for purpose {wanted!r} already exists. Existing keys are not replaced")
        record = generate_ed25519(
            self.paths, purpose, comment, passphrase=passphrase, confirm_empty=confirm_empty
        )
        try:
            self.inventory.add_user_key(record)
        except Exception:
            # No partial state: remove only the files this call just created.
            for name in (str(record["private_path"]), str(record["private_path"]) + ".pub"):
                Path(name).unlink(missing_ok=True)
            raise
        self.jobs.create_job(
            action="keys.generate",
            status="succeeded",
            payload={
                "action": "keys.generate",
                "purpose": record["purpose"],
                "key_id": record["id"],
                "fingerprint": record["fingerprint"],
                "has_passphrase": record["has_passphrase"],
            },
            approval_id=None,
        )
        self.jobs.audit(
            "keys.generate",
            {
                "id": record["id"],
                "purpose": record["purpose"],
                "fingerprint": record["fingerprint"],
                "has_passphrase": record["has_passphrase"],
            },
        )
        return record

    def fragment(self, device_id: str, endpoint_id: str, user_key_id: str) -> str:
        device = self.inventory.get_device(device_id)
        endpoint = _ep(device, endpoint_id)
        if not endpoint.get("pinned_address"):
            raise ValidationError("pin an address before rendering a fragment")
        key = self.inventory.get_user_key(user_key_id)
        text = render_client_fragment(
            device_id=device_id,
            address=str(endpoint["pinned_address"]),
            port=int(endpoint["port"]),
            user=str(device["ssh_username"]),
            identity_file=Path(str(key["private_path"])),
            known_hosts=self.paths.known_hosts,
        )
        if self.demo:
            return text + "\n# DEMO: fragment was not written.\n"
        from sshush.fsutil import atomic_write

        path = self.paths.ssh_config_dir / f"{device_id}.conf"
        atomic_write(path, text.encode("utf-8"), 0o600)
        return text

    def topology(self) -> str:
        ascii_mode = bool(self.settings.load().get("ascii")) if self.settings.exists() else False
        return render_topology(
            self.inventory.list_devices(), self.inventory.list_links(), ascii_mode=ascii_mode
        )

    def summary(self) -> str:
        return summarize_jobs(self.jobs.list_jobs())

    def service_start(self) -> dict[str, Any]:
        return start_service(self.paths)

    def service_stop(self) -> dict[str, Any]:
        return stop_service(self.paths)

    def service_status(self) -> dict[str, Any]:
        status = status_service(self.paths)
        kind = "connected" if status.get("running") else "disconnected"
        self.jobs.client_event(kind, "status")
        return status

    def cancel(self, job_id: str) -> dict[str, Any]:
        try:
            from sshush.service import rpc

            cancelled: dict[str, Any] = rpc(self.paths, "job.cancel", {"id": job_id}).get("job", {})
            return cancelled
        except SSHushError:
            return self.jobs.request_cancel(job_id)

    def capabilities(self) -> dict[str, Any]:
        report = probe()
        binary = syncop.which_rsync()
        if not binary:
            report["rsync"] = syncop.rsync_capability("")
        else:
            import subprocess

            try:
                proc = subprocess.run([binary, "--version"], check=False, capture_output=True, text=True, timeout=3)
                report["rsync"] = syncop.rsync_capability(proc.stdout + proc.stderr)
            except (OSError, subprocess.TimeoutExpired):
                report["rsync"] = syncop.rsync_capability("")
        report["brew_install"] = "disabled_unscoped_network"
        report["stage"] = __import__("sshush").__version__
        report["workflow_mutations"] = "foreground_approval_each_run"
        return report

    def save_workflow(self, document: dict[str, Any], *, enable_trigger: bool = False) -> dict[str, Any]:
        clean = self.workflows.validate_document(document)
        for step in clean["steps"]:
            source = self.inventory.get_device(step["src_device_id"])
            if source["origin"] != "local":
                raise ValidationError("each workflow step must start from this machine")
            device = self.inventory.get_device(step["device_id"])
            _ep(device, step["endpoint_id"])
            if step["identity_key_id"]:
                self.inventory.get_user_key(step["identity_key_id"])
            elif device["origin"] != "local":
                raise ValidationError("a remote workflow step needs a purpose key")
        return self.workflows.save(document, enable_trigger=enable_trigger)

    def workflow_needs_passphrase(self, spec: dict[str, Any]) -> bool:
        key_id = str(spec.get("identity_key_id") or "")
        if not key_id:
            return False
        return bool(self.inventory.get_user_key(key_id)["has_passphrase"])

    def _workflow_context(self, cancel: Any, job_id: str, passphrase: str | None, clock: Any) -> Any:
        """Executor context for one workflow step.

        The resolver and the clock are the same objects used for address
        preparation. Host-key and route revalidation still run. A context
        built without this helper has no clock and uses the in-process resolver.
        """
        from sshush.dnsguard import bounded_resolver
        from sshush.executors import ExecContext
        from sshush.ssh import StepClock

        if not isinstance(clock, StepClock):
            raise ValidationError("a workflow step needs its deadline")
        return ExecContext(
            paths=self.paths,
            inventory=self.inventory,
            jobs=self.jobs,
            cancel=cancel,
            job_id=job_id,
            passphrase=passphrase,
            resolver=bounded_resolver(clock),
            clock=clock,
        )

    def run_workflow_step(self, spec: dict[str, Any], cancel: Any = None, passphrase: str | None = None) -> dict[str, str | None]:
        """Run one read step. The deadline covers address preparation and the read."""
        from sshush.ssh import StepClock
        from sshush.workflows import MUTATING_ACTIONS

        if spec["action"] in MUTATING_ACTIONS:
            return {
                "status": "awaiting_approval",
                "error_code": "approval_required",
                "error_message": "mutation waits for a fresh foreground approval",
            }
        cancel = cancel or threading.Event()
        clock = StepClock(int(spec.get("timeout_seconds") or 20), cancel)
        try:
            return self._run_workflow_step_bounded(spec, cancel, clock, passphrase)
        finally:
            clock.close()
            passphrase = None

    def _run_workflow_step_bounded(
        self, spec: dict[str, Any], cancel: Any, clock: Any, passphrase: str | None
    ) -> dict[str, str | None]:
        from sshush.executors import execute

        mapped = {"host.read": "hostcfg.read", "metrics.collect": "metrics.collect", "brew.inventory": "brew.inventory"}
        action = mapped[str(spec["action"])]
        try:
            payload = self._read_payload(
                spec["src_device_id"], spec["device_id"], spec["endpoint_id"], action, clock=clock
            )
        except SSHushError as exc:
            return {"status": "failed", "error_code": exc.code, "error_message": exc.message}
        if clock.expired():
            return {
                "status": "failed",
                "error_code": "timeout",
                "error_message": "the step exceeded its deadline",
            }
        payload["identity_key_id"] = spec["identity_key_id"]
        if action == "hostcfg.read":
            payload["category"] = "host.identity"
        if self.demo and action in BLOCKED:
            return {
                "status": "blocked",
                "error_code": "demo_blocked",
                "error_message": "demo state cannot perform network or credential mutations",
            }
        job = self.jobs.create_job(action=action, status="running", payload=payload, approval_id=None)
        ctx = self._workflow_context(cancel, str(job["id"]), passphrase, clock)
        try:
            result = execute(ctx, payload)
        finally:
            ctx.passphrase = None
            passphrase = None
        if clock.expired():
            self.jobs.finish(
                str(job["id"]),
                "failed",
                error_code="timeout",
                error_message="the step exceeded its deadline",
            )
            return {
                "status": "failed",
                "error_code": "timeout",
                "error_message": "the step exceeded its deadline",
            }
        finished = self.jobs.finish(
            str(job["id"]),
            str(result["status"]),
            error_code=result.get("error_code"),
            error_message=result.get("error_message"),
        )
        return {
            "status": str(finished["status"]),
            "error_code": finished.get("error_code"),
            "error_message": finished.get("error_message"),
        }

    def _workflow_step(self, run_id: str, step_key: str) -> tuple[dict[str, Any], dict[str, Any]]:
        run = self.workflows.get_run(run_id)
        step = next((item for item in run["steps"] if item["step_key"] == step_key), None)
        if step is None:
            raise SSHushError("not_found", "workflow step not found")
        return run, step

    def preview_workflow_step(
        self,
        run_id: str,
        step_key: str,
        passphrase: str | None = None,
        cancel: Any = None,
    ) -> Preview:
        """Show the fresh dry-run for one waiting sync step. This does not copy."""
        from sshush.ssh import StepClock

        _run, step = self._workflow_step(run_id, step_key)
        if step["status"] != "awaiting_approval":
            raise SSHushError("not_waiting", f"step is {step['status']}")
        spec = step["spec"]
        if spec.get("action") != "sync.push":
            raise ValidationError("only a sync step has a copy preview")
        cancel = cancel or threading.Event()
        clock = StepClock(int(spec.get("timeout_seconds") or 20), cancel)
        try:
            preview = self._sync_preview_for_spec(spec, passphrase, cancel, clock)
        finally:
            clock.close()
            passphrase = None
        if clock.expired() and preview.executable:
            raise SSHushError("timeout", "the step exceeded its deadline")
        if not preview.executable:
            return preview
        if any(str(key).lower() in {"passphrase", "password", "secret"} for key in preview.payload):
            raise SSHushError("secret_rejected", "the preview payload contained a secret field")
        digest = self.workflows.store_plan(run_id, step_key, preview.payload)
        preview.text = (
            preview.confirmation
            + f"\nTarget {spec['local_path']} -> {spec['remote_path']} conflict={spec.get('conflict')}\n"
            + preview.text
            + f"\nplan {digest[:16]}\n"
        )
        return preview

    def _sync_preview_for_spec(
        self, spec: dict[str, Any], passphrase: str | None, cancel: Any, clock: Any = None
    ) -> Preview:
        return self.preview_sync(
            src_device_id=spec["src_device_id"],
            device_id=spec["device_id"],
            endpoint_id=spec["endpoint_id"],
            identity_key_id=spec["identity_key_id"],
            local_path=spec["local_path"],
            remote_path=spec["remote_path"],
            direction="push",
            includes=list(spec.get("includes") or []),
            excludes=list(spec.get("excludes") or []),
            delete=False,
            conflict=str(spec.get("conflict") or "update"),
            passphrase=passphrase,
            cancel=cancel,
            clock=clock,
        )

    def approve_workflow_step(
        self,
        run_id: str,
        step_key: str,
        typed: str,
        passphrase: str | None = None,
        cancel: Any = None,
    ) -> dict[str, Any]:
        """Claim the waiting step, then copy only if the typed plan is still current."""
        from sshush.canon import payload_hash
        from sshush.errors import ApprovalError
        from sshush.ssh import StepClock

        claim = self.workflows.claim_for_side_effect(run_id, step_key)
        cancel = cancel or threading.Event()
        _run, step = self._workflow_step(run_id, step_key)
        clock = StepClock(int(step["spec"].get("timeout_seconds") or 20), cancel)
        stop = threading.Event()
        beater = threading.Thread(
            target=self.workflows._heartbeat_loop,
            args=(run_id, claim["owner"], cancel, stop),
            daemon=True,
        )
        beater.start()
        try:
            spec = step["spec"]
            if spec.get("action") != "sync.push":
                result = self.run_workflow_step(spec, cancel, passphrase)
                passphrase = None
                if clock.expired():
                    return self.workflows.finish_claim(
                        claim,
                        {"status": "failed", "error_code": "timeout", "error_message": "the step exceeded its deadline"},
                    )
                return self.workflows.finish_claim(claim, result, cancelled=cancel.is_set())
            if not step.get("plan_hash") or not step.get("plan_json"):
                self.workflows.release_claim(claim, "awaiting_approval")
                raise SSHushError("preview_required", "preview this step and use that confirmation. Nothing was copied.")
            if clock.expired():
                return self.workflows.finish_claim(
                    claim,
                    {"status": "failed", "error_code": "timeout", "error_message": "the step exceeded its deadline"},
                )
            try:
                preview = self._sync_preview_for_spec(spec, passphrase, cancel, clock)
            except SSHushError as exc:
                passphrase = None
                if exc.code == "timeout" or clock.expired():
                    return self.workflows.finish_claim(
                        claim,
                        {"status": "failed", "error_code": "timeout", "error_message": "the step exceeded its deadline"},
                    )
                return self.workflows.finish_claim(
                    claim,
                    {"status": "failed", "error_code": exc.code, "error_message": exc.message},
                )
            if not preview.executable:
                passphrase = None
                return self.workflows.finish_claim(
                    claim,
                    {
                        "status": "failed",
                        "error_code": preview.block_reason,
                        "error_message": preview.text[:500],
                    },
                )
            if payload_hash(preview.payload) != step["plan_hash"]:
                self.workflows.clear_plan(claim)
                self.workflows.release_claim(claim, "awaiting_approval")
                raise SSHushError("plan_drift", "the dry-run changed. Preview again. Nothing was copied.")
            if typed != preview.confirmation:
                self.workflows.release_claim(claim, "awaiting_approval")
                raise ApprovalError("typed confirmation does not match the preview")
            if clock.expired():
                return self.workflows.finish_claim(
                    claim,
                    {"status": "failed", "error_code": "timeout", "error_message": "the step exceeded its deadline"},
                )
            try:
                job = self.run_foreground(preview, typed, passphrase, cancel, clock=clock)
            except ApprovalError:
                self.workflows.release_claim(claim, "awaiting_approval")
                raise
            except Exception:
                return self.workflows.finish_claim(
                    claim,
                    {
                        "status": "uncertain",
                        "error_code": "uncertain",
                        "error_message": "interrupted mutation was not replayed",
                    },
                )
            finally:
                passphrase = None
            if clock.expired() or cancel.is_set() or str(job["status"]) == "cancelled":
                return self.workflows.finish_claim(claim, {"status": "uncertain"}, cancelled=True)
            return self.workflows.finish_claim(
                claim,
                {
                    "status": str(job["status"]),
                    "error_code": job.get("error_code"),
                    "error_message": job.get("error_message"),
                },
            )
        finally:
            clock.close()
            stop.set()
            beater.join(timeout=1)

    def workflow_tick(self, label: str = "worker", external_cancel: Any = None) -> dict[str, Any]:
        return self.workflows.tick(
            label,
            step_runner=self.run_workflow_step,
            needs_passphrase=self.workflow_needs_passphrase,
            external_cancel=external_cancel,
        )

    def _read_payload(
        self,
        src_device_id: str,
        device_id: str,
        endpoint_id: str,
        action: str,
        clock: Any = None,
    ) -> dict[str, Any]:
        from sshush.dnsguard import bounded_resolver
        from sshush.ssh import StepClock

        source = self.inventory.get_device(src_device_id)
        device = self.inventory.get_device(device_id)
        if source["origin"] != "local":
            raise ValidationError("the source must be the device marked as this machine")
        endpoint = _ep(device, endpoint_id)
        policy = self.policy()
        resolver = None
        if isinstance(clock, StepClock):
            if clock.expired():
                raise SSHushError("timeout", "the step exceeded its deadline")
            resolver = bounded_resolver(clock)

        if device["origin"] == "local":
            return {
                "action": action,
                "dry_run": False,
                "policy_hash": policy.fingerprint(),
                "src_device_id": src_device_id,
                "device_id": device_id,
                "endpoint_id": endpoint_id,
                "address": str(endpoint["host"]),
                "port": int(endpoint["port"]),
                "username": device["ssh_username"],
                "identity_key_id": "",
                "host_alias": host_alias(device_id) if device_id.startswith("dev_") else "",
                "resolved_addresses": [str(endpoint["host"])],
            }
        found = discover_host()
        resolution = resolve_and_pin(
            endpoint["host"],
            int(endpoint["port"]),
            policy,
            found,
            self._routes(None, [str(endpoint["host"])], int(endpoint["port"]), resolver, clock),
            family=endpoint["family_preference"],
            interface_preference=endpoint["interface_preference"],
            resolver=resolver,
        )
        return {
            "action": action,
            "dry_run": False,
            "policy_hash": policy.fingerprint(),
            "src_device_id": src_device_id,
            "device_id": device_id,
            "endpoint_id": endpoint_id,
            "address": resolution.pinned,
            "port": int(endpoint["port"]),
            "username": device["ssh_username"],
            "identity_key_id": "",
            "host_alias": host_alias(device_id),
            "resolved_addresses": list(resolution.addresses),
        }

    def preview_sync(
        self,
        *,
        src_device_id: str,
        device_id: str,
        endpoint_id: str,
        identity_key_id: str,
        local_path: str,
        remote_path: str,
        direction: str,
        includes: list[str] | None = None,
        excludes: list[str] | None = None,
        delete: bool = False,
        allow_secrets: bool = False,
        conflict: str = "update",
        passphrase: str | None = None,
        cancel: Any = None,
        clock: Any = None,
    ) -> Preview:
        if self.demo:
            return _blocked("sync.apply", "DEMO does not copy files.")
        if direction not in {"push", "pull"}:
            raise ValidationError("direction must be push or pull")
        if conflict not in {"update", "skip"}:
            raise ValidationError("conflict must be update or skip")
        if delete:
            delete_line = "DELETION IS ON. rsync --delete will remove destination files that are not in the source."
        else:
            delete_line = "Deletion is off."
        secret_line = (
            "Secret names are NOT excluded."
            if allow_secrets
            else "Secret names (.ssh, keys, .env, tokens, Keychains) are excluded."
        )
        try:
            content = syncop.content_checksum(Path(syncop.validate_path(local_path)))
        except SSHushError as exc:
            return Preview(
                {"action": "sync.apply", "dry_run": False},
                f"{exc.code}: {exc.message}\nNothing was copied.\n",
                False,
                exc.code,
            )
        if clock is not None and clock.expired():
            raise SSHushError("timeout", "the step exceeded its deadline")
        payload = self._read_payload(src_device_id, device_id, endpoint_id, "sync.apply", clock=clock)
        payload.update(
            {
                "identity_key_id": identity_key_id,
                "local_path": syncop.validate_path(local_path),
                "remote_path": syncop.validate_path(remote_path),
                "direction": direction,
                "includes": syncop.validate_patterns(list(includes or [])),
                "excludes": syncop.validate_patterns(list(excludes or [])),
                "delete": bool(delete),
                "conflict": conflict,
                "allow_secrets": bool(allow_secrets),
                "itemize_sha256": "",
                "content_sha256": content,
            }
        )
        from sshush.executors import ExecContext
        from sshush.stage2exec import itemize_sync

        if clock is None:
            ctx = ExecContext(
                self.paths,
                self.inventory,
                self.jobs,
                cancel or threading.Event(),
                "job_" + "00" * 16,
                passphrase=passphrase,
            )
        else:
            ctx = self._workflow_context(
                cancel or threading.Event(),
                "job_" + "00" * 16,
                passphrase,
                clock,
            )
        try:
            listing = itemize_sync(ctx, payload)
        except SSHushError as exc:
            return Preview(payload, f"{exc.code}: {exc.message}\nNothing was copied.\n", False, exc.code)
        finally:
            ctx.passphrase = None
        payload["itemize_sha256"] = syncop.itemize_digest(listing)
        lines = [
            f"{direction} {payload['local_path']} ↔ {payload['remote_path']}",
            f"Conflict policy: {conflict}. skip passes --ignore-existing. update does not. There is no merge.",
            delete_line,
            secret_line,
            "Dry run itemize:",
            listing or "(no changes)",
            "The approval also binds a checksum of the local file bytes. An itemize line can stay the same when the bytes change.",
            "A change during the copy itself is a race rsync cannot close. This is not a transaction.",
            "Remote-to-remote copy is not supported.",
        ]
        return Preview(payload, _text("File sync dry run", lines), True)

    def preview_sync_batch(
        self,
        *,
        src_device_id: str,
        local_path: str,
        clients: list[dict[str, Any]],
        allow_secrets: bool = False,
        passphrase: str | None = None,
        cancel: Any = None,
    ) -> Preview:
        """One local root pushed to several remotes. The batch is not saved until approved."""
        if self.demo:
            return _blocked("sync.batch", "DEMO does not copy files.")
        if len(clients) < 2:
            raise ValidationError("a batch needs at least two clients")
        source = self.inventory.get_device(src_device_id)
        if source["origin"] != "local":
            raise ValidationError("the batch source must be this machine. remote-to-remote is not supported")
        root = syncop.validate_path(local_path)
        try:
            content = syncop.content_checksum(Path(root))
        except SSHushError as exc:
            return Preview(
                {"action": "sync.batch", "dry_run": False},
                f"{exc.code}: {exc.message}\nNothing was copied.\n",
                False,
                exc.code,
            )
        prepared: list[dict[str, Any]] = []
        from sshush.executors import ExecContext
        from sshush.stage2exec import itemize_sync

        ctx = ExecContext(
            self.paths,
            self.inventory,
            self.jobs,
            cancel or threading.Event(),
            "job_" + "00" * 16,
            passphrase=passphrase,
        )
        lines = [
            f"Unsaved batch. Local root {root}. Push only. Pull and remote-to-remote are not supported.",
            "skip leaves destination files that already exist. update replaces changed files. There is no merge.",
        ]
        try:
            for index, client in enumerate(clients):
                if ctx.cancel.is_set():
                    raise SSHushError("cancelled", "cancelled")
                if client.get("direction", "push") != "push":
                    raise ValidationError("pull is not supported in a batch")
                device = self.inventory.get_device(str(client["device_id"]))
                if device["origin"] != "remote":
                    raise ValidationError("each client must be a remote machine")
                endpoint_id = str(client["endpoint_id"])
                base = self._read_payload(src_device_id, device["id"], endpoint_id, "sync.apply")
                base.update(
                    {
                        "identity_key_id": str(client["identity_key_id"]),
                        "local_path": root,
                        "remote_path": syncop.validate_path(str(client["remote_path"])),
                        "direction": "push",
                        "includes": syncop.validate_patterns(list(client.get("includes") or [])),
                        "excludes": syncop.validate_patterns(list(client.get("excludes") or [])),
                        "delete": bool(client.get("delete", False)),
                        "allow_secrets": bool(allow_secrets),
                        "itemize_sha256": "",
                        "content_sha256": content,
                        "conflict": str(client.get("conflict", "update")),
                    }
                )
                if str(client.get("conflict", "update")) not in {"update", "skip"}:
                    raise ValidationError("conflict must be update or skip")
                listing = itemize_sync(ctx, base)
                item = {
                    "device_id": device["id"],
                    "endpoint_id": endpoint_id,
                    "address": base["address"],
                    "port": base["port"],
                    "username": base["username"],
                    "identity_key_id": base["identity_key_id"],
                    "host_alias": base["host_alias"],
                    "resolved_addresses": base["resolved_addresses"],
                    "remote_path": base["remote_path"],
                    "includes": base["includes"],
                    "excludes": base["excludes"],
                    "delete": base["delete"],
                    "conflict": str(client.get("conflict", "update")),
                    "itemize_sha256": syncop.itemize_digest(listing),
                }
                prepared.append(item)
                lines.append(
                    f"{index} {device['display_name']} -> {item['remote_path']} "
                    f"conflict={item['conflict']} delete={item['delete']} exclude={item['excludes'] or 'none'}"
                )
                lines.append(listing or "(no changes)")
        except SSHushError as exc:
            return Preview({"action": "sync.batch"}, f"{exc.code}: {exc.message}\nNothing was copied.\n", False, exc.code)
        finally:
            ctx.passphrase = None
        batch_hash = syncop.itemize_digest("\n".join(item["itemize_sha256"] for item in prepared) + content)
        payload = {
            "action": "sync.batch",
            "dry_run": False,
            "policy_hash": self.policy().fingerprint(),
            "src_device_id": src_device_id,
            "local_path": root,
            "content_sha256": content,
            "batch_sha256": batch_hash,
            "allow_secrets": bool(allow_secrets),
            "clients": prepared,
        }
        lines.append("One approval covers this ordered list. Editing any row requires a new preview.")
        lines.append("rsync does not roll back a client that already finished.")
        return Preview(payload, _text("Sync batch", lines), True)

    def preview_brew_inventory(self, src_device_id: str, device_id: str, endpoint_id: str, identity_key_id: str) -> Preview:
        if self.demo:
            return _blocked("brew.inventory", "DEMO does not query Homebrew.")
        payload = self._read_payload(src_device_id, device_id, endpoint_id, "brew.inventory")
        payload["identity_key_id"] = identity_key_id
        text = _text(
            "Homebrew inventory",
            [
                "Read-only: brew list --formula --versions and brew list --cask --versions.",
                "Install and upgrade stay disabled because a formula can come from several upstream hosts.",
            ],
        )
        return Preview(payload, text, True)

    def preview_brew_install(self, device_id: str, package: str) -> Preview:
        name = brewop.validate_name(package)
        argv = brewop.install_argv(name)
        return Preview(
            {"action": "brew.install", "dry_run": False, "device_id": device_id, "package": name, "argv": argv},
            brewop.network_block_reason() + f"\nWould have been: {' '.join(argv)}\n",
            False,
            "brew_network_unscoped",
        )

    def preview_host_read(self, src_device_id: str, device_id: str, endpoint_id: str, identity_key_id: str) -> Preview:
        if self.demo:
            return _blocked("hostcfg.read", "DEMO does not read host configuration.")
        payload = self._read_payload(src_device_id, device_id, endpoint_id, "hostcfg.read")
        payload["identity_key_id"] = identity_key_id
        payload["category"] = "host.identity"
        return Preview(
            payload,
            _text(
                "Host report",
                [
                    "Reads uname, hostname, and timezone.",
                    "sw_vers runs only when the kernel is Darwin. Other systems are reported as not_darwin.",
                    "Identity and timezone are not written back.",
                ],
            ),
            True,
        )

    def preview_editorconfig(
        self,
        src_device_id: str,
        device_id: str,
        endpoint_id: str,
        identity_key_id: str,
        local_path: str,
        remote_dir: str,
        direction: str,
        passphrase: str | None = None,
        cancel: Any = None,
    ) -> Preview:
        if self.demo:
            return _blocked("hostcfg.transfer", "DEMO does not copy configuration files.")
        record = self.inventory.get_user_key(identity_key_id)
        if record["has_passphrase"] and not passphrase:
            return Preview(
                {"action": "hostcfg.transfer", "dry_run": False},
                "encrypted_identity: this key has a passphrase. Config preview was not started. "
                "Pass a foreground passphrase, or leave encrypted config transfer disabled. Nothing was copied.\n",
                False,
                "encrypted_identity",
            )
        remote_file = hostcfg.editorconfig_path(remote_dir)
        local_file = local_path if local_path.endswith("/.editorconfig") or local_path.endswith(".editorconfig") else str(Path(local_path) / ".editorconfig")
        local_file = syncop.validate_path(local_file)
        backup = hostcfg.reserve_backup_path(self.paths.root, device_id)
        payload = self._read_payload(src_device_id, device_id, endpoint_id, "hostcfg.transfer")
        payload.update(
            {
                "identity_key_id": identity_key_id,
                "category": "file.editorconfig",
                "basename": ".editorconfig",
                "local_file": local_file,
                "remote_file": remote_file,
                "direction": direction,
                "content_sha256": syncop.file_checksum(Path(local_file)) if direction == "push" else "",
                "itemize_sha256": "",
                "backup_path": str(backup),
            }
        )
        from sshush.executors import ExecContext
        from sshush.stage2exec import itemize_file

        ctx = ExecContext(
            self.paths,
            self.inventory,
            self.jobs,
            cancel or threading.Event(),
            "job_" + "00" * 16,
            passphrase=passphrase,
        )
        try:
            listing = itemize_file(ctx, payload)
        except SSHushError as exc:
            return Preview(payload, f"{exc.code}: {exc.message}\nNothing was copied.\n", False, exc.code)
        finally:
            ctx.passphrase = None
        payload["itemize_sha256"] = syncop.itemize_digest(listing)
        if direction == "push":
            payload["content_sha256"] = syncop.file_checksum(Path(local_file))
            backup_line = (
                f"Backup destination, the existing remote .editorconfig pulled before replace: {backup}"
            )
        else:
            backup_line = f"Backup destination, the existing local .editorconfig copied before replace: {backup}"
        return Preview(
            payload,
            _text(
                "editorconfig only",
                [
                    f"{direction} {local_file} -> {remote_file}",
                    "No other basename is copied. Identity and timezone stay reports.",
                    backup_line,
                    "A symlink destination is refused. The backup path is not reused.",
                    "This does not recover from a copy of the source file.",
                    listing or "(no changes)",
                ],
            ),
            True,
        )

    def preview_brew_compare(
        self, src_device_id: str, left_device_id: str, right_device_id: str, identity_key_id: str
    ) -> Preview:
        if self.demo:
            return _blocked("brew.compare", "DEMO does not query Homebrew.")
        if left_device_id == right_device_id:
            raise ValidationError("choose two different machines")
        left = self.inventory.get_device(left_device_id)
        payload = self._read_payload(src_device_id, left_device_id, left["endpoints"][0]["id"], "brew.compare")
        payload["identity_key_id"] = identity_key_id
        payload["left_device_id"] = left_device_id
        payload["right_device_id"] = right_device_id
        payload["device_id"] = left_device_id
        return Preview(
            payload,
            _text(
                "Homebrew compare",
                [
                    "Reads brew list on both machines and diffs formula names and versions.",
                    "Install and upgrade stay disabled. A formula can come from several upstream hosts.",
                ],
            ),
            True,
        )

    def preview_fleet(
        self,
        src_device_id: str,
        identity_key_id: str,
        targets: list[dict[str, str]],
        fields: list[str] | None = None,
    ) -> Preview:
        if len(targets) < 2:
            raise ValidationError("select at least two machines")
        chosen = list(fields or metricsop.FIELDS)
        if self.demo:
            lines = ["DEMO multi-target snapshot. These numbers are illustrative, not collected from an OS."]
            for target in targets:
                device = self.inventory.get_device(str(target["device_id"]))
                sample = metricsop.illustrative(device["display_name"])
                sample["disk_used_pct"] = None
                self.inventory.add_metric(device["id"], "illustrative", "illustrative", sample)
                lines.append(f"{device['display_name']} illustrative disk_used_pct=unknown")
            return Preview(
                {"action": "metrics.fleet", "dry_run": False},
                "\n".join(lines) + "\nNo SSH ran.\n",
                False,
                "demo_blocked",
            )
        prepared = []
        for target in targets:
            device = self.inventory.get_device(str(target["device_id"]))
            endpoint_id = str(target.get("endpoint_id") or device["endpoints"][0]["id"])
            if device["origin"] == "local":
                row = self._read_payload(device["id"], device["id"], endpoint_id, "metrics.collect")
            else:
                row = self._read_payload(src_device_id, device["id"], endpoint_id, "metrics.collect")
            prepared.append(
                {
                    "device_id": device["id"],
                    "endpoint_id": endpoint_id,
                    "address": row["address"],
                    "port": row["port"],
                    "username": row["username"],
                    "host_alias": row["host_alias"],
                    "resolved_addresses": row["resolved_addresses"],
                }
            )
        fleet_hash = syncop.itemize_digest("".join(item["device_id"] for item in prepared))
        payload = {
            "action": "metrics.fleet",
            "dry_run": False,
            "policy_hash": self.policy().fingerprint(),
            "src_device_id": src_device_id,
            "identity_key_id": identity_key_id,
            "fields": chosen,
            "fleet_sha256": fleet_hash,
            "targets": prepared,
        }
        names = [self.inventory.get_device(item["device_id"])["display_name"] for item in prepared]
        return Preview(
            payload,
            _text(
                "Multi-target snapshot",
                [
                    "Machines: " + ", ".join(names),
                    "Fields: " + ", ".join(chosen),
                    "At most four collections run at once. This is not a continuous monitor.",
                    "A failed machine stays on its own row and does not erase the others.",
                    "Unknown fields stay unknown. They are not reported as zero.",
                ],
            ),
            True,
        )

    def preview_metrics(self, src_device_id: str, device_id: str, endpoint_id: str, identity_key_id: str) -> Preview:
        if self.demo:
            sample = metricsop.illustrative(device_id)
            self.inventory.add_metric(device_id, "illustrative", "illustrative", sample)
            return Preview(
                {"action": "metrics.collect", "dry_run": False},
                "DEMO illustrative metrics were stored and labeled illustrative. No SSH ran.\n",
                False,
                "demo_blocked",
            )
        payload = self._read_payload(src_device_id, device_id, endpoint_id, "metrics.collect")
        payload["identity_key_id"] = identity_key_id
        return Preview(
            payload,
            _text(
                "Fleet metrics",
                [
                    "One bounded read of load, memory, disk, and counters.",
                    "Missing fields stay unknown. This is not a scheduler.",
                    "Pause stops the next sample. A sample already running is cancelled with the check.",
                ],
            ),
            True,
        )

    def mesh(self) -> Any:
        from sshush.meshgraph import build_mesh

        return build_mesh(self.inventory.list_devices(), self.inventory.list_links(), demo=self.demo)

    def _seed_demo(self) -> None:
        if self.inventory.list_devices():
            return
        self.inventory.add_device(
            display="demo-this",
            origin_value="local",
            user="demo",
            endpoints=[
                {"host": "198.51.100.10", "port": 22, "family_preference": "ipv4", "interface_preference": ""}
            ],
            notes="FICTIONAL DEMO. Not a measured host.",
        )
        for name, host in (
            ("demo-studio", "198.51.100.20"),
            ("demo-loft", "198.51.100.21"),
            ("demo-cabin", "198.51.100.22"),
            ("demo-dock", "198.51.100.23"),
            ("demo-pier", "198.51.100.24"),
        ):
            self.inventory.add_device(
                display=name,
                origin_value="remote",
                user="demo",
                endpoints=[{"host": host, "port": 22, "family_preference": "ipv4", "interface_preference": ""}],
                notes="FICTIONAL DEMO. Not a measured host.",
            )


def _ep(device: dict[str, Any], endpoint_id: str) -> dict[str, Any]:
    for item in device["endpoints"]:
        if item["id"] == endpoint_id:
            found: dict[str, Any] = item
            return found
    raise ValidationError("endpoint not found on device")


def _text(title: str, lines: list[str]) -> str:
    body = "\n".join(lines)
    return f"{title}\n{body}\nThis preview is exact. Changing any parameter requires a new approval.\n"


def _blocked(action: str, message: str) -> Preview:
    return Preview(
        {"action": action, "dry_run": False},
        message + "\nStatus would be BLOCKED, not success.\n",
        False,
        "demo_blocked",
    )
