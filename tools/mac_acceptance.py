"""Read-only release checks.

The default run creates a temporary isolated state, prints version and capabilities,
and lists the manual Mac checks as manual-optional. It does not enroll a host, copy a file,
start a service, call launchctl, or call ssh-add.
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

from sshush import __version__
from sshush.backend import Backend
from sshush.themes import PALETTES


def main() -> int:
    print(f"version {__version__}")
    home_ssh = Path.home() / ".ssh"
    with tempfile.TemporaryDirectory(prefix="sshush-accept-") as temporary:
        root = Path(temporary) / "demo"
        if home_ssh in root.parents or root == home_ssh:
            print("RESULT local-readonly: fail")
            print("refusing to use ~/.ssh")
            return 2
        backend = Backend(root, demo=True)
        report = backend.capabilities()
        print(json.dumps({"os": report.get("os"), "keychain_invoked": report.get("keychain_invoked")}, indent=2))
        if report.get("stage") != __version__ or report.get("keychain_invoked") is not False:
            print("RESULT local-readonly: fail")
            print("keychain_invoked must stay false")
            return 2
        if len(PALETTES) != 23:
            print("RESULT local-readonly: fail")
            print(f"expected 23 themes, found {len(PALETTES)}")
            return 2
        blocked = backend.preview_sync(
            src_device_id="dev_" + "00" * 16,
            device_id="dev_" + "11" * 16,
            endpoint_id="ep_" + "22" * 16,
            identity_key_id="key_" + "33" * 16,
            local_path="/tmp",
            remote_path="/tmp",
            direction="push",
        )
        if blocked.executable:
            print("RESULT local-readonly: fail")
            print("sync preview must not be executable (sync is not in this release)")
            return 2
    print("RESULT local-readonly: pass")
    print("This process did not enroll a host, copy a file, start a service, or call ssh-add.")
    print("RESULT keychain: not-in-release")
    print("RESULT launchd: not-in-release")
    print("RESULT automation: not-in-release")
    print("Those are not features of this release. A later Mac run does not add them.")
    for gate in ("mac-hardware", "ghostty", "physical-interfaces"):
        print(f"RESULT {gate}: manual-optional")
    print("manual-optional means a by-eye check you may run; it is not a release gate. See docs/MACOS_CHECKLIST.md.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
