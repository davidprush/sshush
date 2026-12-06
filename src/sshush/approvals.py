"""Preview-bound approvals. A changed payload cannot reuse an approval."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from sshush.canon import payload_hash
from sshush.errors import ApprovalError
from sshush.ids import new_id
from sshush.storage import connect

_TTL = timedelta(minutes=15)


def _now() -> datetime:
    return datetime.now(UTC)


def expected_confirmation(payload: dict[str, Any]) -> str:
    action = payload.get("action")
    if action == "ssh.enroll":
        return str(payload["fingerprint"])
    if action == "ssh.connect_check":
        parts = [f"{item['address']}:{item['port']}" for item in payload["checks"]]
        return "APPROVE " + ",".join(parts)
    if action in {"authkeys.remote", "authkeys.local"}:
        return "APPROVE " + str(payload["fingerprint"])
    if action == "dns.pin":
        return "APPROVE " + str(payload["pinned"])
    if action == "ssh.fetch_pubkey":
        return "APPROVE " + str(payload["fingerprint"])
    if action == "policy.enable":
        return f"APPROVE {payload['interface']} {payload['cidr']}"
    if action == "sync.apply":
        return "APPROVE SYNC " + str(payload["itemize_sha256"])[:16]
    if action == "sync.batch":
        return "APPROVE BATCH " + str(payload["batch_sha256"])[:16]
    if action == "brew.inventory":
        return "APPROVE BREW " + str(payload["device_id"])
    if action == "brew.compare":
        return "APPROVE BREW " + str(payload["left_device_id"]) + "," + str(payload["right_device_id"])
    if action == "hostcfg.read":
        return "APPROVE HOST " + str(payload["device_id"])
    if action == "hostcfg.transfer":
        return "APPROVE FILE " + str(payload["basename"])
    if action == "metrics.collect":
        return "APPROVE METRICS " + str(payload["device_id"])
    if action == "metrics.fleet":
        return "APPROVE FLEET " + str(payload["fleet_sha256"])[:16]
    if action in _MESH_FORMS:
        return _MESH_FORMS[action](payload)
    raise ApprovalError("this action has no confirmation form")


def _short(value: object, size: int = 12) -> str:
    return str(value)[:size]


# SSHush 0.6 actions. Each form names what changes and binds a short digest of
# the exact payload, so a changed plan cannot reuse an earlier confirmation.
_MESH_FORMS = {
    "change.apply": lambda p: "APPROVE CHANGE " + _short(p["plan_sha256"]),
    "change.undo": lambda p: "APPROVE UNDO " + str(p["change_id"]),
    "mesh.seed": lambda p: "APPROVE SEED " + _short(p["plan_sha256"]),
    "mesh.unseed": lambda p: "APPROVE UNSEED " + _short(p["plan_sha256"]),
    "mesh.pin": lambda p: "APPROVE PIN " + _short(p["plan_sha256"]),
    "mesh.matrix": lambda p: "APPROVE MATRIX " + _short(p["plan_sha256"]),
    "authkeys.block": lambda p: f"APPROVE KEYS {p['dst_name']} {_short(p['plan_sha256'])}",
    "shellenv.read": lambda p: "APPROVE SHELLENV " + str(p["dst_name"]),
    "sync.revert": lambda p: "APPROVE REVERT " + str(p["run_id"]),
    "task.install": lambda p: "APPROVE TASK " + str(p["task_id"]),
    "task.uninstall": lambda p: "APPROVE REMOVE TASK " + str(p["task_id"]),
    "task.run_now": lambda p: "APPROVE RUN TASK " + str(p["task_id"]),
    "key.create": lambda p: "APPROVE NEW KEYS " + ",".join(p["purposes"]),
    "key.retire": lambda p: "APPROVE RETIRE " + str(p["fingerprint"]),
    "key.copy_public": lambda p: "APPROVE COPY PUBLIC " + str(p["fingerprint"]),
    "ops.act": lambda p: f"APPROVE OPS-ACT {p['dst_name']} " + _short(p["plan_sha256"], 16),
    "key.rekey": lambda p: "APPROVE REKEY " + str(p["purpose"]),
    "key.rekey_undo": lambda p: "APPROVE UNDO REKEY " + str(p["rekey_id"]),
    "github.add": lambda p: "APPROVE GITHUB ADD " + str(p["fingerprint"]),
    "github.delete": lambda p: "APPROVE GITHUB DELETE " + str(p["fingerprint"]),
}


def assert_confirmation(payload: dict[str, Any], typed: str) -> None:
    expected = expected_confirmation(payload)
    if typed != expected:
        raise ApprovalError("typed confirmation does not match the preview")


def create_approval(db: Path, payload: dict[str, Any], preview_text: str, typed: str) -> dict[str, Any]:
    assert_confirmation(payload, typed)
    digest = payload_hash(payload)
    approval_id = new_id("appr")
    created = _now()
    expires = created + _TTL
    with connect(db) as conn:
        conn.execute(
            """INSERT INTO approvals (id, payload_hash, payload_json, preview_text, created_at, expires_at, consumed)
               VALUES (?,?,?,?,?,?,0)""",
            (
                approval_id,
                digest,
                json.dumps(payload, sort_keys=True),
                preview_text,
                created.isoformat(),
                expires.isoformat(),
            ),
        )
    return get_approval(db, approval_id)


def get_approval(db: Path, approval_id: str) -> dict[str, Any]:
    with connect(db) as conn:
        row = conn.execute("SELECT * FROM approvals WHERE id=?", (approval_id,)).fetchone()
    if row is None:
        raise ApprovalError("approval not found")
    return {
        "id": row["id"],
        "payload_hash": row["payload_hash"],
        "payload": json.loads(row["payload_json"]),
        "preview_text": row["preview_text"],
        "created_at": row["created_at"],
        "expires_at": row["expires_at"],
        "consumed": bool(row["consumed"]),
    }


def consume(db: Path, approval_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    digest = payload_hash(payload)
    now = _now().isoformat()
    with connect(db) as conn:
        conn.execute("BEGIN IMMEDIATE")
        try:
            cur = conn.execute(
                """UPDATE approvals SET consumed=1
                   WHERE id=? AND consumed=0 AND payload_hash=? AND expires_at > ?""",
                (approval_id, digest, now),
            )
            if cur.rowcount != 1:
                conn.execute("ROLLBACK")
                raise ApprovalError("approval is missing, expired, consumed, or does not match this payload")
            conn.execute("COMMIT")
        except ApprovalError:
            raise
        except Exception:
            conn.execute("ROLLBACK")
            raise
    return get_approval(db, approval_id)
