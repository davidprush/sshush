"""Darwin route evidence, simulated from macOS 27 `route -n get` shapes.

These are fixture simulations on any OS, not a Mac run. The self-address
shape reproduces the rc3 failure seen on macOS 27.2 (en0 192.0.2.214).
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

import sshush.policy as policy_mod
from sshush.discover import Discovery, Prefix, parse_route_get
from sshush.policy import Policy, enable_prefix, evaluate_address

FIX = Path(__file__).parent / "fixtures"
EN0 = Prefix("en0", "192.0.2.0/24", False, "192.0.2.214")
LO0 = Prefix("lo0", "127.0.0.0/8", False, "127.0.0.1")
DISC = Discovery("ifconfig", (LO0, EN0))
POLICY = enable_prefix(Policy(enabled=()), DISC, "en0", "192.0.2.0/24")


def _route(name: str, address: str):
    return parse_route_get((FIX / name).read_text(), address)


def test_own_en0_address_via_lo0_local_route_is_allowed():
    route = _route("macos27-route-self.txt", "192.0.2.214")
    assert route.interface == "lo0" and route.local
    decision = evaluate_address("192.0.2.214", POLICY, DISC, [route])
    assert decision.allowed, decision.reason
    assert decision.interface == "en0"


@pytest.mark.parametrize(
    ("name", "address"),
    [("macos27-route-peer.txt", "192.0.2.20"), ("macos27-route-subnet.txt", "192.0.2.77")],
)
def test_on_link_lan_peer_link_and_cloned_routes_are_allowed(name, address):
    route = _route(name, address)
    assert route.on_link and not route.local
    assert evaluate_address(address, POLICY, DISC, [route]).allowed


def test_other_interface_still_conflicts():
    route = _route("macos27-route-utun.txt", "192.0.2.99")
    decision = evaluate_address("192.0.2.99", POLICY, DISC, [route])
    assert not decision.allowed and "route_conflict" in decision.reason


def test_lo0_without_local_flag_still_conflicts():
    route = _route("macos27-route-lo-nonlocal.txt", "192.0.2.98")
    assert not route.local
    assert not evaluate_address("192.0.2.98", POLICY, DISC, [route]).allowed


def test_local_flag_for_a_different_address_does_not_authorize_peer():
    # A LOCAL host route only counts for the address the interface owns.
    route = _route("macos27-route-self.txt", "192.0.2.214")
    fake = route.__class__(route.interface, __import__("ipaddress").ip_network("192.0.2.50/32"),
                           False, on_link=True, local=True)
    assert not evaluate_address("192.0.2.50", POLICY, DISC, [fake]).allowed


def test_gateway_and_default_still_refused():
    text = (FIX / "macos-route.txt").read_text().split("route to: 8.8.8.8")[1]
    route = parse_route_get(text, "8.8.8.8")
    assert not evaluate_address("8.8.8.8", POLICY, DISC, [route]).allowed


def test_darwin_branch_never_reads_linux_routes(monkeypatch):
    def boom():
        raise AssertionError("darwin path called current_linux_routes")

    calls: list[list[str]] = []

    class Proc:
        returncode = 0
        stdout = (FIX / "macos27-route-self.txt").read_text()

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(policy_mod, "current_linux_routes", boom)
    monkeypatch.setattr("sshush.ssh.run_group", lambda argv, **kw: calls.append(argv) or Proc())
    monkeypatch.setattr("subprocess.run", lambda argv, **kw: calls.append(argv) or Proc())
    routes = policy_mod.platform_routes(["192.0.2.214"])
    assert evaluate_address("192.0.2.214", POLICY, DISC, routes).allowed
    assert policy_mod.evaluate_with_host("192.0.2.214", POLICY, discovery=DISC).allowed
    assert all(argv[:3] == ["route", "-n", "get"] for argv in calls) and len(calls) == 2


# --- rc5: IPv6 lookups and per-address "not in table" (simulated, not a Mac run) ---

ULA = "fd15:1fdf:5327:4d46:cb9:d434:613f:4696"


def _fake_route(monkeypatch, answers):
    """answers: argv tuple -> (returncode, stdout, stderr)."""
    import subprocess

    calls: list[list[str]] = []

    def run_group(argv, **kw):
        calls.append(list(argv))
        code, out, err = answers[tuple(argv)]
        return subprocess.CompletedProcess(argv, code, out, err)

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr("sshush.ssh.run_group", run_group)
    return calls


def test_v6_uses_inet6_and_not_in_table_is_per_address(monkeypatch):
    nit = (FIX / "macos27-route-not-in-table.txt").read_text()
    calls = _fake_route(monkeypatch, {
        ("route", "-n", "get", "127.0.0.1"): (0, "destination: 127.0.0.1\n  interface: lo0\n  flags: <UP,HOST,DONE,LOCAL>\n", ""),
        ("route", "-n", "get", "-inet6", "::1"): (0, (FIX / "macos27-route6-loopback.txt").read_text(), ""),
        ("route", "-n", "get", "-inet6", ULA): (1, "", nit),
        ("route", "-n", "get", "192.0.2.214"): (0, (FIX / "macos27-route-self.txt").read_text(), ""),
    })
    routes = policy_mod.platform_routes(["127.0.0.1", "::1", ULA, "192.0.2.214"])
    assert ["route", "-n", "get", "-inet6", "::1"] in calls
    assert ["route", "-n", "get", "-inet6", ULA] in calls
    assert len(routes) == 3  # the ULA has no evidence
    assert evaluate_address("192.0.2.214", POLICY, DISC, routes).allowed
    ula_disc = Discovery("ifconfig", (EN0, Prefix("en0", "fd15:1fdf:5327:4d46::/64", False, ULA)))
    ula_pol = enable_prefix(Policy(enabled=()), ula_disc, "en0", "fd15:1fdf:5327:4d46::/64")
    denied = evaluate_address(ULA, ula_pol, ula_disc, routes)
    assert not denied.allowed and "not_on_link" in denied.reason


def test_v6_own_ula_via_lo0_local_is_allowed():
    route = parse_route_get((FIX / "macos27-route6-ula-self.txt").read_text(), ULA)
    assert route.local and route.network.prefixlen == 128
    disc = Discovery("ifconfig", (Prefix("en0", "fd15:1fdf:5327:4d46::/64", False, ULA),))
    pol = enable_prefix(Policy(enabled=()), disc, "en0", "fd15:1fdf:5327:4d46::/64")
    assert evaluate_address(ULA, pol, disc, [route]).allowed


def test_broken_route_command_still_fails_closed_for_all(monkeypatch):
    _fake_route(monkeypatch, {("route", "-n", "get", "192.0.2.214"): (64, "", "route: bad usage\n")})
    with pytest.raises(Exception) as info:
        policy_mod.platform_routes(["192.0.2.214"])
    assert "route_unsupported" in str(info.value)


def test_missing_route_binary_fails_closed(monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")

    def missing(argv, **kw):
        raise FileNotFoundError("route")

    monkeypatch.setattr("sshush.ssh.run_group", missing)
    with pytest.raises(Exception) as info:
        policy_mod.platform_routes(["192.0.2.214"])
    assert "route_unsupported" in str(info.value)


def test_evaluate_with_host_not_in_table_is_a_denial(monkeypatch):
    import subprocess

    monkeypatch.setattr(sys, "platform", "darwin")
    seen: list[list[str]] = []
    nit = (FIX / "macos27-route-not-in-table.txt").read_text()
    monkeypatch.setattr(
        "subprocess.run",
        lambda argv, **kw: seen.append(argv) or subprocess.CompletedProcess(argv, 1, "", nit),
    )
    disc = Discovery("ifconfig", (Prefix("en0", "fd15:1fdf:5327:4d46::/64", False, ULA),))
    pol = enable_prefix(Policy(enabled=()), disc, "en0", "fd15:1fdf:5327:4d46::/64")
    decision = policy_mod.evaluate_with_host(ULA, pol, discovery=disc)
    assert not decision.allowed and "no route" in decision.reason
    assert seen[0][:4] == ["route", "-n", "get", "-inet6"]
