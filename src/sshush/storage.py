"""Inventory SQLite. Separate from the jobs database."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC
from pathlib import Path
from typing import Any

from sshush.errors import SSHushError, ValidationError
from sshush.fsutil import PrivateConnection
from sshush.ids import new_id, require_id
from sshush.validate import (
    display_name,
    family_preference,
    host_token,
    optional_interface,
    origin,
    username,
)
from sshush.validate import (
    port as parse_port,
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS devices (
  id TEXT PRIMARY KEY,
  display_name TEXT NOT NULL,
  origin TEXT NOT NULL,
  ssh_username TEXT NOT NULL,
  notes TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS endpoints (
  id TEXT PRIMARY KEY,
  device_id TEXT NOT NULL,
  host TEXT NOT NULL,
  port INTEGER NOT NULL,
  family_preference TEXT NOT NULL,
  interface_preference TEXT NOT NULL DEFAULT '',
  pinned_address TEXT,
  address_status TEXT NOT NULL DEFAULT 'unpinned',
  hostkey_status TEXT NOT NULL DEFAULT 'untrusted',
  FOREIGN KEY(device_id) REFERENCES devices(id)
);
CREATE TABLE IF NOT EXISTS identities (
  device_id TEXT PRIMARY KEY,
  public_key TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  approval_id TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS identity_addresses (
  endpoint_id TEXT PRIMARY KEY,
  device_id TEXT NOT NULL,
  address TEXT NOT NULL,
  port INTEGER NOT NULL,
  approval_id TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS user_keys (
  id TEXT PRIMARY KEY,
  purpose TEXT NOT NULL,
  private_path TEXT NOT NULL UNIQUE,
  public_text TEXT NOT NULL,
  fingerprint TEXT NOT NULL,
  comment TEXT NOT NULL,
  has_passphrase INTEGER NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS grants (
  id TEXT PRIMARY KEY,
  src_device_id TEXT NOT NULL,
  dst_device_id TEXT NOT NULL,
  user_key_id TEXT NOT NULL,
  status TEXT NOT NULL,
  approval_id TEXT,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS links (
  src_device_id TEXT NOT NULL,
  dst_device_id TEXT NOT NULL,
  status TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '',
  checked_at TEXT,
  PRIMARY KEY (src_device_id, dst_device_id)
);
CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY,
  payload_hash TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  preview_text TEXT NOT NULL,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  consumed INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS schema_meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS metric_samples (
  id TEXT PRIMARY KEY,
  device_id TEXT NOT NULL,
  collected_at TEXT NOT NULL,
  source TEXT NOT NULL,
  freshness TEXT NOT NULL,
  payload_json TEXT NOT NULL
);
"""

SCHEMA_VERSION = "2"


def connect(path: Path) -> PrivateConnection:
    return PrivateConnection(path)


def sqlite_backup(source: Path, dest: Path) -> None:
    """Consistent snapshot via SQLite's backup API. A locked database refuses the upgrade."""
    import sqlite3

    if source.is_symlink():
        raise SSHushError("symlink_refused", "refusing to back up a symlink database")
    if dest.exists() or dest.is_symlink():
        raise SSHushError("backup_exists", "a backup already exists")
    # 1.1.4: the backup holds the same rows as the database, so it gets the same 0600 mode. The file is created
    # empty with O_EXCL (never through a symlink, never readable by others) before SQLite opens it.
    import os

    try:
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    except FileExistsError as exc:
        raise SSHushError("backup_exists", "a backup already exists") from exc
    os.close(fd)
    os.chmod(dest, 0o600)
    src = sqlite3.connect(source)
    dst = sqlite3.connect(dest)
    try:
        src.execute("PRAGMA busy_timeout=300")
        src.backup(dst)
        check = dst.execute("PRAGMA integrity_check").fetchone()
        if check is None or check[0] != "ok":
            raise SSHushError("backup_locked", "the database backup failed its integrity check")
    except sqlite3.Error as exc:
        raise SSHushError("backup_locked", "refusing to upgrade a database that cannot be backed up") from exc
    finally:
        dst.close()
        src.close()


def init_db(path: Path) -> None:
    legacy = False
    if path.exists() and not path.is_symlink() and path.stat().st_size > 0:
        with connect(path) as conn:
            names = {str(row[0]) for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            legacy = "devices" in names and "schema_meta" not in names
        if legacy:
            stamp = _now().replace(":", "")
            backup = path.with_name(path.name + f".bak-0.1.2-{stamp}")
            sqlite_backup(path, backup)
    with connect(path) as conn:
        conn.executescript(_SCHEMA)
        row = conn.execute("SELECT value FROM schema_meta WHERE key='version'").fetchone()
        if row is None or str(row["value"]) != SCHEMA_VERSION:
            conn.execute(
                "INSERT INTO schema_meta (key, value) VALUES ('version', ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (SCHEMA_VERSION,),
            )


@contextmanager
def transaction(path: Path) -> Iterator[PrivateConnection]:
    conn = connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise
    finally:
        conn.close()


def _now() -> str:
    from datetime import datetime

    return datetime.now(UTC).isoformat()


class Inventory:
    def __init__(self, path: Path) -> None:
        self.path = path
        init_db(path)

    def add_device(
        self,
        *,
        display: str,
        origin_value: str,
        user: str,
        endpoints: list[dict[str, Any]],
        notes: str = "",
        dry_run: bool = False,
    ) -> dict[str, Any]:
        name = display_name(display)
        kind = origin(origin_value)
        account = username(user)
        parsed_eps = [_endpoint_fields(item) for item in endpoints]
        if not parsed_eps:
            raise ValidationError("a device needs at least one endpoint")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in notes):
            raise ValidationError("notes contain control characters")
        if len(notes) > 500:
            raise ValidationError("notes are too long")
        record = {
            "id": new_id("dev"),
            "display_name": name,
            "origin": kind,
            "ssh_username": account,
            "notes": notes,
            "endpoints": parsed_eps,
            "dry_run": dry_run,
        }
        if dry_run:
            return record
        now = _now()
        with transaction(self.path) as conn:
            if kind == "local":
                row = conn.execute("SELECT id FROM devices WHERE origin='local'").fetchone()
                if row is not None:
                    raise ValidationError("only one device can be marked as this machine")
            conn.execute(
                "INSERT INTO devices (id, display_name, origin, ssh_username, notes, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                (record["id"], name, kind, account, notes, now, now),
            )
            for item in parsed_eps:
                ep_id = new_id("ep")
                item["id"] = ep_id
                conn.execute(
                    """INSERT INTO endpoints
                    (id, device_id, host, port, family_preference, interface_preference, pinned_address, address_status, hostkey_status)
                    VALUES (?,?,?,?,?,?,NULL,'unpinned','untrusted')""",
                    (
                        ep_id,
                        record["id"],
                        item["host"],
                        item["port"],
                        item["family_preference"],
                        item["interface_preference"],
                    ),
                )
        return self.get_device(str(record["id"]))

    def replace_device(
        self,
        device_id: str,
        *,
        display: str,
        user: str,
        endpoints: list[dict[str, Any]],
        notes: str = "",
    ) -> dict[str, Any]:
        require_id("dev", device_id)
        current = self.get_device(device_id)
        name = display_name(display)
        account = username(user)
        parsed_eps = [_endpoint_fields(item) for item in endpoints]
        if not parsed_eps:
            raise ValidationError("a device needs at least one endpoint")
        now = _now()
        with transaction(self.path) as conn:
            conn.execute(
                "UPDATE devices SET display_name=?, ssh_username=?, notes=?, updated_at=? WHERE id=?",
                (name, account, notes, now, device_id),
            )
            old_ids = {item["id"] for item in current["endpoints"]}
            new_ids: set[str] = set()
            for item in parsed_eps:
                ep_id = item.get("id") or ""
                if ep_id:
                    require_id("ep", ep_id)
                    if ep_id not in old_ids:
                        raise ValidationError("endpoint does not belong to this device")
                    new_ids.add(ep_id)
                    conn.execute(
                        """UPDATE endpoints SET host=?, port=?, family_preference=?, interface_preference=?,
                           pinned_address=NULL, address_status='unpinned', hostkey_status='untrusted' WHERE id=? AND device_id=?""",
                        (
                            item["host"],
                            item["port"],
                            item["family_preference"],
                            item["interface_preference"],
                            ep_id,
                            device_id,
                        ),
                    )
                    conn.execute("DELETE FROM identity_addresses WHERE endpoint_id=?", (ep_id,))
                else:
                    ep_id = new_id("ep")
                    new_ids.add(ep_id)
                    conn.execute(
                        """INSERT INTO endpoints
                        (id, device_id, host, port, family_preference, interface_preference, pinned_address, address_status, hostkey_status)
                        VALUES (?,?,?,?,?,?,NULL,'unpinned','untrusted')""",
                        (
                            ep_id,
                            device_id,
                            item["host"],
                            item["port"],
                            item["family_preference"],
                            item["interface_preference"],
                        ),
                    )
            for stale in old_ids - new_ids:
                conn.execute("DELETE FROM identity_addresses WHERE endpoint_id=?", (stale,))
                conn.execute("DELETE FROM endpoints WHERE id=?", (stale,))
            remaining = conn.execute(
                "SELECT COUNT(*) AS n FROM identity_addresses WHERE device_id=?", (device_id,)
            ).fetchone()
            if remaining is not None and int(remaining["n"]) == 0:
                conn.execute("DELETE FROM identities WHERE device_id=?", (device_id,))
        return self.get_device(device_id)

    def remove_device(self, device_id: str, confirm_name: str) -> None:
        require_id("dev", device_id)
        device = self.get_device(device_id)
        if confirm_name != device["display_name"]:
            raise ValidationError("confirmation name does not match the device")
        with transaction(self.path) as conn:
            conn.execute("DELETE FROM identity_addresses WHERE device_id=?", (device_id,))
            conn.execute("DELETE FROM identities WHERE device_id=?", (device_id,))
            conn.execute("DELETE FROM endpoints WHERE device_id=?", (device_id,))
            conn.execute("DELETE FROM links WHERE src_device_id=? OR dst_device_id=?", (device_id, device_id))
            conn.execute(
                "DELETE FROM grants WHERE src_device_id=? OR dst_device_id=?", (device_id, device_id)
            )
            conn.execute("DELETE FROM devices WHERE id=?", (device_id,))

    def list_devices(self) -> list[dict[str, Any]]:
        with connect(self.path) as conn:
            rows = conn.execute("SELECT id FROM devices ORDER BY display_name").fetchall()
        return [self.get_device(str(row["id"])) for row in rows]

    def get_device(self, device_id: str) -> dict[str, Any]:
        require_id("dev", device_id)
        with connect(self.path) as conn:
            row = conn.execute("SELECT * FROM devices WHERE id=?", (device_id,)).fetchone()
            if row is None:
                raise SSHushError("not_found", "device not found")
            eps = conn.execute(
                "SELECT * FROM endpoints WHERE device_id=? ORDER BY host, port", (device_id,)
            ).fetchall()
            identity = conn.execute("SELECT * FROM identities WHERE device_id=?", (device_id,)).fetchone()
            addresses = conn.execute(
                "SELECT * FROM identity_addresses WHERE device_id=?", (device_id,)
            ).fetchall()
        return {
            "id": row["id"],
            "display_name": row["display_name"],
            "origin": row["origin"],
            "ssh_username": row["ssh_username"],
            "notes": row["notes"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "endpoints": [dict(item) for item in eps],
            "identity": dict(identity) if identity else None,
            "identity_addresses": [dict(item) for item in addresses],
        }

    def set_address_pin(self, endpoint_id: str, address: str | None, status: str) -> None:
        require_id("ep", endpoint_id)
        if status not in {"unpinned", "address_pinned", "rejected"}:
            raise ValidationError("invalid address status")
        with transaction(self.path) as conn:
            cur = conn.execute(
                "UPDATE endpoints SET pinned_address=?, address_status=? WHERE id=?",
                (address, status, endpoint_id),
            )
            if cur.rowcount != 1:
                raise SSHushError("not_found", "endpoint not found")

    def set_hostkey_status(self, endpoint_id: str, status: str) -> None:
        require_id("ep", endpoint_id)
        if status not in {"untrusted", "hostkey_pinned", "rejected"}:
            raise ValidationError("invalid host key status")
        with transaction(self.path) as conn:
            conn.execute("UPDATE endpoints SET hostkey_status=? WHERE id=?", (status, endpoint_id))

    def write_identity(
        self,
        *,
        device_id: str,
        endpoint_id: str,
        address: str,
        port: int,
        public_key: str,
        fingerprint: str,
        approval_id: str,
    ) -> None:
        require_id("dev", device_id)
        require_id("ep", endpoint_id)
        now = _now()
        with transaction(self.path) as conn:
            existing = conn.execute(
                "SELECT fingerprint, public_key FROM identities WHERE device_id=?", (device_id,)
            ).fetchone()
            if existing is not None and existing["fingerprint"] != fingerprint:
                raise SSHushError("host_key_changed", "refusing to replace a pinned host key")
            if existing is None:
                conn.execute(
                    "INSERT INTO identities (device_id, public_key, fingerprint, approval_id, created_at) VALUES (?,?,?,?,?)",
                    (device_id, public_key, fingerprint, approval_id, now),
                )
            conn.execute(
                """INSERT INTO identity_addresses (endpoint_id, device_id, address, port, approval_id)
                   VALUES (?,?,?,?,?)
                   ON CONFLICT(endpoint_id) DO UPDATE SET address=excluded.address, port=excluded.port, approval_id=excluded.approval_id""",
                (endpoint_id, device_id, address, port, approval_id),
            )
            conn.execute(
                "UPDATE endpoints SET hostkey_status='hostkey_pinned', pinned_address=?, address_status='address_pinned' WHERE id=?",
                (address, endpoint_id),
            )

    def add_user_key(self, record: dict[str, Any]) -> None:
        now = _now()
        with transaction(self.path) as conn:
            conn.execute(
                """INSERT INTO user_keys
                (id, purpose, private_path, public_text, fingerprint, comment, has_passphrase, created_at)
                VALUES (?,?,?,?,?,?,?,?)""",
                (
                    record["id"],
                    record["purpose"],
                    record["private_path"],
                    record["public_text"],
                    record["fingerprint"],
                    record["comment"],
                    1 if record["has_passphrase"] else 0,
                    now,
                ),
            )

    def list_user_keys(self) -> list[dict[str, Any]]:
        with connect(self.path) as conn:
            rows = conn.execute("SELECT * FROM user_keys ORDER BY created_at").fetchall()
        return [dict(row) for row in rows]

    def get_user_key(self, key_id: str) -> dict[str, Any]:
        require_id("key", key_id)
        with connect(self.path) as conn:
            row = conn.execute("SELECT * FROM user_keys WHERE id=?", (key_id,)).fetchone()
        if row is None:
            raise SSHushError("not_found", "key not found")
        return dict(row)

    def upsert_link(self, src: str, dst: str, status: str, detail: str) -> None:
        if status not in {"untested", "verified", "failed", "offline"}:
            raise ValidationError("invalid link status")
        now = _now()
        with transaction(self.path) as conn:
            conn.execute(
                """INSERT INTO links (src_device_id, dst_device_id, status, detail, checked_at)
                   VALUES (?,?,?,?,?)
                   ON CONFLICT(src_device_id, dst_device_id) DO UPDATE SET
                     status=excluded.status, detail=excluded.detail, checked_at=excluded.checked_at""",
                (src, dst, status, detail[:500], now),
            )

    def list_links(self) -> list[dict[str, Any]]:
        with connect(self.path) as conn:
            rows = conn.execute("SELECT * FROM links ORDER BY src_device_id, dst_device_id").fetchall()
        return [dict(row) for row in rows]

    def add_grant(self, src: str, dst: str, key_id: str, status: str, approval_id: str | None) -> str:
        grant_id = new_id("grant")
        now = _now()
        with transaction(self.path) as conn:
            conn.execute(
                """INSERT INTO grants (id, src_device_id, dst_device_id, user_key_id, status, approval_id, updated_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (grant_id, src, dst, key_id, status, approval_id, now),
            )
        return grant_id

    def set_grant_status(self, grant_id: str, status: str) -> None:
        now = _now()
        with transaction(self.path) as conn:
            conn.execute("UPDATE grants SET status=?, updated_at=? WHERE id=?", (status, now, grant_id))

    def list_grants(self) -> list[dict[str, Any]]:
        with connect(self.path) as conn:
            rows = conn.execute("SELECT * FROM grants ORDER BY updated_at").fetchall()
        return [dict(row) for row in rows]

    def add_metric(self, device_id: str, source: str, freshness: str, payload: dict[str, Any]) -> str:
        import json

        require_id("dev", device_id)
        if source not in {"measured", "illustrative", "unknown"}:
            raise ValidationError("invalid metric source")
        if freshness not in {"fresh", "stale", "offline", "permission", "unknown", "illustrative", "cancelled"}:
            raise ValidationError("invalid metric freshness")
        sample_id = new_id("met")
        with transaction(self.path) as conn:
            conn.execute(
                """INSERT INTO metric_samples
                   (id, device_id, collected_at, source, freshness, payload_json)
                   VALUES (?,?,?,?,?,?)""",
                (sample_id, device_id, _now(), source, freshness, json.dumps(payload, sort_keys=True)),
            )
        return sample_id

    def latest_metric(self, device_id: str) -> dict[str, Any] | None:
        import json

        require_id("dev", device_id)
        with connect(self.path) as conn:
            row = conn.execute(
                """SELECT * FROM metric_samples WHERE device_id=?
                   ORDER BY collected_at DESC LIMIT 1""",
                (device_id,),
            ).fetchone()
        if row is None:
            return None
        data = dict(row)
        data["payload"] = json.loads(str(data.pop("payload_json")))
        try:
            from datetime import datetime

            taken = datetime.fromisoformat(str(data["collected_at"]))
            data["age_seconds"] = max(0, int((datetime.now(UTC) - taken).total_seconds()))
        except ValueError:
            data["age_seconds"] = None
        if data["freshness"] == "fresh" and isinstance(data["age_seconds"], int) and data["age_seconds"] > 120:
            data["freshness"] = "stale"
        return data


def _endpoint_fields(item: dict[str, Any]) -> dict[str, Any]:
    host = host_token(str(item.get("host", "")))
    return {
        "id": item.get("id") or "",
        "host": host,
        "port": parse_port(item.get("port", 22)),
        "family_preference": family_preference(str(item.get("family_preference", "any"))),
        "interface_preference": optional_interface(str(item.get("interface_preference", ""))),
    }
