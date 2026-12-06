from __future__ import annotations

import ipaddress
from pathlib import Path

import pytest

from sshush.discover import (
    Discovery,
    MainRoute,
    discover_host,
    discover_linux,
    parse_ifconfig,
    parse_route_get,
)
from sshush.dnsguard import resolve_and_pin
from sshush.errors import PolicyDenied, SSHushError, ValidationError
from sshush.policy import Policy, disable_prefix, enable_prefix, evaluate_address, load_policy, save_policy
from sshush.validate import host_token, normalize_ip

FIXTURES = Path(__file__).parent / "fixtures"


def _world():
    discovery = discover_linux(ifconfig_text=(FIXTURES / "macos-ifconfig.txt").read_text())
    routes = [
        MainRoute("en0", ipaddress.ip_network("192.168.1.0/24"), False),
        MainRoute("en1", ipaddress.ip_network("10.0.0.0/24"), False),
        MainRoute("lo0", ipaddress.ip_network("127.0.0.0/8"), False),
        MainRoute("en0", ipaddress.ip_network("0.0.0.0/0"), True),
    ]
    assert isinstance(discovery, Discovery)
    return discovery, routes


def test_linux_route_fixture_parses_connected_prefixes():
    from sshush.discover import parse_proc_net_route

    routes = parse_proc_net_route((FIXTURES / "linux-route.txt").read_text())
    assert any(route.interface == "lo" and route.network.prefixlen == 8 for route in routes)
    assert any(route.is_default for route in routes)


def test_macos_ifconfig_and_route_parsers():
    parsed = parse_ifconfig((FIXTURES / "macos-ifconfig.txt").read_text())
    cidrs = {(item.interface, item.cidr) for item in parsed.prefixes}
    assert ("en0", "192.168.1.0/24") in cidrs
    assert ("lo0", "127.0.0.0/8") in cidrs
    assert ("en1", "10.0.0.0/24") in cidrs
    link = [item for item in parsed.prefixes if item.link_local and item.interface == "en0"]
    assert link and link[0].cidr == "fe80::/64"
    local = parse_route_get(
        (FIXTURES / "macos-route.txt").read_text().split("route to: 8.8.8.8")[0], "192.168.1.50"
    )
    assert local.interface == "en0" and not local.is_default
    default = parse_route_get(
        (FIXTURES / "macos-route.txt").read_text().split("route to: 8.8.8.8")[1], "8.8.8.8"
    )
    assert default.is_default


def test_private_and_local_names_are_not_enough():
    discovery, routes = _world()
    policy = Policy(enabled=())
    denied = evaluate_address("10.1.2.3", policy, discovery, routes)
    assert not denied.allowed
    denied_local = evaluate_address("192.168.1.50", policy, discovery, routes)
    assert not denied_local.allowed
    assert "enabled" in denied_local.reason


def test_explicit_prefix_allows_only_that_subnet():
    discovery, routes = _world()
    policy = enable_prefix(Policy(enabled=()), discovery, "en0", "192.168.1.0/24")
    allowed = evaluate_address("192.168.1.50", policy, discovery, routes)
    assert allowed.allowed and allowed.interface == "en0"
    public = evaluate_address("8.8.8.8", policy, discovery, routes)
    assert not public.allowed
    other_private = evaluate_address("10.0.0.9", policy, discovery, routes)
    assert not other_private.allowed
    assert evaluate_address("192.168.1.0", policy, discovery, routes).allowed is False
    assert evaluate_address("192.168.1.255", policy, discovery, routes).allowed is False


def test_default_route_cannot_be_enabled_and_stale_prefix_fails():
    discovery, routes = _world()
    with pytest.raises(PolicyDenied):
        enable_prefix(Policy(enabled=()), discovery, "en0", "0.0.0.0/0")
    with pytest.raises(PolicyDenied):
        enable_prefix(Policy(enabled=()), discovery, "en0", "8.8.8.8/32")
    policy = enable_prefix(Policy(enabled=()), discovery, "en0", "192.168.1.0/24")
    empty = discover_linux(
        ifconfig_text="lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384\n\tinet 127.0.0.1 netmask 0xff000000\n"
    )
    decision = evaluate_address("192.168.1.50", policy, empty, routes)
    assert not decision.allowed


def test_link_local_zone_and_interface_preference():
    discovery, routes = _world()
    policy = enable_prefix(Policy(enabled=()), discovery, "en0", "fe80::/64")
    assert policy.enabled[0].link_local
    # IPv4 routes alone cannot prove an IPv6 prefix is on-link.
    assert not evaluate_address("fe80::1c4a:9bff:fe22:1100%en0", policy, discovery, routes).allowed
    v6_routes = [
        *routes,
        MainRoute("en0", ipaddress.ip_network("fe80::/64"), False, on_link=True),
    ]
    ok = evaluate_address("fe80::1c4a:9bff:fe22:1100%en0", policy, discovery, v6_routes)
    assert ok.allowed
    gateway = [MainRoute("en0", ipaddress.ip_network("fe80::/64"), False, on_link=False)]
    assert not evaluate_address("fe80::1c4a:9bff:fe22:1100%en0", policy, discovery, gateway).allowed
    assert not evaluate_address("fe80::1%en1", policy, discovery, v6_routes).allowed
    with pytest.raises(ValidationError):
        normalize_ip("fe80::1")
    prefer = evaluate_address("192.168.1.50", policy, discovery, routes, interface_preference="en1")
    assert not prefer.allowed


def test_equal_prefix_and_gateway_routes_fail_closed():
    discovery, routes = _world()
    policy = enable_prefix(Policy(enabled=()), discovery, "en0", "192.168.1.0/24")
    conflict = [
        MainRoute("en0", ipaddress.ip_network("192.168.1.0/24"), False, on_link=True),
        MainRoute("en1", ipaddress.ip_network("192.168.1.0/24"), False, on_link=True),
    ]
    assert not evaluate_address("192.168.1.50", policy, discovery, conflict).allowed
    gateway = [MainRoute("en0", ipaddress.ip_network("192.168.1.0/24"), False, on_link=False)]
    denied = evaluate_address("192.168.1.50", policy, discovery, gateway)
    assert not denied.allowed
    assert "gateway" in denied.reason
    gone = discover_linux(
        ifconfig_text="lo0: flags=8049<UP,LOOPBACK,RUNNING,MULTICAST> mtu 16384\n\tinet 127.0.0.1 netmask 0xff000000\n"
    )
    assert not evaluate_address("192.168.1.50", policy, gone, routes).allowed
    revoked = disable_prefix(policy, "en0", "192.168.1.0/24")
    assert not evaluate_address("192.168.1.50", revoked, discovery, routes).allowed


def test_malicious_dns_and_control_characters():
    discovery, routes = _world()
    policy = enable_prefix(Policy(enabled=()), discovery, "en0", "192.168.1.0/24")

    def resolver(host: str, port: int) -> list[str]:
        assert host == "printer.local"
        return ["192.168.1.50", "8.8.8.8"]

    with pytest.raises(PolicyDenied):
        resolve_and_pin("printer.local", 22, policy, discovery, routes, resolver=resolver)
    called = {"n": 0}

    def boom(host: str, port: int) -> list[str]:
        called["n"] += 1
        return ["192.168.1.50"]

    with pytest.raises(ValidationError):
        resolve_and_pin("host\nProxyCommand evil", 22, policy, discovery, routes, resolver=boom)
    with pytest.raises(ValidationError):
        resolve_and_pin("-oProxyCommand=evil", 22, policy, discovery, routes, resolver=boom)
    with pytest.raises(ValidationError):
        host_token("bad host")
    with pytest.raises(ValidationError):
        host_token("user@host")
    assert called["n"] == 0
    # .local is allowed only when every answer is inside the enabled prefix.
    resolution = resolve_and_pin(
        "printer.local",
        22,
        policy,
        discovery,
        routes,
        resolver=lambda host, port: ["192.168.1.50"],
    )
    assert resolution.pinned == "192.168.1.50"


def test_resolution_set_cannot_change_under_an_approval():
    discovery, routes = _world()
    policy = enable_prefix(Policy(enabled=()), discovery, "en0", "192.168.1.0/24")
    with pytest.raises(PolicyDenied):
        resolve_and_pin(
            "printer.local",
            22,
            policy,
            discovery,
            routes,
            resolver=lambda host, port: ["192.168.1.40", "192.168.1.50"],
            expected_addresses=("192.168.1.50",),
            expected_pin="192.168.1.50",
        )


def test_live_linux_discovery_fail_closed_for_public_addresses():
    found = discover_host()
    assert found.prefixes
    from tests.netutil import host_routes

    # Like the app (observe_routes), gather evidence for every address that is evaluated.
    evaluated = ["8.8.8.8", "1.1.1.1"] + [item.address for item in found.prefixes if not item.link_local]
    routes = host_routes(evaluated)
    policy = Policy(enabled=())
    assert evaluate_address("8.8.8.8", policy, found, routes).allowed is False
    assert evaluate_address("1.1.1.1", policy, found, routes).allowed is False
    chosen = None
    enabled = policy
    for prefix in found.prefixes:
        if prefix.link_local:
            continue
        candidate = enable_prefix(Policy(enabled=()), found, prefix.interface, prefix.cidr)
        if evaluate_address(prefix.address, candidate, found, routes).allowed:
            chosen = prefix
            enabled = candidate
            break
    assert chosen is not None
    assert evaluate_address("8.8.8.8", enabled, found, routes).allowed is False
    assert evaluate_address("1.1.1.1", enabled, found, routes).allowed is False


def test_policy_file_roundtrip_refuses_symlink(tmp_path: Path):
    path = tmp_path / "policy.json"
    discovery, _routes = _world()
    policy = enable_prefix(Policy(enabled=()), discovery, "en0", "192.168.1.0/24")
    save_policy(path, policy)
    assert load_policy(path).fingerprint() == policy.fingerprint()
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    link = tmp_path / "linked.json"
    link.symlink_to(outside)
    with pytest.raises(SSHushError):
        load_policy(link)
    assert outside.read_text() == "{}"
