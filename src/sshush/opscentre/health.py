"""``sshush health --json``: one ``ops-health/1`` object on stdout (Spec 2.1 §5.6, §8, §12).

Local state only: no network, no ssh, no listening socket, and nothing is written (a missing state directory is not
created). Counters are integers or booleans; nothing names a host, a path, a title, a fingerprint or a secret. The
payload is checked with ``ops_core.health_errors`` / ``ensure_health`` before it is printed, so anything secret-like
turns it into a small ``invalid-health`` stand-in and the raw text is dropped.

``host`` is resolved, in order, from the fleet's ``this`` (when it is an Ops host id), the settings key ``ops_host``,
then ``SSHUSH_OPS_HOST``. If none gives an Ops host id, no JSON is printed: a machine identity is never invented.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sshush import __version__

APP = "sshush"
HOST_ENV = "SSHUSH_OPS_HOST"
EXIT_NO_HOST = 2
EXIT_INVALID = 1
_SWAP = re.compile(r"used\s*=\s*([0-9.]+)([KMGT])")
_UNIT_MB = {"K": 1 / 1024, "M": 1.0, "G": 1024.0, "T": 1024.0 * 1024.0}


class HostUnresolved(Exception):
    """No Ops host id for this Mac. The message never contains a hostname, path or secret."""


def _read_json(path: Path) -> Any:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None


def resolve_host(root: Path, env: Mapping[str, str] | None = None) -> str:
    """The Ops host id for this Mac, or ``HostUnresolved``."""
    from ops_core import HOSTS

    e = os.environ if env is None else env
    mesh = _read_json(root / "mesh.json")
    this = str(mesh.get("this", "")).strip().lower() if isinstance(mesh, dict) else ""
    if this in HOSTS:
        return this
    settings = _read_json(root / "settings.json")
    saved = str(settings.get("ops_host", "")).strip().lower() if isinstance(settings, dict) else ""
    if saved in HOSTS:
        return saved
    from_env = (e.get(HOST_ENV) or "").strip().lower()
    if from_env in HOSTS:
        return from_env
    raise HostUnresolved("no Ops host id: set the fleet's this, settings ops_host, or " + HOST_ENV)


def swap_used_mb() -> float | None:
    """Swap in use, from ``sysctl vm.swapusage`` (macOS) or ``/proc/meminfo`` (Linux); None when unknown."""
    if sys.platform == "darwin":
        try:
            out = subprocess.run(["/usr/sbin/sysctl", "-n", "vm.swapusage"], capture_output=True, text=True,
                                 timeout=1.0, check=False).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        m = _SWAP.search(out or "")
        return float(m.group(1)) * _UNIT_MB[m.group(2)] if m else None
    try:
        info = dict(line.split(":", 1) for line in Path("/proc/meminfo").read_text().splitlines() if ":" in line)
        total = int(info["SwapTotal"].split()[0])
        free = int(info["SwapFree"].split()[0])
        return max(0, total - free) / 1024
    except (OSError, KeyError, ValueError, IndexError):
        return None


def rss_mb() -> float | None:
    try:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    except (ImportError, OSError):
        return None
    return peak / (1024 * 1024) if sys.platform == "darwin" else peak / 1024


def _parse_time(text: Any) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _private(path: Path) -> bool:
    try:
        return path.is_file() and not path.is_symlink() and (path.stat().st_mode & 0o077) == 0
    except OSError:
        return False


def counters(root: Path, now: datetime | None = None) -> dict[str, int | bool]:
    """``hosts_total``, ``hosts_reachable``, ``keys_ok``, ``ops_keys_ok`` and (when a sync ever ran)
    ``last_sync_age_s``, from SSHush's own local state. Counts and booleans only."""
    out: dict[str, int | bool] = {"hosts_total": 0, "hosts_reachable": 0, "keys_ok": False, "ops_keys_ok": False}
    if not (root.is_dir() and (root / "inventory.sqlite").is_file()):
        return out  # never set up here: nothing is created
    from sshush.backend import Backend
    from sshush.mesh import meshplan

    backend = Backend(root, demo=False)
    devices = {str(d["id"]) for d in backend.inventory.list_devices()}
    out["hosts_total"] = len(devices)
    reachable: dict[str, bool] = {}
    for job in backend.jobs.list_jobs():
        if job.get("action") != "ssh.connect_check" or job.get("status") not in {"succeeded", "failed"}:
            continue
        for check in (job.get("payload") or {}).get("checks") or []:
            dst = str((check or {}).get("dst_device_id", ""))
            if dst:
                reachable[dst] = job["status"] == "succeeded"
    out["hosts_reachable"] = sum(1 for d, ok in reachable.items() if ok and d in devices)

    def ok(purposes: tuple[str, ...]) -> bool:
        keys = [meshplan.active_key(backend, p) for p in purposes]
        return all(k is not None and _private(Path(str(k["private_path"]))) for k in keys)

    out["keys_ok"] = ok(meshplan.PURPOSES)
    out["ops_keys_ok"] = ok(meshplan.OPS_PURPOSES)
    runs = [_parse_time((_read_json(p) or {}).get("at")) for p in sorted((root / "sync-runs").glob("*.json"))]
    times = [t for t in runs if t is not None]
    if times:
        out["last_sync_age_s"] = max(0, int(((now or datetime.now(UTC)) - max(times)).total_seconds()))
    return out


def theme(root: Path) -> tuple[str, str]:
    """(theme id, source). HUDdy and GitHub Dark come from ``huddy-theme``; other palettes are SSHush's own."""
    import huddy_theme

    from sshush.themes import DEFAULT, resolve

    settings = _read_json(root / "settings.json")
    tid = (resolve(settings.get("theme", DEFAULT)) if isinstance(settings, dict) else None) or DEFAULT
    source = huddy_theme.SOURCE if tid in huddy_theme.ALL_BY_ID else f"{APP} {__version__}"
    return tid, source


def build(root: Path, host: str, now: datetime | None = None) -> dict[str, Any]:
    """The ``ops-health/1`` payload (not yet checked)."""
    from ops_core import build_health

    c = counters(root, now)
    swap = swap_used_mb()
    total, up = int(c["hosts_total"]), int(c["hosts_reachable"])
    checks = [
        {"id": "inventory", "status": "ok" if total else "warn",
         "detail": f"{total} host{'s' if total != 1 else ''} in inventory"},
        {"id": "mesh-keys", "status": "ok" if c["keys_ok"] else "warn",
         "detail": "mesh keys present and private" if c["keys_ok"] else "mesh keys missing or not private"},
    ]
    summary = f"{up} of {total} hosts reachable, mesh keys {'ok' if c['keys_ok'] else 'missing'}"
    tid, source = theme(root)
    return build_health(
        app=APP, version=__version__, host=host, summary=summary, theme_id=tid, theme_source=source,
        swap_used_mb=swap, rss_mb=rss_mb(), checks=checks, counters=c, checked_at=now,
    )


def checked(payload: Mapping[str, Any], host: str) -> tuple[dict[str, Any], bool]:
    """(payload to print, valid). An invalid payload becomes ``ops_core``'s ``invalid-health`` stand-in."""
    from ops_core import ensure_health, health_errors

    if not health_errors(dict(payload)):
        return dict(payload), True
    return ensure_health(dict(payload), app=APP, version=__version__, host=host), False


def main(root: Path, *, as_json: bool, env: Mapping[str, str] | None = None) -> int:
    try:
        host = resolve_host(root, env)
    except HostUnresolved as exc:
        print(f"sshush health: {exc}", file=sys.stderr)
        return EXIT_NO_HOST
    payload, valid = checked(build(root, host), host)
    if as_json:
        sys.stdout.write(json.dumps(payload, separators=(",", ":"), sort_keys=True) + "\n")
    else:
        sys.stdout.write(f"{payload['status']}: {payload['summary']}\n")
    return 0 if valid else EXIT_INVALID
