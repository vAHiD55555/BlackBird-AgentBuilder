"""Portable durable state: sqlite3 file with an append-only, hash-chained audit log.

Same pattern as Guardian: sqlite triggers refuse UPDATE and DELETE on the audit
table, so the chain cannot be silently rewritten by the application.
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

                CREATE TABLE IF NOT EXISTS intents (
                    id              TEXT PRIMARY KEY,
                    ts              REAL NOT NULL,
                    actor           TEXT NOT NULL,
                    idempotency_key TEXT UNIQUE,
                    action          TEXT NOT NULL,
                    payload         TEXT NOT NULL,
                    decision        TEXT NOT NULL,
                    detail_fa       TEXT NOT NULL,
                    core_http       INTEGER,
                    core_body       TEXT NOT NULL,
                    order_id        TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS conversations (
                    msg_id      INTEGER PRIMARY KEY AUTOINCREMENT,
                    id          TEXT NOT NULL,
                    ts          REAL NOT NULL,
                    actor       TEXT NOT NULL,
                    role        TEXT NOT NULL,
                    content     TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS conversations_id_ts ON conversations (id, ts);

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
        except sqlite3.Error as exc:
            raise AuditUnavailable(f"audit write failed: {exc}") from exc

    def audit_tail(self, limit: int = 20) -> list[dict]:
        limit = max(1, min(int(limit), 200))
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM audit ORDER BY seq DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def verify_audit(self) -> tuple[bool, str]:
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

    # ------------------------------------------------------------ intents
    def get_intent_by_key(self, key: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM intents WHERE idempotency_key = ?", (key,)
            ).fetchone()
        return self._row_to_intent(row) if row else None

    def get_intent(self, intent_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM intents WHERE id = ?", (intent_id,)
            ).fetchone()
        return self._row_to_intent(row) if row else None

    @staticmethod
    def _row_to_intent(row: sqlite3.Row) -> dict:
        out = dict(row)
        out["payload"] = json.loads(out["payload"])
        out["core_body"] = json.loads(out["core_body"])
        return out

    def record_intent(
        self,
        *,
        actor: str,
        idempotency_key: str,
        action: str,
        payload: dict,
        decision: str,
        detail_fa: str,
        core_http: int | None = None,
        core_body: dict | None = None,
        order_id: str = "",
        intent_id: str | None = None,
    ) -> dict:
        intent_id = intent_id or uuid.uuid4().hex
        ts = time.time()
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO intents (id, ts, actor, idempotency_key, action, payload,"
                " decision, detail_fa, core_http, core_body, order_id)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (intent_id, ts, actor, idempotency_key, action,
                 json.dumps(payload, ensure_ascii=False, sort_keys=True),
                 decision, detail_fa, core_http,
                 json.dumps(core_body or {}, ensure_ascii=False, sort_keys=True),
                 order_id),
            )
        return self.get_intent(intent_id) or {}

    def list_intents(self, limit: int = 50, decision: str | None = None) -> list[dict]:
        limit = max(1, min(int(limit), 200))
        query = "SELECT * FROM intents"
        args: tuple[Any, ...] = ()
        if decision:
            query += " WHERE decision = ?"
            args = (decision,)
        query += " ORDER BY ts DESC LIMIT ?"
        args = args + (limit,)
        with self._lock:
            rows = self._conn.execute(query, args).fetchall()
        return [self._row_to_intent(r) for r in rows]

    # ------------------------------------------------------ conversations
    def add_message(self, conversation_id: str, actor: str, role: str, content: str) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO conversations (id, ts, actor, role, content) VALUES (?,?,?,?,?)",
                (conversation_id, time.time(), actor, role, content),
            )

    def conversation(self, conversation_id: str, limit: int = 20) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM conversations WHERE id = ? ORDER BY ts DESC LIMIT ?",
                (conversation_id, max(1, min(int(limit), 100))),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]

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
