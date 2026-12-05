"""Local-only network policy.

An address is allowed only when it sits in an explicitly enabled prefix that is
present on a discovered host interface right now, and the main routing table does
not send it out the default route or a conflicting interface. Names ending in
.local, RFC1918 membership, and proxy settings are not approvals.
"""

from __future__ import annotations

import ipaddress
import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sshush.canon import canonical, sha256_text
from sshush.discover import (
    Discovery,
    MainRoute,
    Prefix,
    connected_egress,
    linux_route_text,
    parse_proc_net_route,
)
from sshush.discover import (
    discover_host as discover_host,  # re-exported: executors import it from here (tests patch it here)
)
from sshush.errors import CapabilityError, PolicyDenied, SSHushError, ValidationError
from sshush.fsutil import atomic_write, read_nofollow
from sshush.validate import interface_name, normalize_ip

_VERSION = 1


@dataclass(frozen=True)
class EnabledPrefix:
    interface: str
    cidr: str
    link_local: bool
    # A route-pinned prefix (0.6.0rc3) is a range the user approved on one
    # interface, inside a prefix that interface holds. An address in it is
    # allowed only when the OS's own route for that exact address uses this
    # interface. It never matches by discovery order.
    route_pinned: bool = False

    def as_dict(self) -> dict[str, str | bool]:
        out: dict[str, str | bool] = {"interface": self.interface, "cidr": self.cidr, "link_local": self.link_local}
        if self.route_pinned:
            # Only written when set, so earlier policy files keep their fingerprint.
            out["route_pinned"] = True
        return out


@dataclass(frozen=True)
class Policy:
    enabled: tuple[EnabledPrefix, ...]

    def as_dict(self) -> dict[str, object]:
        items = [item.as_dict() for item in sorted(self.enabled, key=lambda e: (e.interface, e.cidr))]
        return {"version": _VERSION, "enabled": items}

    def fingerprint(self) -> str:
        return sha256_text(canonical(self.as_dict()))


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    interface: str = ""
    cidr: str = ""
    address: str = ""


def load_policy(path: Path) -> Policy:
    if not path.exists():
        return Policy(enabled=())
    if path.is_symlink():
        raise SSHushError("symlink_refused", "policy file is a symlink")
    raw = json.loads(read_nofollow(path).decode("utf-8"))
    if not isinstance(raw, dict) or raw.get("version") != _VERSION:
        raise ValidationError("policy file version is not supported")
    enabled: list[EnabledPrefix] = []
    for item in raw.get("enabled", []):
        if not isinstance(item, dict):
            raise ValidationError("policy entry is not an object")
        iface = interface_name(str(item.get("interface", "")))
        cidr = str(item.get("cidr", ""))
        link_local = bool(item.get("link_local", False))
        network = ipaddress.ip_network(cidr, strict=True)
        if network.prefixlen == 0:
            raise ValidationError("default route cannot be an approved prefix")
        enabled.append(EnabledPrefix(iface, str(network), link_local, bool(item.get("route_pinned", False))))
    return Policy(enabled=tuple(enabled))


def save_policy(path: Path, policy: Policy) -> None:
    atomic_write(path, (json.dumps(policy.as_dict(), indent=2, sort_keys=True) + "\n").encode("utf-8"), 0o600)


def _exact_discovered(discovery: Discovery, interface: str, cidr: str) -> Prefix:
    for prefix in discovery.prefixes:
        if prefix.interface == interface and prefix.cidr == cidr:
            return prefix
    raise PolicyDenied("that prefix is not an exact discovered interface prefix")


def enable_prefix(policy: Policy, discovery: Discovery, interface: str, cidr: str) -> Policy:
    iface = interface_name(interface)
    network = ipaddress.ip_network(cidr, strict=True)
    if network.prefixlen == 0:
        raise PolicyDenied("refusing the default route")
    found = _exact_discovered(discovery, iface, str(network))
    entry = EnabledPrefix(iface, found.cidr, found.link_local)
    if entry in policy.enabled:
        return policy
    return Policy(enabled=policy.enabled + (entry,))


def pinned_holder(discovery: Discovery, interface: str, cidr: str) -> Prefix | None:
    """The discovered prefix on ``interface`` that contains ``cidr`` (a route-pinned range), if any."""
    network = ipaddress.ip_network(cidr, strict=True)
    for prefix in discovery.prefixes:
        if prefix.interface != interface:
            continue
        held = ipaddress.ip_network(prefix.cidr, strict=True)
        if held.version == network.version and network.subnet_of(held):  # type: ignore[arg-type]
            return prefix
    return None


def enable_pinned(policy: Policy, discovery: Discovery, interface: str, cidr: str) -> Policy:
    """Approve a range (or one /32 host) on one interface, checked against the live route per address."""
    iface = interface_name(interface)
    network = ipaddress.ip_network(cidr, strict=True)
    if network.prefixlen == 0:
        raise PolicyDenied("refusing the default route")
    if pinned_holder(discovery, iface, str(network)) is None:
        raise PolicyDenied(f"{iface} holds no discovered prefix that contains {network}")
    entry = EnabledPrefix(iface, str(network), bool(network.network_address.is_link_local), True)
    if entry in policy.enabled:
        return policy
    return Policy(enabled=policy.enabled + (entry,))


def disable_prefix(policy: Policy, interface: str, cidr: str) -> Policy:
    iface = interface_name(interface)
    network = str(ipaddress.ip_network(cidr, strict=True))
    return Policy(
        enabled=tuple(
            item for item in policy.enabled if not (item.interface == iface and item.cidr == network)
        )
    )


def _host_usable(
    addr: ipaddress.IPv4Address | ipaddress.IPv6Address,
    network: ipaddress.IPv4Network | ipaddress.IPv6Network,
) -> bool:
    if network.prefixlen == network.max_prefixlen:
        return addr in network
    if addr == network.network_address:
        return False
    if isinstance(network, ipaddress.IPv4Network) and addr == network.broadcast_address:
        return False
    return addr in network


def evaluate_address(
    address: str,
    policy: Policy,
    discovery: Discovery,
    main_routes: list[MainRoute],
    *,
    interface_preference: str = "",
) -> Decision:
    try:
        normalized = normalize_ip(address)
    except ValidationError as exc:
        return Decision(False, exc.message, address=address)
    parsed_any = ipaddress.ip_address(normalized.split("%", 1)[0])
    pinned = [
        item for item in policy.enabled
        if item.route_pinned and parsed_any.version == ipaddress.ip_network(item.cidr).version
        and parsed_any in ipaddress.ip_network(item.cidr)
    ]
    if pinned:
        best_pin = max(pinned, key=lambda item: ipaddress.ip_network(item.cidr).prefixlen)
        return _evaluate_pinned(normalized, best_pin, discovery, main_routes, interface_preference)
    try:
        iface, cidr = connected_egress(normalized, discovery, main_routes)
    except Exception as exc:
        return Decision(False, str(exc), address=normalized)
    if interface_preference and iface != interface_preference:
        return Decision(
            False, "egress interface does not match the device preference", iface, cidr, normalized
        )
    parsed = ipaddress.ip_address(normalized.split("%", 1)[0])
    network = ipaddress.ip_network(cidr, strict=True)
    if not _host_usable(parsed, network):
        return Decision(False, "address is a network or broadcast address", iface, cidr, normalized)
    match = next((item for item in policy.enabled if item.interface == iface and item.cidr == cidr), None)
    if match is None:
        return Decision(False, "prefix is discovered but not explicitly enabled", iface, cidr, normalized)
    # Stale file entries that no longer match a live prefix were already excluded.
    if parsed.is_link_local and not match.link_local:
        return Decision(
            False, "link-local address requires an explicit link-local prefix", iface, cidr, normalized
        )
    if match.link_local and not parsed.is_link_local:
        return Decision(
            False, "link-local prefix cannot authorize a non-link-local address", iface, cidr, normalized
        )
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.is_link_local:
        zone = normalized.split("%", 1)[1]
        if zone != iface:
            return Decision(
                False, "link-local zone does not match the egress interface", iface, cidr, normalized
            )
    return Decision(True, "explicit prefix and connected route", iface, cidr, normalized)


def _evaluate_pinned(
    normalized: str,
    entry: EnabledPrefix,
    discovery: Discovery,
    main_routes: list[MainRoute],
    interface_preference: str,
) -> Decision:
    """Allow only if the live route for this exact address leaves through the pinned interface.

    Route evidence is the OS's own answer (macOS `route -n get <ip>`, or the
    longest matching Linux routes). Missing evidence, a default or gateway
    route, a route via another interface, or equal routes on two interfaces
    all fail closed.
    """
    parsed = ipaddress.ip_address(normalized.split("%", 1)[0])
    network = ipaddress.ip_network(entry.cidr, strict=True)
    iface = entry.interface

    def deny(reason: str) -> Decision:
        return Decision(False, reason, iface, entry.cidr, normalized)

    holder = pinned_holder(discovery, iface, entry.cidr)
    if holder is None:
        return deny(f"not_on_link: {iface} no longer holds a prefix containing the pinned {entry.cidr}")
    if holder.address and ipaddress.ip_address(holder.address.split("%", 1)[0]) == parsed:
        return deny("address is this machine's own address")
    covering = [r for r in main_routes if r.network.version == parsed.version and parsed in r.network]
    specific = [r for r in covering if not r.is_default]
    if not specific:
        return deny("not_on_link: no route evidence for this address other than the default route; failing closed")
    longest_len = max(r.network.prefixlen for r in specific)
    longest = [r for r in specific if r.network.prefixlen == longest_len]
    if any(not r.on_link for r in longest):
        return deny("gateway_route: a gateway or VPN route covers this address")
    used = sorted({r.interface for r in longest})
    if used != [iface]:
        return deny(f"route_mismatch: the OS routes {parsed} via {', '.join(used)}, not the pinned {iface}")
    if interface_preference and iface != interface_preference:
        return deny("egress interface does not match the device preference")
    if not _host_usable(parsed, network):
        return deny("address is a network or broadcast address")
    if parsed.is_link_local != entry.link_local:
        return deny("link-local status of the address and the pinned prefix differ")
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.is_link_local:
        if normalized.split("%", 1)[1] != iface:
            return deny("link-local zone does not match the egress interface")
    return Decision(True, f"route-pinned prefix; the OS routes this address via {iface}", iface, entry.cidr, normalized)


def current_linux_routes() -> list[MainRoute]:
    from sshush.discover import parse_proc_ipv6_route

    routes = parse_proc_net_route(linux_route_text())
    ipv6 = Path("/proc/net/ipv6_route")
    if ipv6.is_file() and not ipv6.is_symlink():
        routes.extend(parse_proc_ipv6_route(ipv6.read_text(encoding="utf-8", errors="replace")))
    return routes


def observe_routes(
    targets: list[str],
    port: int,
    resolver: Callable[[str, int], list[str]] | None = None,
    clock: object | None = None,
) -> list[MainRoute]:
    """Resolve every target to numeric addresses, then load on-link route evidence.

    Darwin and Linux share this path. Injected route tables are the caller's job.
    """
    from sshush.dnsguard import numeric_answers

    seen: list[str] = []
    for target in targets:
        for item in numeric_answers(str(target), port, resolver):
            if item not in seen:
                seen.append(item)
    if not seen:
        raise PolicyDenied("no numeric addresses to check")
    if clock is None:
        return platform_routes(seen)
    return platform_routes(seen, clock)


def darwin_route_argv(normalized: str) -> list[str]:
    """`route -n get` argv. IPv6 needs -inet6; a link-local zone is kept for scoping."""
    import ipaddress

    bare = normalized.split("%", 1)[0]
    if ipaddress.ip_address(bare).version == 6:
        return ["route", "-n", "get", "-inet6", normalized]
    return ["route", "-n", "get", bare]


_NO_ROUTE = ("not in table", "network is unreachable", "no route to host")


def darwin_no_route(stdout: str, stderr: str) -> bool:
    """True only for the BSD route tool's explicit "no route" answers."""
    text = f"{stdout}\n{stderr}".lower()
    return any(item in text for item in _NO_ROUTE)


def platform_routes(addresses: list[str], clock: object | None = None) -> list[MainRoute]:
    """Load the route cross-check for this OS. Unsupported platforms fail closed."""
    import sys

    from sshush.discover import parse_route_get
    from sshush.ssh import StepClock, run_group
    from sshush.validate import normalize_ip

    if isinstance(clock, StepClock) and clock.expired():
        raise SSHushError("timeout", "the step exceeded its deadline before the route check")
    if sys.platform.startswith("linux"):
        routes = current_linux_routes()
        if isinstance(clock, StepClock) and clock.expired():
            raise SSHushError("timeout", "the step exceeded its deadline during the route check")
        return routes
    if sys.platform == "darwin":
        routes: list[MainRoute] = []
        answered = 0
        for address in addresses:
            if isinstance(clock, StepClock) and clock.expired():
                raise SSHushError("timeout", "the step exceeded its deadline before the route check")
            normalized = normalize_ip(address)
            limit = 3.0 if not isinstance(clock, StepClock) else min(3.0, max(0.05, clock.remaining()))
            try:
                proc = run_group(
                    darwin_route_argv(normalized),
                    timeout=limit,
                    cancel=clock.cancel if isinstance(clock, StepClock) else None,
                )
            except SSHushError as exc:
                if exc.code == "timeout":
                    raise
                raise CapabilityError("route_unsupported", "macOS route lookup failed") from exc
            except OSError as exc:
                raise CapabilityError("route_unsupported", "macOS route lookup failed") from exc
            if proc.returncode != 0:
                if darwin_no_route(proc.stdout, proc.stderr):
                    # No route for this address only: no evidence is recorded,
                    # so evaluation of this target still fails closed.
                    answered += 1
                    continue
                raise CapabilityError("route_unsupported", "macOS route lookup failed")
            routes.append(parse_route_get(proc.stdout, normalized))
            answered += 1
        if not answered:
            raise CapabilityError("route_unsupported", "no addresses were available for a macOS route check")
        return routes
    raise CapabilityError("route_unsupported", f"route lookup is not implemented for {sys.platform}")


def evaluate_with_host(
    address: str,
    policy: Policy,
    *,
    interface_preference: str = "",
    discovery: Discovery | None = None,
    routes: list[MainRoute] | None = None,
) -> Decision:
    try:
        snap = discovery if discovery is not None else discover_host()
    except Exception as exc:
        return Decision(False, f"interface discovery failed closed: {exc}", address=address)
    if routes is None:
        import sys

        if sys.platform.startswith("linux"):
            try:
                routes = current_linux_routes()
            except Exception as exc:
                return Decision(False, f"route table unavailable, failing closed: {exc}", address=address)
        elif sys.platform == "darwin":
            return _evaluate_darwin(address, policy, snap, interface_preference)
        else:
            return Decision(False, "route lookup is unsupported on this OS; failing closed", address=address)
    return evaluate_address(
        address,
        policy,
        snap,
        routes,
        interface_preference=interface_preference,
    )


def _evaluate_darwin(
    address: str, policy: Policy, discovery: Discovery, interface_preference: str
) -> Decision:
    """Confirm macOS egress with `route -n get`. Untested on a Mac in this tree's CI host."""
    import subprocess

    from sshush.discover import parse_route_get
    from sshush.validate import normalize_ip

    try:
        normalized = normalize_ip(address)
    except ValidationError as exc:
        return Decision(False, exc.message, address=address)
    try:
        proc = subprocess.run(
            darwin_route_argv(normalized),
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return Decision(False, f"macOS route lookup failed closed: {exc}", address=normalized)
    if proc.returncode != 0:
        if darwin_no_route(proc.stdout, proc.stderr):
            return Decision(False, "no route to this address; failing closed", address=normalized)
        return Decision(False, "macOS route lookup failed closed", address=normalized)
    try:
        observed = parse_route_get(proc.stdout, normalized)
    except Exception as exc:
        return Decision(False, f"macOS route output rejected: {exc}", address=normalized)
    if observed.is_default:
        return Decision(False, "address egresses via the default route", address=normalized)
    return evaluate_address(
        normalized,
        policy,
        discovery,
        [observed],
        interface_preference=interface_preference,
    )
