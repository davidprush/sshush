"""0.6.0rc3: numbered discovery, approval by name, and route-pinned Thunderbolt prefixes.

The Mac fakes reproduce what a live run saw: on Host-A (en2) and Host-C (en3) a
second adapter holds 169.254.0.0/16 and ifconfig lists it before bridge0, so
an exact bridge0 169.254.0.0/16 approval is denied with route_conflict even
though `route -n get` answers bridge0. Host-B's extra adapters (en9, en12)
come after bridge0, so the same approval passes there.
"""

from __future__ import annotations

import json

import pytest

from sshush.backend import Backend
from sshush.discover import Discovery, Prefix, parse_route_get
from sshush.errors import SSHushError
from sshush.policy import EnabledPrefix, Policy, enable_pinned, evaluate_address, load_policy, save_policy

LAN = Prefix("en0", "192.0.2.0/24", False, "")
BRIDGE16 = EnabledPrefix("bridge0", "169.254.0.0/16", True)
PINNED = EnabledPrefix("bridge0", "169.254.77.0/24", True, True)
WIFI = EnabledPrefix("en0", "192.0.2.0/24", False)

MACS = {
    "host-a": (Discovery("ifconfig", (Prefix("en0", "192.0.2.0/24", False, "192.0.2.28"),
                                      Prefix("en2", "169.254.0.0/16", True, "169.254.186.105"),
                                      Prefix("bridge0", "169.254.0.0/16", True, "169.254.77.4"))),
               ["169.254.77.2", "169.254.77.3"]),
    "host-c": (Discovery("ifconfig", (Prefix("en0", "192.0.2.0/24", False, "192.0.2.45"),
                                         Prefix("en3", "169.254.0.0/16", True, "169.254.208.45"),
                                         Prefix("bridge0", "169.254.0.0/16", True, "169.254.77.3"))),
                  ["169.254.77.2", "169.254.77.4"]),
    "host-b": (Discovery("ifconfig", (Prefix("en0", "192.0.2.0/24", False, "192.0.2.105"),
                                        Prefix("bridge0", "169.254.0.0/16", True, "169.254.77.2"),
                                        Prefix("en9", "169.254.0.0/16", True, "169.254.40.7"),
                                        Prefix("en12", "169.254.0.0/16", True, "169.254.77.9"))),
                 ["169.254.77.3", "169.254.77.4"]),
}


def route_get(address: str, interface: str, *, gateway: bool = False, default: bool = False):
    """A fake `route -n get <address>` answer, parsed by the real parser."""
    dest = "default" if default else "169.254.0.0"
    flags = "<UP,GATEWAY,DONE,STATIC,PRCLONING>" if gateway or default else "<UP,DONE,CLONING,STATIC>"
    text = (f"   route to: {address}\ndestination: {dest}\n       mask: 255.255.0.0\n  interface: {interface}\n"
            f"      flags: {flags}\n")
    return [parse_route_get(text, address)]


@pytest.mark.parametrize("mac", sorted(MACS))
def test_reproduce_bridge16_conflict_and_pinned_fix(mac):
    discovery, peers = MACS[mac]
    plain = Policy((WIFI, BRIDGE16))
    pinned = Policy((WIFI, BRIDGE16, PINNED))
    for peer in peers:
        before = evaluate_address(peer, plain, discovery, route_get(peer, "bridge0"))
        if mac == "host-b":
            assert before.allowed, before  # bridge0 is listed before en9/en12
        else:
            assert not before.allowed and before.reason.startswith("route_conflict"), before
        after = evaluate_address(peer, pinned, discovery, route_get(peer, "bridge0"))
        assert after.allowed and after.interface == "bridge0" and after.cidr == "169.254.77.0/24", after
        # Still denied when the real route goes elsewhere.
        other = next(p.interface for p in discovery.prefixes if p.interface not in {"en0", "bridge0"})
        wrong = evaluate_address(peer, pinned, discovery, route_get(peer, other))
        assert not wrong.allowed and wrong.reason.startswith("route_mismatch") and other in wrong.reason


def test_pinned_prefix_fails_closed():
    discovery, _ = MACS["host-a"]
    policy = Policy((PINNED,))
    peer = "169.254.77.2"
    assert not evaluate_address(peer, policy, discovery, []).allowed  # no route evidence
    assert not evaluate_address(peer, policy, discovery, route_get(peer, "bridge0", gateway=True)).allowed
    assert not evaluate_address(peer, policy, discovery, route_get(peer, "en0", default=True)).allowed
    # Two equal routes on different interfaces (Linux-style evidence) is ambiguous: denied.
    assert not evaluate_address(peer, policy, discovery, route_get(peer, "bridge0") + route_get(peer, "en2")).allowed
    # Outside the pinned range falls back to the normal rules (and the /16 is not approved here).
    assert not evaluate_address("169.254.9.9", policy, discovery, route_get("169.254.9.9", "bridge0")).allowed
    # Network and broadcast of the pinned range, and this Mac's own bridge0 address.
    for addr in ("169.254.77.0", "169.254.77.255", "169.254.77.4"):
        assert not evaluate_address(addr, policy, discovery, route_get(addr, "bridge0")).allowed
    # bridge0 lost its link-local address: the pin no longer applies.
    gone = Discovery("ifconfig", (LAN, Prefix("en2", "169.254.0.0/16", True, "169.254.186.105")))
    decision = evaluate_address(peer, policy, gone, route_get(peer, "bridge0"))
    assert not decision.allowed and "no longer holds" in decision.reason
    # Device interface preference is still enforced.
    assert not evaluate_address(peer, policy, discovery, route_get(peer, "bridge0"), interface_preference="en0").allowed


def test_exact_host_pin_and_enable_rules():
    discovery, _ = MACS["host-c"]
    policy = enable_pinned(Policy(()), discovery, "bridge0", "169.254.77.4/32")
    assert policy.enabled[0].route_pinned and policy.enabled[0].link_local
    assert evaluate_address("169.254.77.4", policy, discovery, route_get("169.254.77.4", "bridge0")).allowed
    assert not evaluate_address("169.254.77.2", policy, discovery, route_get("169.254.77.2", "bridge0")).allowed
    with pytest.raises(SSHushError):
        enable_pinned(Policy(()), discovery, "bridge0", "10.0.0.0/24")  # not inside anything bridge0 holds
    with pytest.raises(SSHushError):
        enable_pinned(Policy(()), discovery, "en0", "169.254.77.0/24")  # en0 does not hold 169.254


def test_policy_file_stays_compatible(tmp_path):
    path = tmp_path / "policy.json"
    save_policy(path, Policy((WIFI, BRIDGE16)))
    before = path.read_text()
    assert "route_pinned" not in before  # rc2 files and fingerprints are unchanged
    save_policy(path, Policy((WIFI, BRIDGE16, PINNED)))
    loaded = load_policy(path)
    assert PINNED in loaded.enabled and BRIDGE16 in loaded.enabled
    assert json.loads(path.read_text())["version"] == 1


def _cli(tmp_path, monkeypatch, *args):
    from sshush.cli import main

    discovery, _ = MACS["host-a"]
    monkeypatch.setattr("sshush.backend.discover_host", lambda: discovery)
    return main(["--state", str(tmp_path / "state"), "policy", *args])


def test_discover_prints_indexes_and_enable_by_name(tmp_path, monkeypatch, capsys):
    assert _cli(tmp_path, monkeypatch, "discover") == 0
    out = capsys.readouterr().out
    lines = [line.split() for line in out.splitlines() if line.strip()[:1].isdigit()]
    assert [row[:3] for row in lines] == [["0", "en0", "192.0.2.0/24"], ["1", "en2", "169.254.0.0/16"],
                                         ["2", "bridge0", "169.254.0.0/16"]]
    assert "--index N" in out and "APPROVE PINNED bridge0 169.254.77.0/24" in out
    assert _cli(tmp_path, monkeypatch, "discover", "--json") == 0
    assert [p["index"] for p in json.loads(capsys.readouterr().out)["prefixes"]] == [0, 1, 2]
    # By index (0-based) and by name give the same entry.
    assert _cli(tmp_path, monkeypatch, "enable", "--index", "0", "--confirm", "APPROVE en0 192.0.2.0/24") == 0
    assert _cli(tmp_path, monkeypatch, "enable", "--interface", "bridge0", "--cidr", "169.254.0.0/16",
                "--confirm", "APPROVE bridge0 169.254.0.0/16") == 0
    # A narrower range needs the PINNED form; the plain form is refused and nothing is saved.
    assert _cli(tmp_path, monkeypatch, "enable", "--interface", "bridge0", "--cidr", "169.254.77.0/24",
                "--confirm", "APPROVE bridge0 169.254.77.0/24") != 0
    backend = Backend(tmp_path / "state", demo=False)
    assert not any(e.route_pinned for e in backend.policy().enabled)
    assert _cli(tmp_path, monkeypatch, "enable", "--interface", "bridge0", "--cidr", "169.254.77.0/24",
                "--confirm", "APPROVE PINNED bridge0 169.254.77.0/24") == 0
    enabled = backend.policy().enabled
    assert EnabledPrefix("en0", "192.0.2.0/24", False) in enabled and BRIDGE16 in enabled and PINNED in enabled
    capsys.readouterr()
    assert _cli(tmp_path, monkeypatch, "discover") == 0
    assert "Route-pinned approval: bridge0 169.254.77.0/24" in capsys.readouterr().out
    # Neither or both selectors is a usage error.
    assert _cli(tmp_path, monkeypatch, "enable", "--confirm", "x") != 0
    assert _cli(tmp_path, monkeypatch, "enable", "--index", "0", "--interface", "en0", "--cidr",
                "192.0.2.0/24", "--confirm", "x") != 0
