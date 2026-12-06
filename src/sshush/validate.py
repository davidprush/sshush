"""Strict token validation. Rejects injection, control characters, and wildcards."""

from __future__ import annotations

import ipaddress
import re

from sshush.errors import ValidationError

_USERNAME = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
_DISPLAY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._-]{0,62}[A-Za-z0-9]$|^[A-Za-z0-9]$")
_IFACE = re.compile(r"^[A-Za-z][A-Za-z0-9._:-]{0,31}$")
_PURPOSE = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
_COMMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@+:-]{0,127}$")
_FINGERPRINT = re.compile(r"^SHA256:[A-Za-z0-9+/]{20,100}$")
_LABEL = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")


def _controls(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def reject_controls(value: str, what: str) -> str:
    if not isinstance(value, str) or _controls(value) or "\x00" in value:
        raise ValidationError(f"{what} contains control characters")
    return value


def username(value: str) -> str:
    reject_controls(value, "username")
    if not _USERNAME.fullmatch(value):
        raise ValidationError("username must be a short posix account name")
    return value


def display_name(value: str) -> str:
    reject_controls(value, "display name")
    cleaned = value.strip()
    if cleaned != value or not _DISPLAY.fullmatch(cleaned):
        raise ValidationError("display name must be 1-64 letters, digits, space, dot, underscore, or hyphen")
    return cleaned


def interface_name(value: str) -> str:
    reject_controls(value, "interface")
    if not _IFACE.fullmatch(value):
        raise ValidationError("invalid interface name")
    return value


def purpose(value: str) -> str:
    reject_controls(value, "purpose")
    if not _PURPOSE.fullmatch(value):
        raise ValidationError("purpose must be a short lowercase token")
    return value


def key_comment(value: str) -> str:
    reject_controls(value, "comment")
    if not value:
        raise ValidationError("enter a key comment, for example alice@lab")
    if not _COMMENT.fullmatch(value):
        raise ValidationError("key comment has unsupported characters")
    return value


def port(value: int | str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError("port must be an integer") from exc
    if number < 1 or number > 65535:
        raise ValidationError("port out of range")
    return number


def fingerprint(value: str) -> str:
    reject_controls(value, "fingerprint")
    if not _FINGERPRINT.fullmatch(value):
        raise ValidationError("fingerprint must be SHA256:<unpadded base64>")
    return value


def origin(value: str) -> str:
    if value not in {"local", "remote"}:
        raise ValidationError("origin must be local or remote")
    return value


def family_preference(value: str) -> str:
    if value not in {"any", "ipv4", "ipv6"}:
        raise ValidationError("family preference must be any, ipv4, or ipv6")
    return value


def optional_interface(value: str) -> str:
    if value in {"", "-"}:
        return ""
    return interface_name(value)


def dns_name(value: str) -> str:
    """Return canonical ASCII hostname. Does not treat .local as trusted."""
    reject_controls(value, "hostname")
    if any(ch in value for ch in " *@!|;`$\\'\"<>()[]{}#,?~"):
        raise ValidationError("hostname contains forbidden characters")
    name = value
    if name.endswith("."):
        if name.endswith(".."):
            raise ValidationError("invalid hostname")
        name = name[:-1]
    if not name or len(name) > 253 or ".." in name:
        raise ValidationError("invalid hostname")
    try:
        ascii_name = name.encode("idna").decode("ascii").lower()
    except Exception as exc:
        raise ValidationError("hostname is not valid IDNA") from exc
    if len(ascii_name) > 253:
        raise ValidationError("hostname is too long")
    labels = ascii_name.split(".")
    for label in labels:
        if not label or len(label) > 63 or label.startswith("-") or label.endswith("-"):
            raise ValidationError("invalid hostname label")
        if not re.fullmatch(r"[a-z0-9-]+", label):
            raise ValidationError("invalid hostname label")
    return ascii_name


def host_token(value: str) -> str:
    """IP literal or DNS name. Never an SSH option."""
    reject_controls(value, "host")
    if value.startswith("-") or "/" in value or "\\" in value or " " in value:
        raise ValidationError("host looks like an option or path")
    if "%" in value or ":" in value or _looks_like_ip(value):
        return normalize_ip(value)
    return dns_name(value)


def _looks_like_ip(value: str) -> bool:
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def normalize_ip(value: str) -> str:
    reject_controls(value, "address")
    zone = ""
    body = value
    if "%" in value:
        body, zone = value.split("%", 1)
        if not zone or "%" in zone:
            raise ValidationError("invalid zone id")
        zone = interface_name(zone)
    try:
        parsed = ipaddress.ip_address(body)
    except ValueError as exc:
        raise ValidationError("invalid IP address") from exc
    if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped is not None:
        raise ValidationError("ipv4-mapped ipv6 addresses are not accepted")
    if parsed.is_multicast or parsed.is_unspecified:
        raise ValidationError("multicast or unspecified addresses are not accepted")
    if isinstance(parsed, ipaddress.IPv4Address) and parsed.is_reserved:
        raise ValidationError("reserved ipv4 address")
    if parsed.is_link_local and isinstance(parsed, ipaddress.IPv6Address):
        if not zone:
            raise ValidationError("ipv6 link-local addresses require a zone id")
        return f"{parsed.compressed}%{zone}"
    if zone:
        raise ValidationError("zone id is only valid on ipv6 link-local addresses")
    if isinstance(parsed, ipaddress.IPv6Address):
        return parsed.compressed
    return str(parsed)


def is_ip_literal(value: str) -> bool:
    body = value.split("%", 1)[0]
    try:
        ipaddress.ip_address(body)
        return True
    except ValueError:
        return False


def safe_label(value: str) -> str:
    reject_controls(value, "label")
    if not _LABEL.fullmatch(value):
        raise ValidationError("unsafe label")
    return value


def color_mode(value: str) -> str:
    if value not in {"auto", "truecolor", "standard", "none"}:
        raise ValidationError("color mode must be auto, truecolor, standard, or none")
    return value
