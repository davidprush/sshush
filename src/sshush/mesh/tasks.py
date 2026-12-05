"""Phase 5: per-user LaunchAgents built from a short whitelist of actions.

Kinds: sync (one assignment to one member), matrix (directed checks with the
mesh-tasks key), shellenv-check (restore-path --check on this Mac), brew-diff
(what Homebrew packages appeared or went since the last run; installs nothing).

Install writes one plist to ~/Library/LaunchAgents and loads it with
launchctl, after a preview and a typed approval. The approval binds the task
definition (and for sync, the exact assignment); if either changes later, the
task refuses to run until it is approved again. RunAtLoad is off, so neither
installing nor opening SSHush runs anything. Results land in Jobs.
"""

from __future__ import annotations

import os
import plistlib
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

from sshush.errors import SSHushError, ValidationError
from sshush.mesh.changeset import ChangePlan, FileChange, apply_plan
from sshush.mesh.common import digest, now_iso, read_json, state_dir, write_json

KINDS = ("sync", "matrix", "shellenv-check", "brew-diff")
_ID = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
LABEL_PREFIX = "com.sshush.task."


def agents_dir() -> Path:
    override = os.environ.get("SSHUSH_LAUNCHAGENTS_DIR")
    return Path(override) if override else Path(os.path.expanduser("~/Library/LaunchAgents"))


def launchctl() -> str:
    return os.environ.get("SSHUSH_LAUNCHCTL", "/bin/launchctl")


def table_path(root: Path) -> Path:
    return root / "tasks.json"


def load_tasks(root: Path) -> dict[str, Any]:
    table: dict[str, Any] = read_json(table_path(root), {"version": 1, "tasks": {}})
    return table


def label_for(task_id: str) -> str:
    return LABEL_PREFIX + task_id


def plist_path(task_id: str) -> Path:
    return agents_dir() / f"{label_for(task_id)}.plist"


def define(backend: Any, task_id: str, kind: str, schedule: dict[str, int], args: dict[str, str]) -> dict[str, Any]:
    if not _ID.fullmatch(task_id):
        raise ValidationError("task id: lowercase letters, digits and dashes")
    if kind not in KINDS:
        raise ValidationError("kind must be one of: " + ", ".join(KINDS))
    if set(schedule) == {"every_minutes"}:
        if not 15 <= int(schedule["every_minutes"]) <= 1440:
            raise ValidationError("every_minutes must be 15-1440")
    elif set(schedule) == {"hour", "minute"}:
        if not (0 <= int(schedule["hour"]) < 24 and 0 <= int(schedule["minute"]) < 60):
            raise ValidationError("hour 0-23, minute 0-59")
    else:
        raise ValidationError("schedule: --every MINUTES or --at HH:MM")
    clean_args: dict[str, str] = {}
    if kind == "sync":
        from sshush.mesh.syncjobs import get_assignment

        item = get_assignment(backend, args.get("assignment", ""))
        to = args.get("to", "")
        if to not in item["members"]:
            raise ValidationError(f"{to!r} is not a member of {item['id']}")
        clean_args = {"assignment": item["id"], "to": to, "assignment_sha256": digest(item)}
    task = {"id": task_id, "kind": kind, "schedule": {k: int(v) for k, v in schedule.items()}, "args": clean_args}
    task["task_sha256"] = digest({k: v for k, v in task.items()})
    return task


def program(backend: Any, task_id: str) -> list[str]:
    return [sys.executable, "-m", "sshush", "--state", str(backend.paths.root), "tasks", "run", task_id]


def render_plist(backend: Any, task: dict[str, Any]) -> bytes:
    logs = state_dir(backend.paths.root, "logs")
    body: dict[str, Any] = {
        "Label": label_for(task["id"]),
        "ProgramArguments": program(backend, task["id"]),
        "RunAtLoad": False,
        "ProcessType": "Background",
        "LowPriorityIO": True,
        "Nice": 10,
        "EnvironmentVariables": {"PATH": "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin", "NO_COLOR": "1"},
        "StandardOutPath": str(logs / f"task-{task['id']}.log"),
        "StandardErrorPath": str(logs / f"task-{task['id']}.log"),
    }
    sched = task["schedule"]
    if "every_minutes" in sched:
        body["StartInterval"] = int(sched["every_minutes"]) * 60
    else:
        body["StartCalendarInterval"] = {"Hour": int(sched["hour"]), "Minute": int(sched["minute"])}
    return plistlib.dumps(body, sort_keys=True)


def install_plan(backend: Any, task: dict[str, Any]) -> tuple[dict[str, Any], str, ChangePlan]:
    tasks = load_tasks(backend.paths.root)
    tasks["tasks"][task["id"]] = task
    import json

    plan = ChangePlan(
        kind="task.install", title=f"LaunchAgent task {task['id']} ({task['kind']})",
        changes=[
            FileChange(plist_path(task["id"]), render_plist(backend, task), 0o644, note="LaunchAgent"),
            FileChange(table_path(backend.paths.root), (json.dumps(tasks, indent=2, sort_keys=True) + "\n").encode(), 0o600),
        ],
        allow_state_root=backend.paths.root,
    )
    plan.changes[0].path = plan.changes[0].path  # already absolute
    payload = {"action": "task.install", "task_id": task["id"], "task_sha256": task["task_sha256"],
               "plan_sha256": plan.payload()["plan_sha256"]}
    text = plan.preview_text() + (
        f"Then: launchctl bootstrap gui/{os.getuid()} {plist_path(task['id'])}\n"
        "RunAtLoad is off: nothing runs now. Undo: sshush tasks uninstall " + task["id"] + "\n"
    )
    return payload, text, plan


def install(backend: Any, payload: dict[str, Any], plan: ChangePlan) -> dict[str, Any]:
    if plan.payload()["plan_sha256"] != payload["plan_sha256"]:
        raise SSHushError("plan_drift", "the task or its files changed after the preview")
    agents_dir().mkdir(parents=True, exist_ok=True)
    result = apply_plan(backend.paths.root, plan, plan.payload())
    proc = subprocess.run([launchctl(), "bootstrap", f"gui/{os.getuid()}", str(plist_path(payload["task_id"]))],
                          capture_output=True, text=True, check=False, timeout=20)
    if proc.returncode != 0:
        from sshush.mesh.changeset import apply_undo

        apply_undo(backend.paths.root, result["id"])
        raise SSHushError("launchctl_failed", "launchctl bootstrap failed; the plist was removed again: "
                          + (proc.stderr.strip()[:200] or "no detail"))
    backend.jobs.audit("task.install", {"task": payload["task_id"], "change": result["id"]})
    return result


def uninstall_plan(backend: Any, task_id: str) -> tuple[dict[str, Any], str, ChangePlan]:
    tasks = load_tasks(backend.paths.root)
    if task_id not in tasks["tasks"] and not plist_path(task_id).exists():
        raise ValidationError(f"no task {task_id}")
    tasks["tasks"].pop(task_id, None)
    import json

    changes = [FileChange(table_path(backend.paths.root), (json.dumps(tasks, indent=2, sort_keys=True) + "\n").encode(), 0o600)]
    if plist_path(task_id).exists():
        changes.insert(0, FileChange(plist_path(task_id), None, 0o644, note="LaunchAgent"))
    plan = ChangePlan(kind="task.uninstall", title=f"Remove task {task_id}", changes=changes,
                      allow_state_root=backend.paths.root)
    payload = {"action": "task.uninstall", "task_id": task_id, "plan_sha256": plan.payload()["plan_sha256"]}
    text = f"launchctl bootout gui/{os.getuid()}/{label_for(task_id)}\n" + plan.preview_text()
    return payload, text, plan


def uninstall(backend: Any, payload: dict[str, Any], plan: ChangePlan) -> dict[str, Any]:
    if plan.payload()["plan_sha256"] != payload["plan_sha256"]:
        raise SSHushError("plan_drift", "the task changed after the preview")
    subprocess.run([launchctl(), "bootout", f"gui/{os.getuid()}/{label_for(payload['task_id'])}"],
                   capture_output=True, text=True, check=False, timeout=20)
    return apply_plan(backend.paths.root, plan, plan.payload())


def run_task(backend: Any, task_id: str) -> dict[str, Any]:
    """What launchd runs. Never prompts; refuses anything that is no longer the approved definition."""
    task = load_tasks(backend.paths.root)["tasks"].get(task_id)
    if task is None:
        unknown: dict[str, Any] = backend.jobs.create_job(action="task.run", status="failed", payload={"task": task_id},
                                                          approval_id=None, error_code="unknown_task",
                                                          error_message="task is not installed")
        return unknown
    expected = digest({k: v for k, v in task.items() if k != "task_sha256"})
    base = {"task": task_id, "kind": task["kind"]}
    if expected != task.get("task_sha256"):
        changed: dict[str, Any] = backend.jobs.create_job(action="task.run", status="blocked", payload=base, approval_id=None,
                                                          error_code="task_changed",
                                                          error_message="task definition changed; approve it again")
        return changed
    try:
        status, message = _dispatch(backend, task)
    except SSHushError as exc:
        status, message = "failed", f"{exc.code}: {exc.message}"
    except Exception as exc:  # a scheduled job must always leave a record
        status, message = "failed", f"unexpected: {type(exc).__name__}"
    job: dict[str, Any] = backend.jobs.create_job(action="task.run", status=status, payload=base, approval_id=None,
                                  error_code=None if status == "succeeded" else "task_failed",
                                  error_message=message[:500])
    print(f"{now_iso()} {task_id} {status} {message}")
    return job


def _dispatch(backend: Any, task: dict[str, Any]) -> tuple[str, str]:
    kind = task["kind"]
    if kind == "sync":
        from sshush.mesh.syncjobs import get_assignment, record_run, run_preview

        args = task["args"]
        item = get_assignment(backend, args["assignment"])
        if digest(item) != args["assignment_sha256"]:
            return "blocked", "the assignment changed after the task was approved; reinstall the task"
        preview = run_preview(backend, args["assignment"], args["to"])
        job = backend.run_foreground(preview, preview.confirmation)
        record_run(backend, args["assignment"], args["to"], preview, job)
        return str(job["status"]), str(job.get("error_message") or preview.payload["backup_dir"])
    if kind == "matrix":
        from sshush.mesh.meshplan import matrix_preview

        payload, text, preview = matrix_preview(backend, purpose="mesh-tasks")
        if preview is None:
            return "succeeded", text.strip()
        job = backend.run_directed_check(preview, preview.confirmation)
        return str(job["status"]), str(job.get("error_message") or "all checks passed")
    if kind == "shellenv-check":
        from sshush.mesh.shellenv import check_local

        code, out = check_local()
        return ("succeeded" if code == 0 else "failed"), out.strip().splitlines()[-1] if out.strip() else f"exit {code}"
    if kind == "brew-diff":
        return brew_diff(backend)
    return "failed", "unknown kind"


def brew_diff(backend: Any) -> tuple[str, str]:
    brew = "/opt/homebrew/bin/brew" if Path("/opt/homebrew/bin/brew").exists() else "brew"
    env = dict(os.environ, HOMEBREW_NO_AUTO_UPDATE="1", HOMEBREW_NO_ANALYTICS="1")
    rows = []
    for flag in ("--formula", "--cask"):
        proc = subprocess.run([brew, "list", flag, "-1"], capture_output=True, text=True, timeout=120, env=env, check=False)
        if proc.returncode != 0:
            return "failed", f"brew list {flag} failed"
        rows += [f"{flag[2:]} {name}" for name in proc.stdout.split()]
    folder = state_dir(backend.paths.root, "brew")
    last = folder / "last.txt"
    before = set(last.read_text().split("\n")) - {""} if last.exists() else None
    now = sorted(set(rows))
    write_json(folder / "last.json", {"at": now_iso(), "count": len(now)})
    last.write_text("\n".join(now) + "\n")
    if before is None:
        return "succeeded", f"baseline saved: {len(now)} packages"
    added, gone = sorted(set(now) - before), sorted(before - set(now))
    return "succeeded", f"{len(added)} added, {len(gone)} removed" + (": " + ", ".join(added + ["-" + g for g in gone])[:300] if added or gone else "")
