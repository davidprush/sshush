"""Disposable sshd fixture bound to one local non-loopback address. Test-only."""

from __future__ import annotations

import getpass
import os
import shutil
import socket
import subprocess
import textwrap
import time
from pathlib import Path

CANDIDATES = (os.environ.get("SSHUSH_TEST_SSHD", ""), "/usr/sbin/sshd", "/tmp/sshd-extract/usr/sbin/sshd")


def sshd_binary() -> str:
    for item in CANDIDATES:
        if item and os.access(item, os.X_OK):
            return item
    return shutil.which("sshd") or ""


def local_address(backend) -> tuple[int, str, str, str] | None:
    """Return (index, interface, cidr, address) for a non-loopback IPv4 prefix on this machine."""
    from sshush.discover import discover_host

    found = discover_host()
    for index, prefix in enumerate(found.prefixes):
        cidr = str(prefix.cidr)
        if ":" in cidr or cidr.startswith("127.") or prefix.link_local:
            continue
        address = str(getattr(prefix, "address", "") or "")
        if not address:
            continue
        try:
            with socket.socket() as probe:
                probe.bind((address, 0))
        except OSError:
            continue
        return index, str(prefix.interface), cidr, address
    return None


class Sshd:
    def __init__(
        self, root: Path, address: str, authorized: list[str], host_key: Path | None = None, extra: str = ""
    ) -> None:
        self.extra = extra
        self.root = root
        self.address = address
        self.ak = root / "authorized_keys"
        self.ak.write_text("".join(line + "\n" for line in authorized), encoding="utf-8")
        self.ak.chmod(0o600)
        self.host_key = host_key or root / "hostkey"
        if not self.host_key.exists():
            subprocess.check_call(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(self.host_key)])
        self.host_key.chmod(0o600)
        self.public = " ".join(Path(str(self.host_key) + ".pub").read_text().split()[:2])
        with socket.socket() as probe:
            probe.bind((address, 0))
            self.port = probe.getsockname()[1]
        self.proc: subprocess.Popen | None = None

    def start(self) -> Sshd:
        cfg = self.root / "sshd_config"
        cfg.write_text(
            textwrap.dedent(
                f"""
                Port {self.port}
                ListenAddress {self.address}
                HostKey {self.host_key}
                PidFile {self.root / "sshd.pid"}
                AuthorizedKeysFile {self.ak}
                PasswordAuthentication no
                KbdInteractiveAuthentication no
                UsePAM no
                StrictModes no
                AllowUsers {getpass.getuser()}
                """
            )
            + self.extra,
            encoding="utf-8",
        )
        log = (self.root / "sshd.log").open("w", encoding="utf-8")
        self.proc = subprocess.Popen([sshd_binary(), "-f", str(cfg), "-D", "-e"], stdout=log, stderr=subprocess.STDOUT)
        for _ in range(50):
            try:
                with socket.socket() as conn:
                    conn.settimeout(0.2)
                    conn.connect((self.address, self.port))
                    return self
            except OSError:
                time.sleep(0.1)
        raise RuntimeError((self.root / "sshd.log").read_text(encoding="utf-8"))

    def stop(self) -> None:
        if self.proc is not None:
            self.proc.terminate()
            self.proc.wait(timeout=5)
            self.proc = None
