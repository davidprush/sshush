"""Declarative workflows, daily schedules, and local completion triggers.

Imported documents are untrusted configuration. They cannot name a shell, a
webhook, or a secret. Read steps may run when a person or an enabled schedule
starts the workflow. A mutating step always stops for a fresh foreground
approval. An interrupted mutation is marked uncertain and is not replayed.

A run has one owner at a time. The owner keeps a lease. After the lease
expires, a restart may repeat a read. It will not repeat a mutation.
"""

from __future__ import annotations

import json
import secrets
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sshush.canon import payload_hash
from sshush.errors import SSHushError, ValidationError
from sshush.ids import new_id
from sshush.jobs import connect
from sshush.redact import SECRET_KEYS, redact_text

READ_ACTIONS = frozenset({"host.read", "metrics.collect", "brew.inventory"})
MUTATING_ACTIONS = frozenset({"sync.push"})
ACTIONS = READ_ACTIONS | MUTATING_ACTIONS
ACTIVE = frozenset(
    {"queued", "running", "paused", "awaiting_approval", "awaiting_passphrase", "needs_reconciliation"}
)
TERMINAL = frozenset({"succeeded", "failed", "partial", "cancelled", "blocked"})
MAX_STEPS = 12
MAX_DOCUMENT = 65_536
MAX_DEPTH = 3
DEFAULT_GRACE = 900

_SCHEMA = """
CREATE TABLE IF NOT EXISTS wf_definitions (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  document_json TEXT NOT NULL,
  document_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wf_runs (
  id TEXT PRIMARY KEY,
  workflow_id TEXT NOT NULL,
  status TEXT NOT NULL,
  owner_token TEXT,
  lease_until TEXT,
  control TEXT NOT NULL DEFAULT '',
  trigger_kind TEXT NOT NULL,
  trigger_ref TEXT NOT NULL DEFAULT '',
  depth INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  started_at TEXT,
  finished_at TEXT,
  error_code TEXT,
  error_message TEXT
);
CREATE TABLE IF NOT EXISTS wf_steps (
  run_id TEXT NOT NULL,
  step_key TEXT NOT NULL,
  position INTEGER NOT NULL,
  action TEXT NOT NULL,
  status TEXT NOT NULL,
  attempts INTEGER NOT NULL DEFAULT 0,
  max_attempts INTEGER NOT NULL,
  timeout_seconds INTEGER NOT NULL,
  depends_json TEXT NOT NULL,
  spec_json TEXT NOT NULL,
  result_text TEXT NOT NULL DEFAULT '',
  error_code TEXT,
  error_message TEXT,
  started_at TEXT,
  finished_at TEXT,
  plan_hash TEXT,
  plan_json TEXT,
  PRIMARY KEY (run_id, step_key)
);
CREATE TABLE IF NOT EXISTS wf_schedules (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  workflow_id TEXT NOT NULL,
  enabled INTEGER NOT NULL,
  timezone TEXT NOT NULL,
  hour INTEGER NOT NULL,
  minute INTEGER NOT NULL,
  missed TEXT NOT NULL,
  grace_seconds INTEGER NOT NULL,
  next_fire_at TEXT,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wf_triggers (
  id TEXT PRIMARY KEY,
  workflow_id TEXT NOT NULL,
  source_workflow_id TEXT NOT NULL,
  on_status TEXT NOT NULL,
  enabled INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wf_fires (
  fire_key TEXT NOT NULL,
  slot TEXT NOT NULL,
  run_id TEXT,
  note TEXT NOT NULL DEFAULT '',
  PRIMARY KEY (fire_key, slot)
);
CREATE TABLE IF NOT EXISTS wf_events (
  id TEXT PRIMARY KEY,
  ts TEXT NOT NULL,
  kind TEXT NOT NULL,
  message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS wf_meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
"""


def _iso(moment: datetime) -> str:
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat()


def _parse(value: str | None) -> datetime | None:
    if not value:
        return None
    moment = datetime.fromisoformat(value)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC)


class WorkflowEngine:
    def __init__(
        self,
        jobs_db: Path,
        *,
        clock: Callable[[], datetime] | None = None,
        lease_seconds: int = 60,
    ) -> None:
        self.path = jobs_db
        self.clock = clock or (lambda: datetime.now(UTC))
        self._fail_before_fire_commit: Callable[[], None] | None = None
        if lease_seconds < 5 or lease_seconds > 300:
            raise ValidationError("workflow lease must be between 5 and 300 seconds")
        self.lease_seconds = lease_seconds
        self._ensure_schema()

    def now(self) -> datetime:
        moment = self.clock()
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        return moment.astimezone(UTC)

    def _ensure_schema(self) -> None:
        with connect(self.path) as conn:
            names = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "wf_meta" not in names:
            if self.path.exists() and "jobs" in names:
                from sshush.storage import sqlite_backup

                stamp = self.now().strftime("%Y%m%dT%H%M%S") + "-" + secrets.token_hex(3)
                sqlite_backup(self.path, self.path.with_name(self.path.name + f".bak-0.3.0-{stamp}"))
            with connect(self.path) as conn:
                conn.executescript(_SCHEMA)
                conn.execute(
                    "INSERT INTO wf_meta (key, value) VALUES ('schema', '1') ON CONFLICT(key) DO NOTHING"
                )
        with connect(self.path) as conn:
            cols = {str(row[1]) for row in conn.execute("PRAGMA table_info(wf_steps)")}
            if "plan_hash" not in cols:
                conn.execute("ALTER TABLE wf_steps ADD COLUMN plan_hash TEXT")
                conn.execute("ALTER TABLE wf_steps ADD COLUMN plan_json TEXT")

    def validate_document(self, document: Any) -> dict[str, Any]:
        if not isinstance(document, dict):
            raise ValidationError("a workflow document must be an object")
        raw = json.dumps(document)
        if len(raw.encode("utf-8")) > MAX_DOCUMENT:
            raise ValidationError("workflow document exceeds 64 KiB")
        _reject_secrets(document)
        allowed = {"name", "steps", "on"}
        extra = set(document) - allowed
        if extra:
            raise ValidationError("workflow document has unknown fields: " + ", ".join(sorted(extra)))
        from sshush.validate import display_name

        name = display_name(str(document.get("name", "")))
        steps = document.get("steps")
        if not isinstance(steps, list) or not steps or len(steps) > MAX_STEPS:
            raise ValidationError("a workflow needs 1 to 12 steps")
        clean_steps = [_validate_step(item) for item in steps]
        keys = [item["key"] for item in clean_steps]
        if len(set(keys)) != len(keys):
            raise ValidationError("step keys must be unique")
        known = set(keys)
        for item in clean_steps:
            missing = [dep for dep in item["depends_on"] if dep not in known]
            if missing:
                raise ValidationError("a step depends on an unknown step")
            if item["key"] in item["depends_on"]:
                raise ValidationError("a step cannot depend on itself")
        _topo(clean_steps)
        trigger = None
        if "on" in document:
            trigger = _validate_trigger(document["on"], name)
        return {"name": name, "steps": clean_steps, "on": trigger}

    def save(self, document: Any, *, enable_trigger: bool = False) -> dict[str, Any]:
        clean = self.validate_document(document)
        if clean["on"] is not None:
            source = self.get_by_name(str(clean["on"]["workflow"]))
            if source["name"] == clean["name"]:
                raise ValidationError("a workflow cannot trigger itself")
            self._reject_trigger_cycle(source["id"], clean["name"])
        moment = _iso(self.now())
        body = json.dumps(clean, sort_keys=True)
        digest = payload_hash(clean)
        with connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT id FROM wf_definitions WHERE name=?", (clean["name"],)).fetchone()
                if row is None:
                    workflow_id = new_id("wf")
                    conn.execute(
                        """INSERT INTO wf_definitions
                           (id, name, document_json, document_hash, created_at, updated_at)
                           VALUES (?,?,?,?,?,?)""",
                        (workflow_id, clean["name"], body, digest, moment, moment),
                    )
                else:
                    workflow_id = str(row["id"])
                    conn.execute(
                        """UPDATE wf_definitions SET document_json=?, document_hash=?, updated_at=? WHERE id=?""",
                        (body, digest, moment, workflow_id),
                    )
                if clean["on"] is None:
                    conn.execute("DELETE FROM wf_triggers WHERE workflow_id=?", (workflow_id,))
                else:
                    source = conn.execute(
                        "SELECT id FROM wf_definitions WHERE name=?", (clean["on"]["workflow"],)
                    ).fetchone()
                    if source is None:
                        raise ValidationError("trigger source workflow does not exist")
                    existing = conn.execute(
                        "SELECT id, enabled FROM wf_triggers WHERE workflow_id=?", (workflow_id,)
                    ).fetchone()
                    enabled = 1 if enable_trigger else 0
                    if existing is not None and not enable_trigger:
                        enabled = int(existing["enabled"])
                    if existing is None:
                        conn.execute(
                            """INSERT INTO wf_triggers
                               (id, workflow_id, source_workflow_id, on_status, enabled, created_at)
                               VALUES (?,?,?,?,?,?)""",
                            (
                                new_id("trg"),
                                workflow_id,
                                source["id"],
                                clean["on"]["status"],
                                enabled,
                                moment,
                            ),
                        )
                    else:
                        conn.execute(
                            """UPDATE wf_triggers SET source_workflow_id=?, on_status=?, enabled=? WHERE id=?""",
                            (source["id"], clean["on"]["status"], enabled, existing["id"]),
                        )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        self._event("workflow.save", clean["name"])
        return self.get(workflow_id)

    def import_text(self, text: str, *, enable_trigger: bool = False) -> dict[str, Any]:
        if len(text.encode("utf-8")) > MAX_DOCUMENT:
            raise ValidationError("workflow document exceeds 64 KiB")
        try:
            document = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValidationError("workflow import is not JSON") from exc
        return self.save(document, enable_trigger=enable_trigger)

    def list_workflows(self) -> list[dict[str, Any]]:
        with connect(self.path) as conn:
            rows = conn.execute("SELECT id FROM wf_definitions ORDER BY name").fetchall()
        return [self.get(str(row["id"])) for row in rows]

    def get(self, workflow_id: str) -> dict[str, Any]:
        with connect(self.path) as conn:
            row = conn.execute("SELECT * FROM wf_definitions WHERE id=?", (workflow_id,)).fetchone()
        if row is None:
            raise SSHushError("not_found", "workflow not found")
        document = json.loads(row["document_json"])
        return {
            "id": row["id"],
            "name": row["name"],
            "document": document,
            "document_hash": row["document_hash"],
            "updated_at": row["updated_at"],
        }

    def get_by_name(self, name: str) -> dict[str, Any]:
        with connect(self.path) as conn:
            row = conn.execute("SELECT id FROM wf_definitions WHERE name=?", (name,)).fetchone()
        if row is None:
            raise SSHushError("not_found", "workflow not found")
        return self.get(str(row["id"]))

    def set_trigger_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        workflow = self.get_by_name(name)
        with connect(self.path) as conn:
            row = conn.execute("SELECT * FROM wf_triggers WHERE workflow_id=?", (workflow["id"],)).fetchone()
            if row is None:
                raise ValidationError("this workflow has no completion trigger")
            if enabled:
                self._reject_trigger_cycle(str(row["source_workflow_id"]), workflow["name"])
            conn.execute(
                "UPDATE wf_triggers SET enabled=? WHERE workflow_id=?",
                (1 if enabled else 0, workflow["id"]),
            )
        return self.trigger_for(workflow["id"])

    def trigger_for(self, workflow_id: str) -> dict[str, Any]:
        with connect(self.path) as conn:
            row = conn.execute("SELECT * FROM wf_triggers WHERE workflow_id=?", (workflow_id,)).fetchone()
        if row is None:
            return {"enabled": False, "on_status": "", "source_workflow_id": ""}
        return {
            "enabled": bool(row["enabled"]),
            "on_status": row["on_status"],
            "source_workflow_id": row["source_workflow_id"],
        }

    def start_run(
        self,
        name: str,
        *,
        trigger_kind: str = "manual",
        trigger_ref: str = "",
        depth: int = 0,
    ) -> dict[str, Any]:
        if trigger_kind not in {"manual", "schedule", "workflow_completed"}:
            raise ValidationError("unknown workflow trigger")
        if depth < 0 or depth > MAX_DEPTH:
            raise ValidationError("trigger depth is outside the bound")
        workflow = self.get_by_name(name)
        moment = _iso(self.now())
        with connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                active = conn.execute(
                    "SELECT id FROM wf_runs WHERE workflow_id=? AND status IN ({})".format(
                        ",".join("?" for _ in ACTIVE)
                    ),
                    (workflow["id"], *tuple(ACTIVE)),
                ).fetchone()
                if active is not None:
                    raise SSHushError("already_running", "this workflow already has an active run")
                run_id = new_id("wfr")
                conn.execute(
                    """INSERT INTO wf_runs
                       (id, workflow_id, status, owner_token, lease_until, control, trigger_kind, trigger_ref,
                        depth, created_at, started_at, finished_at, error_code, error_message)
                       VALUES (?,?, 'queued', NULL, NULL, '', ?, ?, ?, ?, NULL, NULL, NULL, NULL)""",
                    (run_id, workflow["id"], trigger_kind, trigger_ref[:80], depth, moment),
                )
                for position, step in enumerate(workflow["document"]["steps"]):
                    retries = int(step["retries"]) if step["action"] in READ_ACTIONS else 0
                    conn.execute(
                        """INSERT INTO wf_steps
                           (run_id, step_key, position, action, status, attempts, max_attempts, timeout_seconds,
                            depends_json, spec_json, result_text)
                           VALUES (?,?,?,?, 'pending', 0, ?, ?, ?, ?, '')""",
                        (
                            run_id,
                            step["key"],
                            position,
                            step["action"],
                            retries + 1,
                            int(step["timeout_seconds"]),
                            json.dumps(step["depends_on"]),
                            json.dumps(step, sort_keys=True),
                        ),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        self._event("workflow.start", f"{name} {run_id} {trigger_kind}")
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> dict[str, Any]:
        with connect(self.path) as conn:
            row = conn.execute("SELECT * FROM wf_runs WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise SSHushError("not_found", "workflow run not found")
            steps = conn.execute(
                "SELECT * FROM wf_steps WHERE run_id=? ORDER BY position", (run_id,)
            ).fetchall()
        return _run_dict(row, steps)

    def list_runs(self, name: str | None = None) -> list[dict[str, Any]]:
        with connect(self.path) as conn:
            if name is None:
                rows = conn.execute("SELECT id FROM wf_runs ORDER BY created_at").fetchall()
            else:
                workflow = self.get_by_name(name)
                rows = conn.execute(
                    "SELECT id FROM wf_runs WHERE workflow_id=? ORDER BY created_at", (workflow["id"],)
                ).fetchall()
        return [self.get_run(str(row["id"])) for row in rows]

    def request_control(self, run_id: str, control: str) -> dict[str, Any]:
        if control not in {"pause", "cancel"}:
            raise ValidationError("control must be pause or cancel")
        with connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT status FROM wf_runs WHERE id=?", (run_id,)).fetchone()
                if row is None:
                    raise SSHushError("not_found", "workflow run not found")
                if row["status"] not in ACTIVE:
                    raise SSHushError("not_cancellable", f"run is {row['status']}")
                if row["status"] in {"queued", "paused", "awaiting_approval", "awaiting_passphrase"}:
                    status = "paused" if control == "pause" else "cancelled"
                    finished = None if status == "paused" else _iso(self.now())
                    conn.execute(
                        """UPDATE wf_runs SET status=?, control='', owner_token=NULL, lease_until=NULL,
                           finished_at=?, error_code=?, error_message=? WHERE id=?""",
                        (
                            status,
                            finished,
                            None if status == "paused" else "cancelled",
                            None if status == "paused" else "cancelled before the next step",
                            run_id,
                        ),
                    )
                else:
                    conn.execute("UPDATE wf_runs SET control=? WHERE id=?", (control, run_id))
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        self._event("workflow.control", f"{run_id} {control}")
        return self.get_run(run_id)

    def resume(self, run_id: str) -> dict[str, Any]:
        with connect(self.path) as conn:
            row = conn.execute("SELECT status FROM wf_runs WHERE id=?", (run_id,)).fetchone()
            if row is None:
                raise SSHushError("not_found", "workflow run not found")
            if row["status"] == "needs_reconciliation":
                raise SSHushError(
                    "needs_reconciliation",
                    "an interrupted mutation was not replayed. Reconcile before continuing.",
                )
            if row["status"] != "paused":
                raise SSHushError("not_paused", f"run is {row['status']}")
            conn.execute(
                "UPDATE wf_runs SET status='queued', control='', owner_token=NULL, lease_until=NULL WHERE id=? AND status='paused'",
                (run_id,),
            )
        self._event("workflow.resume", run_id)
        return self.get_run(run_id)

    def reconcile(self, run_id: str) -> dict[str, Any]:
        """Skip uncertain mutation steps. Do not execute them again."""
        moment = _iso(self.now())
        with connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute("SELECT status FROM wf_runs WHERE id=?", (run_id,)).fetchone()
                if row is None:
                    raise SSHushError("not_found", "workflow run not found")
                if row["status"] != "needs_reconciliation":
                    raise SSHushError("not_reconcilable", f"run is {row['status']}")
                conn.execute(
                    """UPDATE wf_steps SET status='skipped', finished_at=?, error_code='not_replayed',
                       error_message='interrupted mutation was not replayed' 
                       WHERE run_id=? AND status='uncertain'""",
                    (moment, run_id),
                )
                conn.execute(
                    """UPDATE wf_runs SET status='queued', control='', owner_token=NULL, lease_until=NULL,
                       error_code=NULL, error_message=NULL WHERE id=?""",
                    (run_id,),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        self._event("workflow.reconcile", f"{run_id} uncertain steps skipped, not replayed")
        return self.get_run(run_id)

    def recover_expired(self) -> int:
        """Apply restart rules to runs whose owner lease has expired."""
        moment = self.now()
        changed = 0
        with connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                rows = conn.execute(
                    "SELECT id, lease_until FROM wf_runs WHERE status='running'"
                ).fetchall()
                for row in rows:
                    lease = _parse(row["lease_until"])
                    if lease is not None and lease > moment:
                        continue
                    changed += self._recover_one(conn, str(row["id"]), moment)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return changed

    def _recover_one(self, conn: Any, run_id: str, moment: datetime) -> int:
        step = conn.execute(
            "SELECT step_key, action FROM wf_steps WHERE run_id=? AND status='running'", (run_id,)
        ).fetchone()
        stamp = _iso(moment)
        if step is not None and step["action"] in MUTATING_ACTIONS:
            conn.execute(
                """UPDATE wf_steps SET status='uncertain', finished_at=?, error_code='uncertain',
                   error_message='interrupted mutation was not replayed' WHERE run_id=? AND step_key=?""",
                (stamp, run_id, step["step_key"]),
            )
            conn.execute(
                """UPDATE wf_runs SET status='needs_reconciliation', owner_token=NULL, lease_until=NULL,
                   control='', error_code='uncertain',
                   error_message='a mutation was in progress and was not replayed' WHERE id=?""",
                (run_id,),
            )
            return 1
        if step is not None:
            conn.execute(
                """UPDATE wf_steps SET status='pending', started_at=NULL
                   WHERE run_id=? AND step_key=? AND status='running'""",
                (run_id, step["step_key"]),
            )
        conn.execute(
            """UPDATE wf_runs SET status='queued', owner_token=NULL, lease_until=NULL, control=''
               WHERE id=? AND status='running'""",
            (run_id,),
        )
        return 1

    def tick(
        self,
        label: str = "worker",
        *,
        step_runner: Callable[[dict[str, Any], Any], dict[str, str | None]],
        needs_passphrase: Callable[[dict[str, Any]], bool],
        external_cancel: Any = None,
    ) -> dict[str, Any]:
        """Claim at most one run and advance it by one step. The label is not the fence."""
        del label
        owner = _mint_owner()
        self.recover_expired()
        self.fire_schedules()
        run = self._claim_queued(owner)
        if run is None:
            return {"state": "idle", "run": None, "owner": owner}
        return self._advance(run, owner, step_runner, needs_passphrase, external_cancel)

    def _claim_queued(self, owner: str) -> dict[str, Any] | None:
        lease = _iso(self.now() + timedelta(seconds=self.lease_seconds))
        started = _iso(self.now())
        with connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT id FROM wf_runs WHERE status='queued' ORDER BY created_at LIMIT 1"
                ).fetchone()
                if row is None:
                    conn.execute("COMMIT")
                    return None
                cur = conn.execute(
                    """UPDATE wf_runs SET status='running', owner_token=?, lease_until=?, started_at=COALESCE(started_at, ?)
                       WHERE id=? AND status='queued' AND owner_token IS NULL""",
                    (owner, lease, started, row["id"]),
                )
                conn.execute("COMMIT")
                if cur.rowcount != 1:
                    return None
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return self.get_run(str(row["id"]))

    def _advance(
        self,
        run: dict[str, Any],
        owner: str,
        step_runner: Callable[[dict[str, Any], Any], dict[str, str | None]],
        needs_passphrase: Callable[[dict[str, Any]], bool],
        external_cancel: Any = None,
    ) -> dict[str, Any]:
        import threading

        current = self.get_run(run["id"])
        if current["owner_token"] != owner:
            return {"state": "idle", "run": current, "owner": owner}
        if current["control"] in {"pause", "cancel"}:
            return {"state": "finished", "run": self._apply_control(current["id"], owner), "owner": owner}
        step = _next_step(current["steps"])
        if step is None:
            finished = self._finish_from_steps(current["id"], owner)
            return {"state": "finished", "run": finished, "owner": owner}
        spec = step["spec"]
        if spec["action"] in MUTATING_ACTIONS:
            waited = self._mark_wait(
                current["id"],
                step["step_key"],
                owner,
                "awaiting_approval",
                "approval_required",
                "mutation waits for a fresh foreground approval",
            )
            if not waited:
                return {"state": "idle", "run": self.get_run(current["id"]), "owner": owner}
            return {"state": "waiting", "run": self.get_run(current["id"]), "owner": owner}
        if needs_passphrase(spec):
            if not self._mark_wait(
                current["id"],
                step["step_key"],
                owner,
                "awaiting_passphrase",
                "encrypted_identity",
                "foreground passphrase required; it is not stored",
            ):
                return {"state": "idle", "run": self.get_run(current["id"]), "owner": owner}
            return {"state": "waiting", "run": self.get_run(current["id"]), "owner": owner}
        cancel = external_cancel if external_cancel is not None else threading.Event()
        stop = threading.Event()
        beater = threading.Thread(
            target=self._heartbeat_loop, args=(current["id"], owner, cancel, stop), daemon=True
        )
        beater.start()
        if not self._mark_step(current["id"], step["step_key"], "running", owner):
            stop.set()
            beater.join(timeout=1)
            cancel.set()
            return {"state": "idle", "run": self.get_run(current["id"]), "owner": owner}
        try:
            result = step_runner(spec, cancel)
        except SSHushError as exc:
            result = {"status": "failed", "error_code": exc.code, "error_message": exc.message}
        finally:
            stop.set()
            beater.join(timeout=1)
        return {
            "state": "step",
            "run": self._record_step_result(current["id"], step, owner, result, cancel.is_set()),
            "owner": owner,
        }

    def _heartbeat_loop(self, run_id: str, owner: str, cancel: Any, stop: Any) -> None:
        last = self.now()
        while not stop.wait(0.1):
            if self.now() - last >= timedelta(milliseconds=500):
                if not self._heartbeat(run_id, owner):
                    cancel.set()
                    return
                last = self.now()
            control = self._control(run_id)
            if control in {"pause", "cancel"}:
                cancel.set()

    def _heartbeat(self, run_id: str, owner: str) -> bool:
        lease = _iso(self.now() + timedelta(seconds=self.lease_seconds))
        with connect(self.path) as conn:
            cur = conn.execute(
                "UPDATE wf_runs SET lease_until=? WHERE id=? AND owner_token=? AND status='running'",
                (lease, run_id, owner),
            )
        return bool(cur.rowcount == 1)

    def _control(self, run_id: str) -> str:
        with connect(self.path) as conn:
            row = conn.execute("SELECT control FROM wf_runs WHERE id=?", (run_id,)).fetchone()
        return "" if row is None else str(row["control"])

    def _mark_step(self, run_id: str, step_key: str, status: str, owner: str) -> bool:
        with connect(self.path) as conn:
            cur = conn.execute(
                """UPDATE wf_steps SET status=?, started_at=COALESCE(started_at, ?)
                   WHERE run_id=? AND step_key=? AND status='pending'
                   AND EXISTS (
                     SELECT 1 FROM wf_runs WHERE id=? AND owner_token=? AND status='running'
                   )""",
                (status, _iso(self.now()), run_id, step_key, run_id, owner),
            )
        return bool(cur.rowcount == 1)

    def _mark_wait(
        self, run_id: str, step_key: str, owner: str, status: str, code: str, message: str
    ) -> bool:
        """One transaction. A displaced owner does not change the step or the run."""
        with connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                step = conn.execute(
                    """UPDATE wf_steps SET status=?, error_code=?, error_message=?
                       WHERE run_id=? AND step_key=? AND status='pending'
                       AND EXISTS (
                         SELECT 1 FROM wf_runs WHERE id=? AND owner_token=? AND status='running'
                       )""",
                    (status, code, message, run_id, step_key, run_id, owner),
                )
                if step.rowcount != 1:
                    conn.execute("ROLLBACK")
                    return False
                run = conn.execute(
                    """UPDATE wf_runs SET status=?, owner_token=NULL, lease_until=NULL, error_code=?, error_message=?
                       WHERE id=? AND owner_token=? AND status='running'""",
                    (status, code, message, run_id, owner),
                )
                if run.rowcount != 1:
                    conn.execute("ROLLBACK")
                    return False
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return True

    def _record_step_result(
        self,
        run_id: str,
        step: dict[str, Any],
        owner: str,
        result: dict[str, str | None],
        cancelled: bool,
    ) -> dict[str, Any]:
        status = str(result.get("status") or "failed")
        code = result.get("error_code")
        message = redact_text(str(result.get("error_message") or ""))[:500]
        control = self._control(run_id)
        moment = _iso(self.now())
        if status == "succeeded" and code:
            status = "failed"
        if cancelled and status == "succeeded":
            status = "failed"
            code = "cancelled"
            message = "cancelled"
        with connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                owned = conn.execute(
                    "SELECT id FROM wf_runs WHERE id=? AND owner_token=?", (run_id, owner)
                ).fetchone()
                if owned is None:
                    conn.execute("COMMIT")
                    return self.get_run(run_id)
                attempts = int(step["attempts"]) + 1
                retry = (
                    status == "failed"
                    and step["action"] in READ_ACTIONS
                    and attempts < int(step["max_attempts"])
                    and control not in {"pause", "cancel"}
                )
                stored = "pending" if retry else status
                if control == "pause" and status != "succeeded":
                    stored = "pending"
                if control == "cancel" and status != "succeeded":
                    stored = "cancelled"
                cur = conn.execute(
                    """UPDATE wf_steps SET status=?, attempts=?, result_text=?, error_code=?, error_message=?,
                       finished_at=? WHERE run_id=? AND step_key=?
                       AND EXISTS (SELECT 1 FROM wf_runs WHERE id=? AND owner_token=? AND status='running')""",
                    (
                        stored,
                        attempts,
                        "" if stored == "pending" else redact_text(str(result.get("error_message") or status))[:2000],
                        None if stored == "pending" else code,
                        None if stored == "pending" else message,
                        None if stored == "pending" else moment,
                        run_id,
                        step["step_key"],
                        run_id,
                        owner,
                    ),
                )
                if cur.rowcount != 1:
                    conn.execute("COMMIT")
                    return self.get_run(run_id)
                if control == "cancel":
                    conn.execute(
                        """UPDATE wf_runs SET status='cancelled', control='', owner_token=NULL, lease_until=NULL,
                           finished_at=?, error_code='cancelled', error_message='cancelled'
                           WHERE id=? AND owner_token=? AND status='running'""",
                        (moment, run_id, owner),
                    )
                elif control == "pause":
                    conn.execute(
                        """UPDATE wf_runs SET status='paused', control='', owner_token=NULL, lease_until=NULL
                           WHERE id=? AND owner_token=? AND status='running'""",
                        (run_id, owner),
                    )
                else:
                    conn.execute(
                        "UPDATE wf_runs SET lease_until=? WHERE id=? AND owner_token=? AND status='running'",
                        (_iso(self.now() + timedelta(seconds=self.lease_seconds)), run_id, owner),
                    )
                    conn.execute(
                        """UPDATE wf_runs SET status='queued', owner_token=NULL, lease_until=NULL
                           WHERE id=? AND owner_token=? AND status='running'""",
                        (run_id, owner),
                    )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        updated = self.get_run(run_id)
        if updated["status"] in TERMINAL:
            self._fire_triggers(updated)
        return updated

    def _apply_control(self, run_id: str, owner: str) -> dict[str, Any]:
        moment = _iso(self.now())
        changed = False
        with connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT control FROM wf_runs WHERE id=? AND owner_token=? AND status='running'",
                    (run_id, owner),
                ).fetchone()
                if row is None:
                    conn.execute("ROLLBACK")
                    return self.get_run(run_id)
                if row["control"] == "cancel":
                    cur = conn.execute(
                        """UPDATE wf_runs SET status='cancelled', control='', owner_token=NULL, lease_until=NULL,
                           finished_at=?, error_code='cancelled', error_message='cancelled'
                           WHERE id=? AND owner_token=? AND status='running'""",
                        (moment, run_id, owner),
                    )
                    changed = cur.rowcount == 1
                elif row["control"] == "pause":
                    cur = conn.execute(
                        """UPDATE wf_runs SET status='paused', control='', owner_token=NULL, lease_until=NULL
                           WHERE id=? AND owner_token=? AND status='running'""",
                        (run_id, owner),
                    )
                    changed = cur.rowcount == 1
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        updated = self.get_run(run_id)
        if changed and updated["status"] in TERMINAL:
            self._fire_triggers(updated)
        return updated

    def _finish_from_steps(self, run_id: str, owner: str) -> dict[str, Any]:
        moment = _iso(self.now())
        changed_run = False
        with connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                owned = conn.execute(
                    "SELECT id FROM wf_runs WHERE id=? AND owner_token=? AND status='running'",
                    (run_id, owner),
                ).fetchone()
                if owned is None:
                    conn.execute("ROLLBACK")
                    return self.get_run(run_id)
                for _ in range(MAX_STEPS):
                    rows = conn.execute(
                        "SELECT step_key, status, depends_json FROM wf_steps WHERE run_id=?", (run_id,)
                    ).fetchall()
                    by_key = {row["step_key"]: row for row in rows}
                    changed = False
                    for row in rows:
                        if row["status"] != "pending":
                            continue
                        deps = [by_key[key] for key in json.loads(row["depends_json"])]
                        if any(item["status"] in {"failed", "cancelled", "skipped", "uncertain", "blocked"} for item in deps):
                            cur = conn.execute(
                                """UPDATE wf_steps SET status='skipped', finished_at=?, error_code='dependency',
                                   error_message='a dependency did not succeed'
                                   WHERE run_id=? AND step_key=? AND status='pending'
                                   AND EXISTS (
                                     SELECT 1 FROM wf_runs WHERE id=? AND owner_token=? AND status='running'
                                   )""",
                                (moment, run_id, row["step_key"], run_id, owner),
                            )
                            changed = cur.rowcount == 1
                    if not changed:
                        break
                rows = conn.execute("SELECT status FROM wf_steps WHERE run_id=?", (run_id,)).fetchall()
                statuses = [row["status"] for row in rows]
                if any(item == "uncertain" for item in statuses):
                    final = "needs_reconciliation"
                elif statuses and all(item == "succeeded" for item in statuses):
                    final = "succeeded"
                elif any(item == "succeeded" for item in statuses):
                    final = "partial"
                elif any(item == "cancelled" for item in statuses):
                    final = "cancelled"
                elif any(item == "blocked" for item in statuses):
                    final = "blocked"
                else:
                    final = "failed"
                finished = None if final not in TERMINAL else moment
                cur = conn.execute(
                    """UPDATE wf_runs SET status=?, owner_token=NULL, lease_until=NULL, finished_at=?,
                       error_code=?, error_message=? WHERE id=? AND owner_token=? AND status='running'""",
                    (
                        final,
                        finished,
                        None if final == "succeeded" else final,
                        None if final == "succeeded" else final,
                        run_id,
                        owner,
                    ),
                )
                changed_run = cur.rowcount == 1
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        updated = self.get_run(run_id)
        if changed_run and updated["status"] in TERMINAL:
            self._fire_triggers(updated)
        return updated

    def claim_for_side_effect(self, run_id: str, step_key: str) -> dict[str, str]:
        """Fence a waiting step before any copy or other mutation. The token is unguessable."""
        owner = _mint_owner()
        lease = _iso(self.now() + timedelta(seconds=self.lease_seconds))
        with connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                run = conn.execute("SELECT status FROM wf_runs WHERE id=?", (run_id,)).fetchone()
                step = conn.execute(
                    "SELECT status, action FROM wf_steps WHERE run_id=? AND step_key=?",
                    (run_id, step_key),
                ).fetchone()
                if run is None or step is None:
                    raise SSHushError("not_found", "workflow step not found")
                if run["status"] not in {"awaiting_approval", "awaiting_passphrase"} or step["status"] != run["status"]:
                    raise SSHushError("not_waiting", f"run is {run['status']} and step is {step['status']}")
                cur = conn.execute(
                    """UPDATE wf_runs SET status='running', owner_token=?, lease_until=?, control=''
                       WHERE id=? AND status=? AND owner_token IS NULL""",
                    (owner, lease, run_id, run["status"]),
                )
                if cur.rowcount != 1:
                    raise SSHushError("already_running", "another owner holds this run")
                marked = conn.execute(
                    """UPDATE wf_steps SET status='running', started_at=COALESCE(started_at, ?)
                       WHERE run_id=? AND step_key=? AND status=?""",
                    (_iso(self.now()), run_id, step_key, step["status"]),
                )
                if marked.rowcount != 1:
                    raise SSHushError("not_waiting", "the step changed before it could be claimed")
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return {"owner": owner, "run_id": run_id, "step_key": step_key, "action": str(step["action"])}

    def release_claim(self, claim: dict[str, str], back_to: str) -> dict[str, Any]:
        """Return a claimed step to waiting. Used only when no copy has started."""
        if back_to not in {"awaiting_approval", "awaiting_passphrase"}:
            raise ValidationError("a claim can only be released back to a waiting status")
        with connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                cur = conn.execute(
                    """UPDATE wf_runs SET status=?, owner_token=NULL, lease_until=NULL
                       WHERE id=? AND owner_token=? AND status='running'""",
                    (back_to, claim["run_id"], claim["owner"]),
                )
                if cur.rowcount != 1:
                    conn.execute("ROLLBACK")
                    raise SSHushError("lost_lease", "this claim no longer owns the run")
                conn.execute(
                    """UPDATE wf_steps SET status=? WHERE run_id=? AND step_key=? AND status='running'""",
                    (back_to, claim["run_id"], claim["step_key"]),
                )
                conn.execute("COMMIT")
            except SSHushError:
                raise
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return self.get_run(claim["run_id"])

    def store_plan(self, run_id: str, step_key: str, payload: dict[str, Any]) -> str:
        """Bind a fresh dry-run to the waiting step. The payload must not carry a secret."""
        _reject_secrets(payload)
        digest = payload_hash(payload)
        body = json.dumps(payload, sort_keys=True)
        with connect(self.path) as conn:
            cur = conn.execute(
                """UPDATE wf_steps SET plan_hash=?, plan_json=?
                   WHERE run_id=? AND step_key=? AND status='awaiting_approval'""",
                (digest, body, run_id, step_key),
            )
            if cur.rowcount != 1:
                raise SSHushError("not_waiting", "preview only binds a step that is waiting for approval")
        return digest

    def clear_plan(self, claim: dict[str, str]) -> None:
        with connect(self.path) as conn:
            conn.execute(
                """UPDATE wf_steps SET plan_hash=NULL, plan_json=NULL
                   WHERE run_id=? AND step_key=?
                   AND EXISTS (SELECT 1 FROM wf_runs WHERE id=? AND owner_token=?)""",
                (claim["run_id"], claim["step_key"], claim["run_id"], claim["owner"]),
            )

    def finish_claim(self, claim: dict[str, str], result: dict[str, str | None], *, cancelled: bool = False) -> dict[str, Any]:
        """Record the outcome of a claim. A stale owner does not write."""
        run = self.get_run(claim["run_id"])
        if run["owner_token"] != claim["owner"]:
            return run
        step = next(item for item in run["steps"] if item["step_key"] == claim["step_key"])
        action = step["action"]
        status = str(result.get("status") or "failed")
        if action in MUTATING_ACTIONS and (cancelled or status in {"cancelled", "uncertain"}):
            result = {
                "status": "uncertain",
                "error_code": "uncertain",
                "error_message": "interrupted mutation was not replayed",
            }
            cancelled = False
        if status == "uncertain" or result.get("status") == "uncertain":
            moment = _iso(self.now())
            with connect(self.path) as conn:
                conn.execute("BEGIN IMMEDIATE")
                try:
                    cur = conn.execute(
                        """UPDATE wf_steps SET status='uncertain', attempts=attempts+1, finished_at=?,
                           error_code='uncertain', error_message='interrupted mutation was not replayed'
                           WHERE run_id=? AND step_key=? AND status='running'
                           AND EXISTS (SELECT 1 FROM wf_runs WHERE id=? AND owner_token=? AND status='running')""",
                        (moment, claim["run_id"], claim["step_key"], claim["run_id"], claim["owner"]),
                    )
                    if cur.rowcount == 1:
                        conn.execute(
                            """UPDATE wf_runs SET status='needs_reconciliation', owner_token=NULL, lease_until=NULL,
                               error_code='uncertain',
                               error_message='a mutation was in progress and was not replayed'
                               WHERE id=? AND owner_token=?""",
                            (claim["run_id"], claim["owner"]),
                        )
                    conn.execute("COMMIT")
                except Exception:
                    conn.execute("ROLLBACK")
                    raise
            return self.get_run(claim["run_id"])
        return self._record_step_result(claim["run_id"], step, claim["owner"], result, cancelled)

    def add_schedule(
        self,
        name: str,
        workflow_name: str,
        *,
        hour: int,
        minute: int,
        timezone: str,
        missed: str = "skip",
        grace_seconds: int = DEFAULT_GRACE,
        enabled: bool = True,
    ) -> dict[str, Any]:
        from sshush.validate import display_name

        schedule_name = display_name(name)
        if hour < 0 or hour > 23 or minute < 0 or minute > 59:
            raise ValidationError("schedule time is not a valid hour and minute")
        if missed not in {"skip", "once"}:
            raise ValidationError("missed rule must be skip or once")
        if grace_seconds < 0 or grace_seconds > 86_400:
            raise ValidationError("grace must be between 0 and 86400 seconds")
        try:
            ZoneInfo(timezone)
        except ZoneInfoNotFoundError as exc:
            raise ValidationError("unknown timezone") from exc
        workflow = self.get_by_name(workflow_name)
        next_fire = _iso(_next_daily(self.now(), hour, minute, timezone))
        moment = _iso(self.now())
        with connect(self.path) as conn:
            row = conn.execute("SELECT id FROM wf_schedules WHERE name=?", (schedule_name,)).fetchone()
            if row is None:
                schedule_id = new_id("sch")
                conn.execute(
                    """INSERT INTO wf_schedules
                       (id, name, workflow_id, enabled, timezone, hour, minute, missed, grace_seconds, next_fire_at, created_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        schedule_id,
                        schedule_name,
                        workflow["id"],
                        1 if enabled else 0,
                        timezone,
                        hour,
                        minute,
                        missed,
                        grace_seconds,
                        next_fire,
                        moment,
                    ),
                )
            else:
                schedule_id = str(row["id"])
                conn.execute(
                    """UPDATE wf_schedules SET workflow_id=?, enabled=?, timezone=?, hour=?, minute=?, missed=?,
                       grace_seconds=?, next_fire_at=? WHERE id=?""",
                    (
                        workflow["id"],
                        1 if enabled else 0,
                        timezone,
                        hour,
                        minute,
                        missed,
                        grace_seconds,
                        next_fire,
                        schedule_id,
                    ),
                )
        self._event("schedule.save", f"{schedule_name} next {next_fire} missed={missed}")
        return self.get_schedule(schedule_id)

    def set_schedule_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        with connect(self.path) as conn:
            row = conn.execute("SELECT id FROM wf_schedules WHERE name=?", (name,)).fetchone()
            if row is None:
                raise SSHushError("not_found", "schedule not found")
            conn.execute("UPDATE wf_schedules SET enabled=? WHERE id=?", (1 if enabled else 0, row["id"]))
        return self.get_schedule(str(row["id"]))

    def get_schedule(self, schedule_id: str) -> dict[str, Any]:
        with connect(self.path) as conn:
            row = conn.execute("SELECT * FROM wf_schedules WHERE id=?", (schedule_id,)).fetchone()
        if row is None:
            raise SSHushError("not_found", "schedule not found")
        workflow = self.get(str(row["workflow_id"]))
        return _schedule_dict(row, workflow["name"])

    def list_schedules(self) -> list[dict[str, Any]]:
        with connect(self.path) as conn:
            rows = conn.execute("SELECT id FROM wf_schedules ORDER BY name").fetchall()
        return [self.get_schedule(str(row["id"])) for row in rows]

    def fire_schedules(self) -> list[str]:
        fired: list[str] = []
        moment = self.now()
        for schedule in self.list_schedules():
            if not schedule["enabled"] or not schedule["next_fire_at"]:
                continue
            due = _parse(schedule["next_fire_at"])
            if due is None or moment < due:
                continue
            slot = schedule["next_fire_at"]
            late = moment - due
            grace = timedelta(seconds=int(schedule["grace_seconds"]))
            too_late = late > grace
            allow_run = not (too_late and schedule["missed"] == "skip")
            nxt = _iso(
                _next_daily(
                    moment if too_late else (due),
                    int(schedule["hour"]),
                    int(schedule["minute"]),
                    schedule["timezone"],
                )
            )
            note = "missed" if too_late and schedule["missed"] == "skip" else ("catchup" if too_late else "fired")
            run_id = self._reserve_slot_and_run(
                fire_key=schedule["id"],
                slot=slot,
                workflow_name=schedule["workflow"],
                trigger_kind="schedule",
                trigger_ref=schedule["id"],
                depth=0,
                note=note,
                allow_run=allow_run,
                schedule_id=schedule["id"],
                next_fire_at=nxt,
            )
            if run_id:
                fired.append(run_id)
                self._event("schedule.fire", f"{schedule['name']} {slot} {run_id}")
            elif note == "missed":
                self._event("schedule.missed", f"{schedule['name']} skipped late slot {slot}")
        return fired

    def _reserve_slot_and_run(
        self,
        *,
        fire_key: str,
        slot: str,
        workflow_name: str,
        trigger_kind: str,
        trigger_ref: str,
        depth: int,
        note: str,
        allow_run: bool,
        schedule_id: str | None = None,
        next_fire_at: str | None = None,
    ) -> str | None:
        """Reserve the slot and, when allowed, create the run in the same transaction."""
        with connect(self.path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                existing = conn.execute(
                    "SELECT fire_key FROM wf_fires WHERE fire_key=? AND slot=?",
                    (fire_key, slot),
                ).fetchone()
                if existing is not None:
                    if schedule_id and next_fire_at:
                        conn.execute(
                            "UPDATE wf_schedules SET next_fire_at=? WHERE id=? AND next_fire_at=?",
                            (next_fire_at, schedule_id, slot),
                        )
                    conn.execute("COMMIT")
                    return None
                workflow_row = conn.execute(
                    "SELECT id, document_json FROM wf_definitions WHERE name=?",
                    (workflow_name,),
                ).fetchone()
                if workflow_row is None:
                    raise SSHushError("not_found", "workflow not found")
                run_id = None
                if allow_run:
                    active = conn.execute(
                        "SELECT id FROM wf_runs WHERE workflow_id=? AND status IN ({})".format(
                            ",".join("?" for _ in ACTIVE)
                        ),
                        (workflow_row["id"], *tuple(ACTIVE)),
                    ).fetchone()
                    if active is None:
                        run_id = self._insert_run_on(
                            conn, workflow_row, trigger_kind, trigger_ref, depth
                        )
                conn.execute(
                    "INSERT INTO wf_fires (fire_key, slot, run_id, note) VALUES (?,?,?,?)",
                    (fire_key, slot, run_id, note if run_id or not allow_run else "skipped"),
                )
                if schedule_id and next_fire_at:
                    conn.execute(
                        "UPDATE wf_schedules SET next_fire_at=? WHERE id=? AND next_fire_at=?",
                        (next_fire_at, schedule_id, slot),
                    )
                if self._fail_before_fire_commit is not None:
                    self._fail_before_fire_commit()
                conn.execute("COMMIT")
                return run_id
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def _insert_run_on(self, conn: Any, workflow_row: Any, trigger_kind: str, trigger_ref: str, depth: int) -> str:
        document = json.loads(workflow_row["document_json"])
        moment = _iso(self.now())
        run_id = new_id("wfr")
        conn.execute(
            """INSERT INTO wf_runs
               (id, workflow_id, status, owner_token, lease_until, control, trigger_kind, trigger_ref,
                depth, created_at, started_at, finished_at, error_code, error_message)
               VALUES (?,?, 'queued', NULL, NULL, '', ?, ?, ?, ?, NULL, NULL, NULL, NULL)""",
            (run_id, workflow_row["id"], trigger_kind, trigger_ref[:80], depth, moment),
        )
        for position, step in enumerate(document["steps"]):
            retries = int(step["retries"]) if step["action"] in READ_ACTIONS else 0
            conn.execute(
                """INSERT INTO wf_steps
                   (run_id, step_key, position, action, status, attempts, max_attempts, timeout_seconds,
                    depends_json, spec_json, result_text)
                   VALUES (?,?,?,?, 'pending', 0, ?, ?, ?, ?, '')""",
                (
                    run_id,
                    step["key"],
                    position,
                    step["action"],
                    retries + 1,
                    int(step["timeout_seconds"]),
                    json.dumps(step["depends_on"]),
                    json.dumps(step, sort_keys=True),
                ),
            )
        return run_id

    def _advance_schedule(self, schedule: dict[str, Any], moment: datetime, *, from_now: bool) -> None:
        if from_now:
            nxt = _next_daily(moment, int(schedule["hour"]), int(schedule["minute"]), schedule["timezone"])
        else:
            slot = _parse(schedule["next_fire_at"]) or moment
            nxt = _next_daily(slot, int(schedule["hour"]), int(schedule["minute"]), schedule["timezone"])
        with connect(self.path) as conn:
            conn.execute("UPDATE wf_schedules SET next_fire_at=? WHERE id=?", (_iso(nxt), schedule["id"]))

    def _note_fire(self, fire_key: str, slot: str, run_id: str | None, note: str) -> None:
        with connect(self.path) as conn:
            conn.execute(
                """INSERT INTO wf_fires (fire_key, slot, run_id, note) VALUES (?,?,?,?)
                   ON CONFLICT(fire_key, slot) DO NOTHING""",
                (fire_key, slot, run_id, note),
            )

    def _fire_exists(self, fire_key: str, slot: str) -> bool:
        with connect(self.path) as conn:
            row = conn.execute(
                "SELECT fire_key FROM wf_fires WHERE fire_key=? AND slot=?", (fire_key, slot)
            ).fetchone()
        return row is not None

    def _fire_triggers(self, run: dict[str, Any]) -> None:
        if run["status"] not in TERMINAL:
            return
        if int(run["depth"]) >= MAX_DEPTH:
            self._event("trigger.depth", f"{run['id']} depth {run['depth']} not extended")
            return
        with connect(self.path) as conn:
            rows = conn.execute(
                "SELECT * FROM wf_triggers WHERE source_workflow_id=? AND enabled=1",
                (run["workflow_id"],),
            ).fetchall()
        for row in rows:
            if row["on_status"] not in {run["status"], "any"}:
                continue
            target = self.get(str(row["workflow_id"]))
            try:
                self._reject_trigger_cycle(str(row["source_workflow_id"]), target["name"])
            except ValidationError as exc:
                self._event("trigger.skipped", f"{target['name']} {exc.message}")
                continue
            started = self._reserve_slot_and_run(
                fire_key=str(row["id"]),
                slot=run["id"],
                workflow_name=target["name"],
                trigger_kind="workflow_completed",
                trigger_ref=run["id"],
                depth=int(run["depth"]) + 1,
                note="fired",
                allow_run=True,
            )
            if started:
                self._event("trigger.fire", f"{target['name']} from {run['id']}")

    def _reject_trigger_cycle(self, source_id: str, target_name: str) -> None:
        target = None
        try:
            target = self.get_by_name(target_name)
        except SSHushError:
            return
        if target["id"] == source_id:
            raise ValidationError("trigger cycle rejected")
        seen = {target["id"]}
        stack = [target["id"]]
        while stack:
            current = stack.pop()
            with connect(self.path) as conn:
                rows = conn.execute(
                    "SELECT workflow_id FROM wf_triggers WHERE source_workflow_id=? AND enabled=1",
                    (current,),
                ).fetchall()
            for row in rows:
                nxt = str(row["workflow_id"])
                if nxt == source_id or nxt in seen:
                    raise ValidationError("trigger cycle rejected")
                seen.add(nxt)
                stack.append(nxt)

    def events(self) -> list[dict[str, str]]:
        with connect(self.path) as conn:
            rows = conn.execute("SELECT ts, kind, message FROM wf_events ORDER BY ts").fetchall()
        return [{"ts": row["ts"], "kind": row["kind"], "message": row["message"]} for row in rows]

    def _event(self, kind: str, message: str) -> None:
        with connect(self.path) as conn:
            conn.execute(
                "INSERT INTO wf_events (id, ts, kind, message) VALUES (?,?,?,?)",
                (new_id("evt"), _iso(self.now()), kind, redact_text(message)[:500]),
            )


def _validate_step(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ValidationError("a step must be an object")
    _reject_secrets(item)
    action = item.get("action")
    if action not in ACTIONS:
        raise ValidationError("workflow step action is not supported")
    base = {
        "key",
        "action",
        "src_device_id",
        "device_id",
        "endpoint_id",
        "identity_key_id",
        "timeout_seconds",
        "retries",
        "depends_on",
    }
    extra_ok = {"local_path", "remote_path", "conflict", "includes", "excludes"} if action == "sync.push" else set()
    unknown = set(item) - base - extra_ok
    if unknown:
        raise ValidationError("step has unknown fields: " + ", ".join(sorted(unknown)))
    key = str(item.get("key", ""))
    if not __import__("re").fullmatch(r"[a-z][a-z0-9_]{0,31}", key):
        raise ValidationError("step key must be a short lowercase token")
    src = _id("dev", item.get("src_device_id"), empty_ok=False)
    device = _id("dev", item.get("device_id"), empty_ok=False)
    endpoint = _id("ep", item.get("endpoint_id"), empty_ok=False)
    identity = _id("key", item.get("identity_key_id", ""), empty_ok=True)
    try:
        timeout = int(item.get("timeout_seconds", 20))
        retries = int(item.get("retries", 0))
    except (TypeError, ValueError) as exc:
        raise ValidationError("timeout and retries must be integers") from exc
    if timeout < 1 or timeout > 60:
        raise ValidationError("step timeout must be from 1 to 60 seconds")
    if retries < 0 or retries > 3:
        raise ValidationError("step retries must be from 0 to 3")
    depends = item.get("depends_on") or []
    if not isinstance(depends, list) or len(depends) > 8:
        raise ValidationError("depends_on must be a short list")
    depends_clean = []
    for dep in depends:
        if not isinstance(dep, str) or not __import__("re").fullmatch(r"[a-z][a-z0-9_]{0,31}", dep):
            raise ValidationError("dependency key is invalid")
        depends_clean.append(dep)
    step = {
        "key": key,
        "action": action,
        "src_device_id": src,
        "device_id": device,
        "endpoint_id": endpoint,
        "identity_key_id": identity,
        "timeout_seconds": timeout,
        "retries": retries if action in READ_ACTIONS else 0,
        "depends_on": depends_clean,
    }
    if action == "sync.push":
        from sshush.ops import sync as syncop

        if item.get("delete") is True:
            raise ValidationError("workflow sync cannot enable deletion")
        conflict = str(item.get("conflict", "update"))
        if conflict not in {"update", "skip"}:
            raise ValidationError("conflict must be update or skip")
        step.update(
            {
                "local_path": syncop.validate_path(str(item.get("local_path", ""))),
                "remote_path": syncop.validate_path(str(item.get("remote_path", ""))),
                "conflict": conflict,
                "includes": syncop.validate_patterns(list(item.get("includes") or [])),
                "excludes": syncop.validate_patterns(list(item.get("excludes") or [])),
                "delete": False,
            }
        )
    return step


def _validate_trigger(item: Any, workflow_name: str) -> dict[str, str]:
    if not isinstance(item, dict):
        raise ValidationError("trigger must be an object")
    if set(item) != {"workflow", "status"}:
        raise ValidationError("trigger only accepts workflow and status")
    from sshush.validate import display_name

    source = display_name(str(item.get("workflow", "")))
    if source == workflow_name:
        raise ValidationError("a workflow cannot trigger itself")
    status = str(item.get("status", ""))
    if status not in {"succeeded", "failed", "any"}:
        raise ValidationError("trigger status must be succeeded, failed, or any")
    return {"workflow": source, "status": status}


def _id(prefix: str, value: Any, *, empty_ok: bool) -> str:
    text = "" if value is None else str(value)
    if text == "" and empty_ok:
        return ""
    from sshush.ids import require_id

    return require_id(prefix, text)


def _reject_secrets(obj: Any) -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            folded = str(key).lower().replace("-", "_")
            if folded in SECRET_KEYS or folded in {"command", "shell", "argv", "script", "webhook", "url", "eval"}:
                raise ValidationError("workflow document contains a forbidden field")
            _reject_secrets(value)
    elif isinstance(obj, list):
        for item in obj:
            _reject_secrets(item)
    elif isinstance(obj, str) and "-----BEGIN" in obj:
        raise ValidationError("workflow document cannot contain a private key")


def _topo(steps: list[dict[str, Any]]) -> None:
    pending = {step["key"]: step for step in steps}
    while pending:
        ready = [key for key, step in pending.items() if all(dep not in pending for dep in step["depends_on"])]
        if not ready:
            raise ValidationError("workflow steps contain a cycle")
        pending.pop(sorted(ready)[0])


def _next_step(steps: list[dict[str, Any]]) -> dict[str, Any] | None:
    by_key = {step["step_key"]: step for step in steps}
    for step in steps:
        if step["status"] != "pending":
            continue
        deps = [by_key[key] for key in step["depends_on"]]
        if any(item["status"] in {"failed", "cancelled", "skipped", "uncertain", "blocked"} for item in deps):
            continue
        if all(item["status"] == "succeeded" for item in deps):
            return step
    return None


def _next_daily(moment: datetime, hour: int, minute: int, timezone: str) -> datetime:
    """Next UTC instant for a civil clock time.

    A spring-forward gap moves to the first valid minute after the gap.
    A fall-back fold uses the earlier offset, so the clock time fires once.
    """
    zone = ZoneInfo(timezone)
    local = moment.astimezone(zone)
    candidate = _civil_to_utc(local.year, local.month, local.day, hour, minute, timezone)
    if candidate <= moment:
        nxt = local + timedelta(days=1)
        candidate = _civil_to_utc(nxt.year, nxt.month, nxt.day, hour, minute, timezone)
    return candidate


def _civil_to_utc(year: int, month: int, day: int, hour: int, minute: int, timezone: str) -> datetime:
    zone = ZoneInfo(timezone)
    naive = datetime(year, month, day, hour, minute)

    def round_trip(fold: int) -> tuple[bool, datetime]:
        aware = naive.replace(tzinfo=zone, fold=fold)
        utc = aware.astimezone(UTC)
        back = utc.astimezone(zone)
        ok = (back.year, back.month, back.day, back.hour, back.minute) == (year, month, day, hour, minute)
        return ok, utc

    ok0, utc0 = round_trip(0)
    ok1, utc1 = round_trip(1)
    if ok0 and ok1 and utc0 != utc1:
        return utc0
    if ok0:
        return utc0
    if ok1:
        return utc1
    probe = naive
    for _ in range(180):
        probe += timedelta(minutes=1)
        utc = probe.replace(tzinfo=zone, fold=0).astimezone(UTC)
        back = utc.astimezone(zone)
        if (back.year, back.month, back.day, back.hour, back.minute) == (
            probe.year,
            probe.month,
            probe.day,
            probe.hour,
            probe.minute,
        ):
            return utc
    nxt = naive + timedelta(days=1)
    return _civil_to_utc(nxt.year, nxt.month, nxt.day, hour, minute, timezone)


def _mint_owner() -> str:
    return secrets.token_hex(16)


def _run_dict(row: Any, steps: list[Any]) -> dict[str, Any]:
    parsed_steps = []
    for step in steps:
        parsed_steps.append(
            {
                "step_key": step["step_key"],
                "position": step["position"],
                "action": step["action"],
                "status": step["status"],
                "attempts": step["attempts"],
                "max_attempts": step["max_attempts"],
                "timeout_seconds": step["timeout_seconds"],
                "depends_on": json.loads(step["depends_json"]),
                "spec": json.loads(step["spec_json"]),
                "result_text": step["result_text"],
                "error_code": step["error_code"],
                "error_message": step["error_message"],
                "plan_hash": step["plan_hash"],
                "plan_json": step["plan_json"],
            }
        )
    return {
        "id": row["id"],
        "workflow_id": row["workflow_id"],
        "status": row["status"],
        "owner_token": row["owner_token"],
        "control": row["control"],
        "trigger_kind": row["trigger_kind"],
        "trigger_ref": row["trigger_ref"],
        "depth": row["depth"],
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "error_code": row["error_code"],
        "error_message": row["error_message"],
        "steps": parsed_steps,
    }


def _schedule_dict(row: Any, workflow_name: str) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "workflow": workflow_name,
        "workflow_id": row["workflow_id"],
        "enabled": bool(row["enabled"]),
        "timezone": row["timezone"],
        "hour": row["hour"],
        "minute": row["minute"],
        "missed": row["missed"],
        "grace_seconds": row["grace_seconds"],
        "next_fire_at": row["next_fire_at"],
    }
