"""Resolve a name, require every answer to pass policy, then pin one address.

A mixed local and public answer rejects the whole name. Family preference only
chooses among answers that already passed; it cannot hide a rejected answer.
"""

from __future__ import annotations

import socket
from collections.abc import Callable
from dataclasses import dataclass

from sshush.discover import Discovery, MainRoute
from sshush.errors import PolicyDenied, SSHushError, ValidationError
from sshush.policy import Decision, Policy, evaluate_address
from sshush.validate import family_preference, host_token, is_ip_literal, normalize_ip
from sshush.validate import port as parse_port

Resolver = Callable[[str, int], list[str]]


@dataclass(frozen=True)
class Resolution:
    host: str
    addresses: tuple[str, ...]
    decisions: tuple[Decision, ...]
    pinned: str

    def as_dict(self) -> dict[str, object]:
        return {
            "host": self.host,
            "addresses": list(self.addresses),
            "pinned": self.pinned,
            "decisions": [
                {
                    "address": item.address,
                    "allowed": item.allowed,
                    "reason": item.reason,
                    "interface": item.interface,
                }
                for item in self.decisions
            ],
        }


def numeric_answers(host: str, port_value: int, resolver: Resolver | None = None) -> list[str]:
    """Return every numeric answer. DNS names are resolved before any route lookup."""
    token = host_token(host)
    number = parse_port(port_value)
    if is_ip_literal(token):
        return [normalize_ip(token)]
    lookup = resolver or system_resolver
    found = [normalize_ip(item) for item in lookup(token, number)]
    if not found:
        raise PolicyDenied("DNS returned no addresses")
    return found


def dns_argv(host: str, port: int) -> list[str]:
    """Child process for one lookup. Tests may replace this with a slow command."""
    import sys

    script = """import json, socket, sys
host, port = sys.argv[1], int(sys.argv[2])
infos = socket.getaddrinfo(host, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
rows = []
for family, _t, _p, _c, sockaddr in infos:
    ip = str(sockaddr[0])
    if family == socket.AF_INET6 and len(sockaddr) >= 4 and sockaddr[3]:
        ip = "%s%%%s" % (ip, socket.if_indextoname(sockaddr[3]))
    if ip not in rows:
        rows.append(ip)
print(json.dumps(rows))
"""
    return [sys.executable, "-c", script, host, str(port)]


def bounded_resolver(clock: object) -> Resolver:
    """Name lookup for one workflow step. Standalone callers keep ``system_resolver``."""
    from sshush.ssh import StepClock

    if not isinstance(clock, StepClock):
        raise ValidationError("a step deadline is required for a bounded lookup")
    step_clock = clock

    def resolver(host: str, port: int, _clock: StepClock = step_clock) -> list[str]:
        return resolve_with_deadline(host, port, _clock)

    return resolver


def resolve_with_deadline(host: str, port: int, clock: object) -> list[str]:
    """Resolve one host. A name lookup is a killed process group, not a leftover thread.

    ``socket.getaddrinfo`` cannot be interrupted inside this process. The workflow
    path runs it in a child and kills that child when the step deadline fires,
    then waits until the child is gone before returning. An IP literal does not
    spawn a process. The result is not used after the deadline.
    """
    import json

    from sshush.ssh import StepClock, run_group

    if not isinstance(clock, StepClock):
        raise ValidationError("a step deadline is required for a bounded lookup")
    token = host_token(host)
    if is_ip_literal(token):
        if clock.expired():
            raise SSHushError("timeout", "the step exceeded its deadline")
        return [normalize_ip(token)]
    if clock.expired():
        raise SSHushError("timeout", "the step exceeded its deadline before DNS")
    completed = run_group(dns_argv(token, port), timeout=max(0.05, clock.remaining()), cancel=clock.cancel)
    if completed.returncode != 0:
        raise PolicyDenied("DNS lookup failed")
    try:
        rows = json.loads(completed.stdout or "[]")
    except json.JSONDecodeError as exc:
        raise PolicyDenied("DNS lookup returned an unreadable result") from exc
    found = [normalize_ip(item) for item in rows]
    if not found:
        raise PolicyDenied("DNS returned no addresses")
    if clock.expired():
        raise SSHushError("timeout", "the step exceeded its deadline after DNS")
    return found


def system_resolver(host: str, port: int) -> list[str]:
    """AF_UNSPEC lookup. Tests inject a fake resolver and must not rely on this."""
    try:
        infos = socket.getaddrinfo(host, port, socket.AF_UNSPEC, socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise PolicyDenied(f"DNS lookup failed: {exc}") from exc
    found: list[str] = []
    for family, _type, _proto, _canon, sockaddr in infos:
        ip = str(sockaddr[0])
        if family == socket.AF_INET6 and len(sockaddr) >= 4 and sockaddr[3]:
            try:
                ip = f"{ip}%{socket.if_indextoname(sockaddr[3])}"
            except OSError as exc:
                raise PolicyDenied("DNS returned a scoped address with an unknown zone") from exc
        normalized = normalize_ip(ip)
        if normalized not in found:
            found.append(normalized)
    if not found:
        raise PolicyDenied("DNS returned no addresses")
    return found


def _order(addresses: list[str], preference: str) -> list[str]:
    if preference == "any":
        return sorted(addresses, key=lambda item: (":" in item, item))
    want_v6 = preference == "ipv6"

    def key(item: str) -> tuple[int, str]:
        is_v6 = ":" in item.split("%", 1)[0]
        return (0 if is_v6 == want_v6 else 1, item)

    return sorted(addresses, key=key)


def resolve_and_pin(
    host: str,
    port_value: int,
    policy: Policy,
    discovery: Discovery,
    routes: list[MainRoute],
    *,
    family: str = "any",
    interface_preference: str = "",
    resolver: Resolver | None = None,
    expected_addresses: tuple[str, ...] | None = None,
    expected_pin: str | None = None,
) -> Resolution:
    token = host_token(host)
    number = parse_port(port_value)
    preference = family_preference(family)
    del number  # port is not used to widen policy; it is part of the caller's pin
    if is_ip_literal(token):
        addresses = [normalize_ip(token)]
    else:
        lookup = resolver or system_resolver
        addresses = [normalize_ip(item) for item in lookup(token, port_value)]
    if not addresses:
        raise PolicyDenied("no addresses to evaluate")
    decisions = tuple(
        evaluate_address(
            item,
            policy,
            discovery,
            routes,
            interface_preference=interface_preference,
        )
        for item in addresses
    )
    rejected = [item for item in decisions if not item.allowed]
    if rejected:
        reasons = "; ".join(f"{item.address}: {item.reason}" for item in rejected)
        raise PolicyDenied(f"refusing name because at least one answer failed policy ({reasons})")
    if expected_addresses is not None and tuple(addresses) != tuple(expected_addresses):
        raise PolicyDenied("DNS answers changed since the preview; approval was not expanded")
    ordered = _order(list(addresses), preference)
    if interface_preference:
        matching = [
            item
            for item in ordered
            if next(d.interface == interface_preference for d in decisions if d.address == item)
        ]
        if not matching:
            raise PolicyDenied("no answer used the preferred interface")
        ordered = matching
    pinned = ordered[0]
    if expected_pin is not None and pinned != expected_pin:
        raise PolicyDenied("pinned address would change; approval was not expanded")
    return Resolution(host=token, addresses=tuple(addresses), decisions=decisions, pinned=pinned)


def assert_same_resolution(previous: Resolution, current: Resolution) -> None:
    if previous.addresses != current.addresses or previous.pinned != current.pinned:
        raise PolicyDenied("resolution set changed")
    if previous.host != current.host:
        raise ValidationError("host changed")
