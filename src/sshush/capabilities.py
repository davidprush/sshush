"""Capability report. Detection only; Keychain, launchd, and Homebrew are not invoked."""

from __future__ import annotations

import os
import shutil
import sys
from typing import Any


def _version(binary: str) -> str:
    import subprocess

    try:
        proc = subprocess.run([binary, "-V"], check=False, capture_output=True, text=True, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    text = (proc.stdout or "") + (proc.stderr or "")
    return text.strip().splitlines()[0] if text.strip() else ""


def probe() -> dict[str, Any]:
    ssh = shutil.which("ssh")
    keygen = os.environ.get("SSHUSH_SSH_KEYGEN") or shutil.which("ssh-keygen")
    keyscan = shutil.which("ssh-keyscan")
    security = shutil.which("security")
    ssh_add = shutil.which("ssh-add")
    version = _version(ssh) if ssh else ""
    openssh_84 = False
    if "OpenSSH_" in version:
        try:
            number = version.split("OpenSSH_", 1)[1].split("p", 1)[0]
            major_s, minor_s = number.split(".", 1)
            openssh_84 = (int(major_s), int(minor_s)) >= (8, 4)
        except ValueError:
            openssh_84 = False
    if sys.platform.startswith("linux"):
        discovery = "linux-ioctl-proc"
        route = "proc-net-route"
        peer = "SO_PEERCRED"
    elif sys.platform == "darwin":
        discovery = "darwin-ifconfig"
        route = "route-n-get"
        peer = "LOCAL_PEERCRED-untested-here"
    else:
        discovery = "unsupported"
        route = "unsupported"
        peer = "unsupported"
    return {
        "os": sys.platform,
        "stage": __import__("sshush").__version__,
        "ssh": ssh,
        "ssh_version": version,
        "ssh_keygen": keygen,
        "ssh_keyscan": keyscan,
        "ssh_askpass_require_documented": openssh_84,
        "passphrase_mechanism": "pty-controlling-terminal",
        "encrypted_key_ssh": "foreground-unix-socket-askpass",
        "keychain_security_bin": security,
        "ssh_add": ssh_add,
        "keychain_invoked": False,
        "agent_forwarding": False,
        "launchd_available": sys.platform == "darwin",
        "launchd_loaded_by_sshush": False,
        "homebrew_invoked": False,
        "interface_discovery": discovery,
        "route_lookup": route,
        "peercred": peer,
        "references": [
            "ssh-keygen(1) passphrase prompts",
            "ssh_config(5) IdentityAgent, ProxyJump, StrictHostKeyChecking",
        ],
        "keychain": "not in this release",
        "launchd": "not in this release",
        "automation": "not in this release",
    }
