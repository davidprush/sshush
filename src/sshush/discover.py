"""Cautious local interface discovery. Fail closed when the platform is unsupported.

Linux uses ioctl and /proc. macOS parsers consume ifconfig and `route -n get`
text. Neither path treats an address as local merely because it is RFC1918.
"""

from __future__ import annotations

import ipaddress
import re
import socket
import struct
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from sshush.errors import CapabilityError, ValidationError
from sshush.validate import interface_name, normalize_ip

_IFCONFIG_INET = re.compile(r"inet\s+(\d+\.\d+\.\d+\.\d+)\s+netmask\s+(0x[0-9a-fA-F]+|\d+\.\d+\.\d+\.\d+)")
_IFCONFIG_INET6 = re.compile(
    r"inet6\s+([0-9a-fA-F:%]+)(?:%\w+)?\s+prefixlen\s+(\d+)",
)
_IFACE_HEADER = re.compile(r"^([A-Za-z][A-Za-z0-9._:-]{0,31}):")


@dataclass(frozen=True)
class Prefix:
    interface: str
    cidr: str
    link_local: bool
    address: str

    def as_dict(self) -> dict[str, str | bool]:
        return {
            "interface": self.interface,
            "cidr": self.cidr,
            "link_local": self.link_local,
            "address": self.address,
        }


@dataclass(frozen=True)
class Discovery:
    source: str
    prefixes: tuple[Prefix, ...]

    def as_dict(self) -> dict[str, object]:
        return {"source": self.source, "prefixes": [item.as_dict() for item in self.prefixes]}


@dataclass(frozen=True)
class MainRoute:
    interface: str
    network: ipaddress.IPv4Network | ipaddress.IPv6Network
    is_default: bool
    on_link: bool = True
    flags: int = 0
    # macOS answers `route -n get <own address>` with a LOCAL host route on
    # lo0. That route says "this is me", not "another interface owns this".
    local: bool = False


def _network(addr: str, prefixlen: int) -> ipaddress.IPv4Network | ipaddress.IPv6Network:
    parsed = ipaddress.ip_address(addr.split("%", 1)[0])
    return ipaddress.ip_network(f"{parsed}/{prefixlen}", strict=False)


def _prefix(interface: str, addr: str, prefixlen: int) -> Prefix | None:
    try:
        interface_name(interface)
    except ValidationError:
        return None
    body = addr.split("%", 1)[0]
    try:
        parsed = ipaddress.ip_address(body)
    except ValueError:
        return None
    if parsed.is_multicast or parsed.is_unspecified:
        return None
    net = _network(body, prefixlen)
    link_local = bool(parsed.is_link_local)
    shown = (
        normalize_ip(addr)
        if link_local and isinstance(parsed, ipaddress.IPv6Address)
        else (parsed.compressed if isinstance(parsed, ipaddress.IPv6Address) else str(parsed))
    )
    if link_local and isinstance(parsed, ipaddress.IPv6Address) and "%" not in shown:
        shown = f"{parsed.compressed}%{interface}"
    return Prefix(interface=interface, cidr=str(net), link_local=link_local, address=shown)


def parse_ifconfig(text: str) -> Discovery:
    current = ""
    found: list[Prefix] = []
    for raw in text.splitlines():
        header = _IFACE_HEADER.match(raw)
        if header and not raw.startswith(" ") and not raw.startswith("\t"):
            current = header.group(1)
            continue
        if not current:
            continue
        inet = _IFCONFIG_INET.search(raw)
        if inet:
            addr, mask = inet.group(1), inet.group(2)
            if mask.startswith("0x"):
                mask_int = int(mask, 16)
                prefixlen = bin(mask_int).count("1")
            else:
                prefixlen = ipaddress.IPv4Network(f"0.0.0.0/{mask}").prefixlen
            item = _prefix(current, addr, prefixlen)
            if item:
                found.append(item)
            continue
        inet6 = _IFCONFIG_INET6.search(raw)
        if inet6:
            addr, plen = inet6.group(1), int(inet6.group(2))
            if "%" not in addr and ipaddress.ip_address(addr.split("%", 1)[0]).is_link_local:
                addr = f"{addr}%{current}"
            item = _prefix(current, addr, plen)
            if item:
                found.append(item)
    return Discovery(source="ifconfig", prefixes=tuple(_dedupe(found)))


def _dedupe(items: list[Prefix]) -> list[Prefix]:
    seen: set[tuple[str, str]] = set()
    out: list[Prefix] = []
    for item in items:
        key = (item.interface, item.cidr)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _ioctl_ipv4() -> list[Prefix]:
    import fcntl

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    found: list[Prefix] = []
    try:
        for _idx, name in socket.if_nameindex():
            try:
                interface_name(name)
            except ValidationError:
                continue
            ifr = struct.pack("16sH14s", name.encode()[:15], socket.AF_INET, b"\0" * 14)
            try:
                addr_res = fcntl.ioctl(sock.fileno(), 0x8915, ifr)  # SIOCGIFADDR
                mask_res = fcntl.ioctl(sock.fileno(), 0x891B, ifr)  # SIOCGIFNETMASK
            except OSError:
                continue
            addr = socket.inet_ntoa(addr_res[20:24])
            mask = socket.inet_ntoa(mask_res[20:24])
            prefixlen = ipaddress.IPv4Network(f"0.0.0.0/{mask}").prefixlen
            item = _prefix(name, addr, prefixlen)
            if item:
                found.append(item)
    finally:
        sock.close()
    return found


def _proc_ipv6(text: str) -> list[Prefix]:
    found: list[Prefix] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 6:
            continue
        addr_hex, _index, prefix_hex, scope_hex, _flags, name = parts[:6]
        try:
            raw = bytes.fromhex(addr_hex)
            addr = socket.inet_ntop(socket.AF_INET6, raw)
            prefixlen = int(prefix_hex, 16)
            scope = int(scope_hex, 16)
        except (ValueError, OSError):
            continue
        # 0x0020 link, 0x0010 host (loopback). Skip broader multicast scopes.
        if scope not in {0x0000, 0x0010, 0x0020}:
            continue
        if scope == 0x0020 or ipaddress.ip_address(addr).is_link_local:
            addr = f"{addr}%{name}"
        item = _prefix(name, addr, prefixlen)
        if item:
            found.append(item)
    return found


def discover_linux(
    *,
    route_text: str | None = None,
    ipv6_text: str | None = None,
    ifconfig_text: str | None = None,
) -> Discovery:
    del route_text  # routes are read separately
    prefixes: list[Prefix] = []
    source = "linux-proc"
    if ifconfig_text is not None:
        return parse_ifconfig(ifconfig_text)
    try:
        prefixes.extend(_ioctl_ipv4())
    except OSError as exc:
        raise CapabilityError("discovery_unsupported", f"ipv4 interface ioctl failed: {exc}") from exc
    v6_path = Path("/proc/net/if_inet6")
    if ipv6_text is None:
        if v6_path.exists():
            ipv6_text = v6_path.read_text(encoding="utf-8", errors="replace")
        else:
            ipv6_text = ""
    prefixes.extend(_proc_ipv6(ipv6_text))
    if not prefixes:
        raise CapabilityError("discovery_empty", "no interface addresses were readable; refusing to guess")
    return Discovery(source=source, prefixes=tuple(_dedupe(prefixes)))


def discover_darwin_from_text(ifconfig_text: str) -> Discovery:
    parsed = parse_ifconfig(ifconfig_text)
    if not parsed.prefixes:
        raise CapabilityError("discovery_empty", "ifconfig produced no usable addresses")
    return Discovery(source="darwin-ifconfig", prefixes=parsed.prefixes)


def discover_host() -> Discovery:
    if sys.platform.startswith("linux"):
        return discover_linux()
    if sys.platform == "darwin":
        try:
            proc = subprocess.run(
                ["ifconfig", "-a"],
                check=False,
                capture_output=True,
                text=True,
                timeout=3,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CapabilityError("discovery_unsupported", "ifconfig failed on macOS") from exc
        if proc.returncode != 0:
            raise CapabilityError("discovery_unsupported", "ifconfig returned non-zero")
        return discover_darwin_from_text(proc.stdout)
    raise CapabilityError(
        "discovery_unsupported",
        f"interface discovery is not implemented for {sys.platform}; connections are denied",
    )


def parse_proc_net_route(text: str) -> list[MainRoute]:
    routes: list[MainRoute] = []
    lines = text.splitlines()
    for line in lines[1:]:
        parts = line.split()
        if len(parts) < 8:
            continue
        iface, dest, gateway, flags_text, _ref, _use, _metric, mask = parts[:8]
        try:
            interface_name(iface)
            dest_int = int(dest, 16)
            gateway_int = int(gateway, 16)
            flags = int(flags_text, 16)
            mask_int = int(mask, 16)
        except (ValidationError, ValueError):
            continue
        prefixlen = bin(mask_int).count("1")
        dest_ip = socket.inet_ntoa(struct.pack("<I", dest_int))
        network = ipaddress.IPv4Network(f"{dest_ip}/{prefixlen}", strict=False)
        # RTF_GATEWAY is 0x0002. A zero gateway with that flag still counts as off-link.
        on_link = gateway_int == 0 and not (flags & 0x0002)
        routes.append(
            MainRoute(
                interface=iface,
                network=network,
                is_default=prefixlen == 0,
                on_link=on_link,
                flags=flags,
            )
        )
    return routes


def parse_proc_ipv6_route(text: str) -> list[MainRoute]:
    """Parse ``/proc/net/ipv6_route``. Reject routes are skipped. This is a Linux fixture path."""
    routes: list[MainRoute] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 10:
            continue
        dest, plen, _src, _src_plen, gateway, _metric, _ref, _use, flags_text, iface = parts[:10]
        try:
            interface_name(iface)
            prefixlen = int(plen, 16)
            flags = int(flags_text, 16)
            raw = bytes.fromhex(dest)
            address = socket.inet_ntop(socket.AF_INET6, raw)
        except (ValidationError, ValueError, OSError):
            continue
        if flags & 0x0200:  # RTF_REJECT
            continue
        network = ipaddress.IPv6Network(f"{address}/{prefixlen}", strict=False)
        gateway_zero = set(gateway) <= {"0"}
        on_link = gateway_zero and not (flags & 0x0002)
        routes.append(
            MainRoute(
                interface=iface,
                network=network,
                is_default=prefixlen == 0,
                on_link=on_link,
                flags=flags,
            )
        )
    return routes


def parse_route_get(text: str, address: str) -> MainRoute:
    """Parse macOS/BSD `route -n get` output for one already-validated address."""
    destination = ""
    interface = ""
    flags = ""
    for raw in text.splitlines():
        if ":" not in raw:
            continue
        key, value = raw.split(":", 1)
        key = key.strip().lower()
        value = value.strip()
        if key == "destination":
            destination = value
        elif key == "interface":
            interface = value
        elif key == "flags":
            flags = value.upper()
    if not interface:
        raise CapabilityError("route_unsupported", "route output had no interface")
    interface_name(interface)
    is_default = destination.lower() == "default"
    parsed = ipaddress.ip_address(normalize_ip(address).split("%", 1)[0])
    if is_default:
        network: ipaddress.IPv4Network | ipaddress.IPv6Network
        if parsed.version == 4:
            network = ipaddress.IPv4Network("0.0.0.0/0")
        else:
            network = ipaddress.IPv6Network("::/0")
    else:
        network = ipaddress.ip_network(f"{parsed}/{parsed.max_prefixlen}", strict=False)
    flag_set = {item.strip() for item in flags.strip("<>").split(",") if item.strip()}
    on_link = (not is_default) and ("GATEWAY" not in flag_set)
    local = (
        not is_default
        and "LOCAL" in flag_set
        and "HOST" in flag_set
        and network.prefixlen == network.max_prefixlen
        and destination == str(parsed)
    )
    return MainRoute(interface=interface, network=network, is_default=is_default, on_link=on_link, local=local)


def linux_route_text() -> str:
    path = Path("/proc/net/route")
    if not path.exists():
        raise CapabilityError("route_unsupported", "/proc/net/route is not available")
    return path.read_text(encoding="utf-8", errors="replace")


def connected_egress(addr: str, discovery: Discovery, main_routes: list[MainRoute]) -> tuple[str, str]:
    """Return (interface, cidr) only for a directly attached on-link prefix.

    Gateway, VPN, default, and equal-prefix routes via another interface fail closed.
    Missing route evidence also fails closed. Loopback is not a special case.
    """
    normalized = normalize_ip(addr)
    parsed = ipaddress.ip_address(normalized.split("%", 1)[0])
    zone = normalized.split("%", 1)[1] if "%" in normalized else ""
    best: Prefix | None = None
    best_len = -1
    for prefix in discovery.prefixes:
        net = ipaddress.ip_network(prefix.cidr, strict=True)
        if parsed.version != net.version or parsed not in net:
            continue
        if isinstance(parsed, ipaddress.IPv6Address) and parsed.is_link_local:
            if zone != prefix.interface:
                continue
        if net.prefixlen > best_len:
            best = prefix
            best_len = net.prefixlen
    if best is None:
        raise CapabilityError("not_on_link", "address is not inside a discovered interface prefix")
    covering = [
        route for route in main_routes if parsed.version == route.network.version and parsed in route.network
    ]
    specific = [route for route in covering if not route.is_default and route.network.prefixlen >= best_len]
    if not specific:
        raise CapabilityError("not_on_link", "no directly attached route covers this address; failing closed")
    if any(not route.on_link for route in specific):
        raise CapabilityError("gateway_route", "a gateway or VPN route covers this address")
    longest_len = max(route.network.prefixlen for route in specific)
    longest = [route for route in specific if route.network.prefixlen == longest_len]
    own = best.address and ipaddress.ip_address(best.address.split("%", 1)[0]) == parsed
    # A LOCAL host route for this machine's own address (macOS: via lo0) is
    # attributed to the interface that owns the address. Any other route via a
    # different interface still conflicts.
    interfaces = {best.interface if (route.local and own) else route.interface for route in longest}
    if interfaces != {best.interface}:
        raise CapabilityError("route_conflict", "an equal or longer prefix uses another interface")
    return best.interface, best.cidr
