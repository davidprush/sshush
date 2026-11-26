"""Durable job and audit store. Failed, partial, blocked, and interrupted are never success."""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC
from pathlib import Path
from typing import Any

from sshush.canon import payload_hash
from sshush.errors import SSHushError, ValidationError
from sshush.fsutil import PrivateConnection
from sshush.ids import new_id
from sshush.redact import SECRET_KEYS, redact

STATUSES = frozenset(
    {"queued", "running", "succeeded", "failed", "partial", "cancelled", "blocked", "dry_run", "interrupted"}
)
SUCCESS_STATUSES = frozenset({"succeeded"})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  action TEXT NOT NULL,
  status TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  payload_hash TEXT NOT NULL,
  approval_id TEXT,
  error_code TEXT,
  error_message TEXT,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  cancel_requested INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS job_events (
  id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL,
  ts TEXT NOT NULL,
  level TEXT NOT NULL,
  message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS audit (
  id TEXT PRIMARY KEY,
  ts TEXT NOT NULL,
  action TEXT NOT NULL,
  metadata_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS client_events (
  id TEXT PRIMARY KEY,
  ts TEXT NOT NULL,
  kind TEXT NOT NULL,
  message TEXT NOT NULL
);
"""


def _now() -> str:
    from datetime import datetime

    return datetime.now(UTC).isoformat()


def connect(path: Path) -> PrivateConnection:
    return PrivateConnection(path)


def init_db(path: Path) -> None:
    with connect(path) as conn:
        conn.executescript(_SCHEMA)


def is_success(status: str) -> bool:
    return status in SUCCESS_STATUSES


class JobStore:
    def __init__(self, path: Path) -> None:
        self.path = path
        init_db(path)

    def audit(self, action: str, metadata: dict[str, Any]) -> None:
        safe = redact(metadata)
        with connect(self.path) as conn:
            conn.execute(
                "INSERT INTO client_events (id, ts, kind, message) VALUES (?,?,?,?)",
                (new_id("cli"), _now(), "audit", action),
            )
            conn.execute(
                "INSERT INTO audit (id, ts, action, metadata_json) VALUES (?,?,?,?)",
                (new_id("aud"), _now(), action, json.dumps(safe, sort_keys=True)),
            )

    def client_event(self, kind: str, message: str) -> None:
        if kind not in {"connected", "disconnected", "info"}:
            raise ValidationError("invalid client event")
        with connect(self.path) as conn:
            conn.execute(
                "INSERT INTO client_events (id, ts, kind, message) VALUES (?,?,?,?)",
                (new_id("cli"), _now(), kind, message[:500]),
            )

    def list_client_events(self) -> list[dict[str, Any]]:
        with connect(self.path) as conn:
            rows = conn.execute("SELECT * FROM client_events ORDER BY ts").fetchall()
        return [dict(row) for row in rows]

    def create_job(
        self,
        *,
        action: str,
        status: str,
        payload: dict[str, Any],
        approval_id: str | None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> dict[str, Any]:
        if status not in STATUSES:
            raise ValidationError("invalid job status")
        _reject_secret_fields(payload)
        safe_payload = payload
        digest = payload_hash(safe_payload)
        job_id = new_id("job")
        now = _now()
        finished = now if status not in {"queued", "running"} else None
        with connect(self.path) as conn:
            conn.execute(
                """INSERT INTO jobs
                (id, action, status, payload_json, payload_hash, approval_id, error_code, error_message, created_at, finished_at, cancel_requested)
                VALUES (?,?,?,?,?,?,?,?,?,?,0)""",
                (
                    job_id,
                    action,
                    status,
                    json.dumps(safe_payload, sort_keys=True),
                    digest,
                    approval_id,
                    error_code,
                    None if error_message is None else error_message[:500],
                    now,
                    finished,
                ),
            )
        self.event(job_id, "info", f"created {status}")
        return self.get(job_id)

    def event(self, job_id: str, level: str, message: str) -> None:
        with connect(self.path) as conn:
            conn.execute(
                "INSERT INTO job_events (id, job_id, ts, level, message) VALUES (?,?,?,?,?)",
                (new_id("evt"), job_id, _now(), level, redact({"message": message})["message"][:500]),
            )

    def get(self, job_id: str) -> dict[str, Any]:
        with connect(self.path) as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise SSHushError("not_found", "job not found")
        return _job_dict(row)

    def list_jobs(self) -> list[dict[str, Any]]:
        with connect(self.path) as conn:
            rows = conn.execute("SELECT * FROM jobs ORDER BY created_at").fetchall()
        return [_job_dict(row) for row in rows]

    def request_cancel(self, job_id: str) -> dict[str, Any]:
        with connect(self.path) as conn:
            row = conn.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise SSHushError("not_found", "job not found")
            if row["status"] == "queued":
                conn.execute(
                    "UPDATE jobs SET status='cancelled', finished_at=?, error_code='cancelled', error_message='cancelled before start' WHERE id=? AND status='queued'",
                    (_now(), job_id),
                )
            elif row["status"] == "running":
                conn.execute("UPDATE jobs SET cancel_requested=1 WHERE id=?", (job_id,))
            else:
                raise SSHushError("not_cancellable", f"job is {row['status']}")
        self.event(job_id, "info", "cancel requested")
        return self.get(job_id)

    def reconcile_running(self) -> int:
        with connect(self.path) as conn:
            cur = conn.execute(
                """UPDATE jobs SET status='interrupted', error_code='service_restarted',
                   error_message='service restarted while the job was running', finished_at=?
                   WHERE status='running'""",
                (_now(),),
            )
            return int(cur.rowcount)

    def claim_next(self) -> dict[str, Any] | None:
        now = _now()
        conn = connect(self.path)
        try:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT id FROM jobs WHERE status='queued' AND cancel_requested=0 ORDER BY created_at LIMIT 1"
            ).fetchone()
            if row is None:
                cancelled = conn.execute(
                    "SELECT id FROM jobs WHERE status='queued' AND cancel_requested=1 ORDER BY created_at LIMIT 1"
                ).fetchone()
                if cancelled is not None:
                    conn.execute(
                        """UPDATE jobs SET status='cancelled', finished_at=?, error_code='cancelled', error_message='cancelled before start'
                           WHERE id=?""",
                        (now, cancelled["id"]),
                    )
                conn.execute("COMMIT")
                return None
            cur = conn.execute(
                "UPDATE jobs SET status='running', started_at=? WHERE id=? AND status='queued'",
                (now, row["id"]),
            )
            conn.execute("COMMIT")
            if cur.rowcount != 1:
                return None
        except Exception:
            conn.execute("ROLLBACK")
            raise
        finally:
            conn.close()
        return self.get(str(row["id"]))

    def finish(
        self,
        job_id: str,
        status: str,
        *,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> dict[str, Any]:
        if status not in STATUSES or status in {"queued", "running"}:
            raise ValidationError("finish status must be terminal")
        if is_success(status) and error_code:
            raise ValidationError("success cannot carry an error")
        with connect(self.path) as conn:
            conn.execute(
                """UPDATE jobs SET status=?, error_code=?, error_message=?, finished_at=? WHERE id=?""",
                (status, error_code, None if error_message is None else error_message[:500], _now(), job_id),
            )
        self.event(job_id, "info", status)
        return self.get(job_id)

    def cancel_requested(self, job_id: str) -> bool:
        with connect(self.path) as conn:
            row = conn.execute("SELECT cancel_requested FROM jobs WHERE id=?", (job_id,)).fetchone()
        return bool(row and row["cancel_requested"])

    def tamper_guard(self, job: dict[str, Any]) -> None:
        digest = payload_hash(job["payload"])
        if digest != job["payload_hash"]:
            raise SSHushError("payload_tamper", "job payload does not match its hash")


def _reject_secret_fields(obj: Any) -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if str(key).lower().replace("-", "_") in SECRET_KEYS:
                raise ValidationError("job payload cannot contain a secret field")
            _reject_secret_fields(value)
    elif isinstance(obj, list):
        for item in obj:
            _reject_secret_fields(item)
    elif isinstance(obj, str) and "-----BEGIN" in obj:
        raise ValidationError("job payload cannot contain a private key")


def _job_dict(row: sqlite3.Row) -> dict[str, Any]:
    payload = json.loads(row["payload_json"])
    return {
        "id": row["id"],
        "action": row["action"],
        "status": row["status"],
        "payload": payload,
        "payload_hash": row["payload_hash"],
        "approval_id": row["approval_id"],
        "error_code": row["error_code"],
        "error_message": row["error_message"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "cancel_requested": bool(row["cancel_requested"]),
        "success": is_success(row["status"]),
    }
