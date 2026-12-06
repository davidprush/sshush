"""The packaged Ops Centre manifest and role, validated with ``ops-core`` 0.1.1."""

from __future__ import annotations

from importlib.resources import files
from typing import Any

from sshush import __version__

MANIFEST_NAME = "ops-app.toml"
ROLE_NAME = "ops-role.toml"


def manifest_text() -> str:
    return (files("sshush") / "data" / MANIFEST_NAME).read_text(encoding="utf-8")


def role_text() -> str:
    return (files("sshush") / "data" / ROLE_NAME).read_text(encoding="utf-8")


def load_manifest() -> Any:
    """The manifest as an ``ops_core.AppManifest``; raises ``ops_core.ValidationFailed`` if it is not valid or its
    ``version`` is not ``sshush --version``."""
    from ops_core import loads_manifest

    return loads_manifest(manifest_text(), app_version=__version__)


def load_role() -> dict[str, Any]:
    from ops_core import loads_role

    return loads_role(role_text())
