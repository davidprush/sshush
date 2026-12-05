"""Homebrew inventory and a gated install plan.

`brew` can fetch a formula from more than one upstream host. This build does
not pretend to pin those hosts, so networked install and upgrade stay disabled.
Inventory and the diff are read-only.
"""

from __future__ import annotations

import re

from sshush.errors import ValidationError

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9@+_.-]{0,80}$")
FORMULA_ARGV = ("brew", "list", "--formula", "--versions")
CASK_ARGV = ("brew", "list", "--cask", "--versions")
PREFIX_ARGV = ("brew", "--prefix")


def parse_list(text: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("Error") or line.startswith("Warning"):
            continue
        parts = line.split()
        if not parts or not _NAME.match(parts[0]):
            continue
        version = parts[1] if len(parts) > 1 else "unknown"
        if any(ch.isspace() for ch in version) or len(version) > 80:
            version = "unknown"
        found.append((parts[0], version))
    return found


def validate_name(name: str) -> str:
    if not _NAME.match(name):
        raise ValidationError("package name is not a Homebrew token")
    return name


def diff_inventory(
    reference: list[tuple[str, str]], other: list[tuple[str, str]]
) -> dict[str, list[str]]:
    left = dict(reference)
    right = dict(other)
    return {
        "only_reference": sorted(set(left) - set(right)),
        "only_other": sorted(set(right) - set(left)),
        "version_differs": sorted(name for name in set(left) & set(right) if left[name] != right[name]),
    }


def install_argv(name: str, *, cask: bool = False) -> list[str]:
    token = validate_name(name)
    if cask:
        return ["brew", "install", "--cask", token]
    return ["brew", "install", "--formula", token]


def network_block_reason() -> str:
    return (
        "brew install and upgrade are disabled. A formula may be downloaded from several "
        "upstream hosts, and this build cannot constrain those hosts. Inventory and the diff "
        "are available. Nothing was installed."
    )
