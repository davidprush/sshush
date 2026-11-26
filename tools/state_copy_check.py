"""Startup, preference, and inventory-preservation checks on a COPY of live state.

Usage: python tools/state_copy_check.py ORIGINAL COPY

ORIGINAL is only hashed, before and after; it is never opened by SSHush.
COPY is opened headlessly with network sockets and subprocesses refused.
Output is counts, file hashes, and PASS/FAIL lines. No key material,
passphrases, or settings values other than theme/tab/mode are printed.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import socket
import subprocess
import sys
from pathlib import Path


def tree_hashes(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file() and not path.is_symlink():
            out[str(path.relative_to(root))] = hashlib.sha256(path.read_bytes()).hexdigest()
    return out


def main() -> int:
    original, copy = Path(sys.argv[1]), Path(sys.argv[2])
    results: list[tuple[str, bool, str]] = []
    before = tree_hashes(original) if original.exists() else {}
    copy_before = tree_hashes(copy) if copy.exists() else {}
    results.append(("copy matches original before start", before == copy_before, f"{len(before)} files"))

    blocked: list[str] = []
    real_connect = socket.socket.connect

    def guarded_connect(sock, address):
        if sock.family == socket.AF_UNIX:
            return real_connect(sock, address)
        blocked.append(f"connect {sock.family}")
        raise OSError("network blocked by state_copy_check")

    def guarded_popen(*args, **kwargs):
        blocked.append("subprocess")
        raise OSError("subprocess blocked by state_copy_check")

    socket.socket.connect = guarded_connect  # type: ignore[method-assign]
    subprocess.Popen = guarded_popen  # type: ignore[misc,assignment]

    from sshush.backend import Backend
    from sshush.settings import Settings
    from sshush.ui.app import SSHushApp

    settings_path = copy / "settings.json"
    saved_raw = json.loads(settings_path.read_text()) if settings_path.exists() else {}
    if not isinstance(saved_raw, dict):
        saved_raw = {}
    pre = Backend(copy, demo=False) if copy.exists() else None
    devices = len(pre.inventory.list_devices()) if pre else 0
    keys = len(pre.inventory.list_user_keys()) if pre else 0
    jobs_before = {j["id"]: j["status"] for j in pre.jobs.list_jobs()} if pre else {}
    pins = sum(1 for d in pre.inventory.list_devices() if d.get("identity")) if pre else 0

    async def run_app(size):
        app = SSHushApp(copy, demo=False)
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            await pilot.pause(2.5)
            return app.theme, app.query_one("#main-tabs").active

    for size in ((120, 40), (100, 30), (80, 24), (70, 24)):
        theme, tab = asyncio.run(run_app(size))
        from sshush.themes import DEFAULT, resolve

        # 1.0.1: a pre-1.0.1 settings file is switched to HUDdy once; a flagged one keeps its saved theme.
        migrated = saved_raw.get("theme_migrated_101") is True
        expect_theme = (resolve(saved_raw.get("theme")) or DEFAULT) if migrated else DEFAULT
        results.append((f"startup {size[0]}x{size[1]} keeps saved theme", theme == expect_theme, f"theme={theme} tab={tab}"))

    post = Backend(copy, demo=False)
    results.append(("inventory devices preserved", len(post.inventory.list_devices()) == devices, f"{devices} devices"))
    results.append(("keys preserved", len(post.inventory.list_user_keys()) == keys, f"{keys} keys"))
    results.append(("pins preserved", sum(1 for d in post.inventory.list_devices() if d.get("identity")) == pins, f"{pins} pins"))
    after_jobs = {j["id"]: j["status"] for j in post.jobs.list_jobs()}
    changed = [k for k, v in jobs_before.items() if after_jobs.get(k) != v]
    results.append(("no stored job or automation ran", not changed and set(after_jobs) == set(jobs_before), f"{len(jobs_before)} jobs, {len(changed)} changed"))
    results.append(("no network or subprocess at startup", not blocked, ", ".join(sorted(set(blocked))) or "none"))
    loaded = Settings(settings_path).load()
    text = settings_path.read_text() if settings_path.exists() else ""
    allowed = {"theme", "ascii", "color_mode", "topology_mode", "sidebar_hidden", "active_tab"}
    stored_keys = set(json.loads(text)) if text else set()
    results.append(("settings keys are allowlisted", stored_keys <= allowed, ",".join(sorted(stored_keys))))
    if text:
        mode = oct(os.stat(settings_path).st_mode & 0o777)
        results.append(("settings mode 0600", mode == "0o600", mode))
    results.append(("settings load", True, f"theme={loaded['theme']} topology={loaded['topology_mode']} tab={loaded['active_tab']}"))
    ssh_home = Path.home() / ".ssh"
    ssh_before = tree_hashes(ssh_home) if os.environ.get("SSHUSH_HASH_HOME_SSH") == "1" and ssh_home.exists() else None
    del ssh_before
    after = tree_hashes(original) if original.exists() else {}
    results.append(("ORIGINAL live state unchanged", before == after, f"{len(after)} files"))
    ok = True
    for name, passed, detail in results:
        ok = ok and passed
        print(f"{'PASS' if passed else 'FAIL'}  {name}  ({detail})")
    print("RESULT state-copy:", "pass" if ok else "fail")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
