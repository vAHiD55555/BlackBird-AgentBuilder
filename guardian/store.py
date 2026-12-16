"""Portable durable state: sqlite3 file with an append-only, hash-chained audit log.

Why sqlite3: it is in the Python standard library, it is a single portable file,
it can be exported to JSONL, and it needs no external database provider.

The audit table is protected by SQLite triggers: UPDATE and DELETE are refused
at the database level, so the hash chain cannot be silently rewritten by the app.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from .contracts import AuditUnavailable

GENESIS = "0" * 64


class Store:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._migrate()

    # ------------------------------------------------------------ schema
    def _migrate(self) -> None:
        with self._lock, self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS audit (
                    seq         INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts          REAL NOT NULL,
                    actor       TEXT NOT NULL,
                    role        TEXT NOT NULL,
                    action      TEXT NOT NULL,
                    target      TEXT NOT NULL,
                    status      TEXT NOT NULL,
                    details     TEXT NOT NULL,
                    prev_hash   TEXT NOT NULL,
                    hash        TEXT NOT NULL
                );
                CREATE TRIGGER IF NOT EXISTS audit_no_update
                    BEFORE UPDATE ON audit
                    BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
                CREATE TRIGGER IF NOT EXISTS audit_no_delete
                    BEFORE DELETE ON audit
                    BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;

                CREATE TABLE IF NOT EXISTS approvals (
                    id           TEXT PRIMARY KEY,
                    kind         TEXT NOT NULL,
                    payload      TEXT NOT NULL,
                    requested_by TEXT NOT NULL,
                    requested_at REAL NOT NULL,
                    status       TEXT NOT NULL,
                    decided_by   TEXT,
                    decided_at   REAL,
                    decision_note TEXT
                );

                CREATE TABLE IF NOT EXISTS idempotency (
                    key        TEXT PRIMARY KEY,
                    value      TEXT NOT NULL,
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scripts (
                    script_id  TEXT NOT NULL,
                    version    INTEGER NOT NULL,
                    name       TEXT NOT NULL,
                    purpose    TEXT NOT NULL,
                    code       TEXT NOT NULL,
                    sha256     TEXT NOT NULL,
                    state      TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    approved_by TEXT,
                    approved_at REAL,
                    static_check TEXT NOT NULL,
                    PRIMARY KEY (script_id, version)
                );

                CREATE TABLE IF NOT EXISTS kv (
                    key   TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------- audit
    @staticmethod
    def _hash_row(row: dict) -> str:
        payload = {k: row[k] for k in (
            "seq", "ts", "actor", "role", "action", "target", "status", "details", "prev_hash"
        )}
        blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()

    def append(
        self,
        actor: str,
        role: str,
        action: str,
        target: str,
        status: str,
        details: dict | None = None,
    ) -> int:
        details_json = json.dumps(details or {}, ensure_ascii=False, sort_keys=True)
        try:
            with self._lock, self._conn:
                cur = self._conn.execute(
                    "SELECT seq, hash FROM audit ORDER BY seq DESC LIMIT 1"
                ).fetchone()
                prev_hash = cur["hash"] if cur else GENESIS
                next_seq = (cur["seq"] + 1) if cur else 1
                ts = time.time()
                row = {
                    "seq": next_seq,
                    "ts": ts,
                    "actor": actor,
                    "role": role,
                    "action": action,
                    "target": target,
                    "status": status,
                    "details": details_json,
                    "prev_hash": prev_hash,
                }
                digest = self._hash_row(row)
                self._conn.execute(
                    "INSERT INTO audit (seq, ts, actor, role, action, target, status,"
                    " details, prev_hash, hash) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (next_seq, ts, actor, role, action, target, status,
                     details_json, prev_hash, digest),
                )
                return next_seq
        except sqlite3.Error as exc:  # storage unavailable -> caller must fail closed
            raise AuditUnavailable(f"audit write failed: {exc}") from exc

    def audit_tail(self, limit: int = 20) -> list[dict]:
        limit = max(1, min(int(limit), 200))
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM audit ORDER BY seq DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def verify_audit(self) -> tuple[bool, str]:
        """Recompute the whole chain. Returns (ok, message)."""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM audit ORDER BY seq ASC").fetchall()
        prev = GENESIS
        expected_seq = 1
        for r in rows:
            row = dict(r)
            if row["seq"] != expected_seq:
                return False, f"sequence gap at {row['seq']}"
            if row["prev_hash"] != prev:
                return False, f"broken chain link at seq {row['seq']}"
            if self._hash_row(row) != row["hash"]:
                return False, f"hash mismatch at seq {row['seq']}"
            prev = row["hash"]
            expected_seq += 1
        return True, f"{len(rows)} audit records verified"

    def export_audit_jsonl(self, out_path: Path) -> int:
        rows = self.audit_tail(limit=200)
        if len(rows) < self._audit_count():
            with self._lock:
                rows = [dict(r) for r in self._conn.execute(
                    "SELECT * FROM audit ORDER BY seq ASC").fetchall()]
        else:
            rows = list(reversed(rows))
        Path(out_path).write_text(
            "\n".join(json.dumps(r, ensure_ascii=False, sort_keys=True) for r in rows) + "\n",
            encoding="utf-8",
        )
        return len(rows)

    def _audit_count(self) -> int:
        with self._lock:
            return int(self._conn.execute("SELECT COUNT(*) AS c FROM audit").fetchone()["c"])

    # --------------------------------------------------------- idempotency
    def remember(self, key: str, value: dict) -> dict:
        """Return the stored value for key, storing the new one on first use."""
        blob = json.dumps(value, ensure_ascii=False, sort_keys=True)
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT value FROM idempotency WHERE key = ?", (key,)
            ).fetchone()
            if row:
                return json.loads(row["value"])
            self._conn.execute(
                "INSERT INTO idempotency (key, value, created_at) VALUES (?,?,?)",
                (key, blob, time.time()),
            )
        return dict(value)

    def claim(self, key: str) -> bool:
        """Atomically claim a one-shot key. True only the first time."""
        try:
            with self._lock, self._conn:
                self._conn.execute(
                    "INSERT INTO idempotency (key, value, created_at) VALUES (?,?,?)",
                    (key, json.dumps({"claimed": True}), time.time()),
                )
            return True
        except sqlite3.IntegrityError:
            return False

    # ----------------------------------------------------------- approvals
    def create_approval(self, kind: str, payload: dict, requested_by: str) -> str:
        approval_id = uuid.uuid4().hex
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO approvals (id, kind, payload, requested_by, requested_at,"
                " status) VALUES (?,?,?,?,?,?)",
                (approval_id, kind,
                 json.dumps(payload, ensure_ascii=False, sort_keys=True),
                 requested_by, time.time(), "PENDING"),
            )
        return approval_id

    def get_approval(self, approval_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM approvals WHERE id = ?", (approval_id,)
            ).fetchone()
        if not row:
            return None
        out = dict(row)
        out["payload"] = json.loads(out["payload"])
        return out

    def list_approvals(self, status: str | None = "PENDING", limit: int = 50) -> list[dict]:
        limit = max(1, min(int(limit), 200))
        query = "SELECT * FROM approvals"
        args: tuple[Any, ...] = ()
        if status:
            query += " WHERE status = ?"
            args = (status,)
        query += " ORDER BY requested_at DESC LIMIT ?"
        args = args + (limit,)
        with self._lock:
            rows = self._conn.execute(query, args).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["payload"] = json.loads(item["payload"])
            out.append(item)
        return out

    def decide_approval(
        self, approval_id: str, decision: str, decided_by: str, note: str = ""
    ) -> bool:
        if decision not in ("APPROVED", "REJECTED"):
            raise ValueError("decision must be APPROVED or REJECTED")
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE approvals SET status = ?, decided_by = ?, decided_at = ?,"
                " decision_note = ? WHERE id = ? AND status = 'PENDING'",
                (decision, decided_by, time.time(), note, approval_id),
            )
            return cur.rowcount == 1

    # -------------------------------------------------------------- scripts
    def add_script_version(
        self,
        script_id: str,
        name: str,
        purpose: str,
        code: str,
        sha256: str,
        created_by: str,
        static_check: dict,
    ) -> int:
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT MAX(version) AS v FROM scripts WHERE script_id = ?", (script_id,)
            ).fetchone()
            version = int(row["v"] or 0) + 1
            self._conn.execute(
                "INSERT INTO scripts (script_id, version, name, purpose, code, sha256,"
                " state, created_by, created_at, static_check) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (script_id, version, name, purpose, code, sha256, "AWAITING_ADMIN_APPROVAL",
                 created_by, time.time(),
                 json.dumps(static_check, ensure_ascii=False, sort_keys=True)),
            )
            return version

    def scripts(self, limit: int = 50) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM scripts ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def script_version(self, script_id: str, version: int) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM scripts WHERE script_id = ? AND version = ?",
                (script_id, version),
            ).fetchone()
        return dict(row) if row else None

    def approve_script(self, script_id: str, version: int, approved_by: str) -> bool:
        with self._lock, self._conn:
            cur = self._conn.execute(
                "UPDATE scripts SET state = 'APPROVED_IMMUTABLE', approved_by = ?,"
                " approved_at = ? WHERE script_id = ? AND version = ?"
                " AND state = 'AWAITING_ADMIN_APPROVAL'",
                (approved_by, time.time(), script_id, version),
            )
            return cur.rowcount == 1

    # ------------------------------------------------------------- kv/state
    def set_value(self, key: str, value: dict) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key)"
                " DO UPDATE SET value = excluded.value",
                (key, json.dumps(value, ensure_ascii=False, sort_keys=True)),
            )

    def get_value(self, key: str, default: dict | None = None) -> dict:
        with self._lock:
            row = self._conn.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else dict(default or {})


class StoreAuditLog:
    """Adapter that satisfies contracts.AuditLog on top of Store."""

    def __init__(self, store: Store) -> None:
        self._store = store

    def append(self, actor: str, role: str, action: str, target: str,
               status: str, details: dict | None = None) -> int:
        return self._store.append(actor, role, action, target, status, details)
