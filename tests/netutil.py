"""Pick a directly attached address on this host (Linux or macOS). No packets are sent."""

from __future__ import annotations

from sshush.backend import Backend
from sshush.discover import MainRoute, discover_host
from sshush.policy import Policy, enable_prefix, evaluate_address, platform_routes


def host_routes(addresses: list[str] | None = None) -> list[MainRoute]:
    """Route evidence from the same source the app uses: /proc on Linux, `route -n get` on macOS."""
    if addresses is None:
        addresses = [item.address for item in discover_host().prefixes if not item.link_local]
    return platform_routes(addresses)


def enable_on_link(backend: Backend) -> str:
    found = discover_host()
    ranked = sorted(
        found.prefixes,
        key=lambda item: (item.interface in {"lo", "lo0", "docker0"}, item.link_local, item.interface),
    )
    for prefix in ranked:
        if prefix.link_local:
            continue
        try:
            candidate = enable_prefix(Policy(enabled=()), found, prefix.interface, prefix.cidr)
        except Exception:
            continue
        try:
            routes = host_routes([prefix.address])
        except Exception:
            continue
        if not evaluate_address(prefix.address, candidate, found, routes).allowed:
            continue
        backend.enable_discovered(found.prefixes.index(prefix), f"APPROVE {prefix.interface} {prefix.cidr}")
        return prefix.address
    raise AssertionError("no directly attached prefix could be verified on this host")
