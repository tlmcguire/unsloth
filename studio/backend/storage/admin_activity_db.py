# SPDX-License-Identifier: AGPL-3.0-only
# Copyright 2026-present the Unsloth AI Inc. team. All rights reserved. See /studio/LICENSE.AGPL-3.0

"""Installation-wide store for the owner's activity view.

Kept beside auth.db rather than in any account's studio.db: it spans accounts, and one file makes
purging and retention straightforward. Policy decisions live in ``core.admin_activity``.
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Optional

from auth import storage as auth_storage
from storage import sqlite_gate

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS policy (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        value_json TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS activity (
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        account_id TEXT NOT NULL,
        started_at REAL NOT NULL,
        finished_at REAL NOT NULL,
        endpoint TEXT NOT NULL,
        method TEXT NOT NULL,
        model TEXT NOT NULL,
        status TEXT NOT NULL,
        via_api_key INTEGER NOT NULL,
        prompt_tokens INTEGER,
        completion_tokens INTEGER,
        total_tokens INTEGER,
        duration_ms INTEGER,
        error TEXT,
        event TEXT,
        reason TEXT,
        prompt TEXT,
        reply TEXT,
        prompt_truncated INTEGER NOT NULL DEFAULT 0,
        reply_truncated INTEGER NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS idx_activity_finished ON activity(finished_at)",
    "CREATE INDEX IF NOT EXISTS idx_activity_account ON activity(account_id, finished_at)",
    """CREATE TABLE IF NOT EXISTS sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        account_id TEXT NOT NULL,
        via_api_key INTEGER NOT NULL,
        started_at REAL NOT NULL,
        last_seen_at REAL NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_sessions_account ON sessions(account_id, via_api_key, last_seen_at)",
)

ACTIVITY_COLUMNS = (
    "id", "kind", "account_id", "started_at", "finished_at", "endpoint", "method", "model",
    "status", "via_api_key", "prompt_tokens", "completion_tokens", "total_tokens",
    "duration_ms", "error", "event", "reason", "prompt", "reply", "prompt_truncated",
    "reply_truncated",
)
# Listings never carry content; only the single-record read does.
_SUMMARY_COLUMNS = ", ".join(c for c in ACTIVITY_COLUMNS if c not in ("prompt", "reply"))


def db_path() -> Path:
    return auth_storage.DB_PATH.parent / "admin_activity.db"


def _connect() -> sqlite3.Connection:
    path = db_path()
    fresh = not path.exists()
    path.parent.mkdir(parents = True, exist_ok = True)
    conn = sqlite_gate.connect(str(path))
    conn.row_factory = sqlite3.Row
    # Purged prompts and replies must not linger in free pages.
    conn.execute("PRAGMA secure_delete = ON")
    if fresh:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    for statement in _SCHEMA:
        conn.execute(statement)
    return conn


def read_policy() -> Optional[dict]:
    if not db_path().is_file():
        return None
    with closing(_connect()) as conn:
        row = conn.execute("SELECT value_json FROM policy WHERE id = 1").fetchone()
    return json.loads(row["value_json"]) if row else None


def write_policy(value: dict) -> None:
    with closing(_connect()) as conn, conn:
        conn.execute(
            "INSERT OR REPLACE INTO policy (id, value_json) VALUES (1, ?)", (json.dumps(value),)
        )


def insert_activity(record: dict[str, Any]) -> None:
    placeholders = ", ".join("?" * len(ACTIVITY_COLUMNS))
    with closing(_connect()) as conn, conn:
        conn.execute(
            f"INSERT OR REPLACE INTO activity ({', '.join(ACTIVITY_COLUMNS)}) VALUES ({placeholders})",
            tuple(record.get(column) for column in ACTIVITY_COLUMNS),
        )


def touch_session(account_id: str, via_api_key: bool, now: float, gap_seconds: float) -> None:
    """Extend the account's open session, or start one after a quiet gap."""
    with closing(_connect()) as conn, conn:
        updated = conn.execute(
            "UPDATE sessions SET last_seen_at = ? WHERE id = ("
            "SELECT id FROM sessions WHERE account_id = ? AND via_api_key = ? AND last_seen_at >= ? "
            "ORDER BY last_seen_at DESC LIMIT 1)",
            (now, account_id, int(via_api_key), now - gap_seconds),
        ).rowcount
        if not updated:
            conn.execute(
                "INSERT INTO sessions (account_id, via_api_key, started_at, last_seen_at) "
                "VALUES (?, ?, ?, ?)",
                (account_id, int(via_api_key), now, now),
            )


def prune(*, metadata_before: float, content_before: float, max_records: int) -> None:
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM activity WHERE finished_at < ?", (metadata_before,))
        conn.execute("DELETE FROM sessions WHERE last_seen_at < ?", (metadata_before,))
        conn.execute(
            "UPDATE activity SET prompt = NULL, reply = NULL "
            "WHERE finished_at < ? AND (prompt IS NOT NULL OR reply IS NOT NULL)",
            (content_before,),
        )
        for table, order in (("activity", "finished_at"), ("sessions", "last_seen_at")):
            conn.execute(
                f"DELETE FROM {table} WHERE rowid IN "
                f"(SELECT rowid FROM {table} ORDER BY {order} DESC LIMIT -1 OFFSET ?)",
                (max_records,),
            )


def drop_content(*, prompts: bool, replies: bool) -> None:
    columns = [c for c, drop in (("prompt", prompts), ("reply", replies)) if drop]
    if columns and db_path().is_file():
        with closing(_connect()) as conn, conn:
            conn.execute(f"UPDATE activity SET {', '.join(f'{c} = NULL' for c in columns)}")


def narrow_content(*, errors_only: bool, max_chars: int) -> None:
    """Apply a tightened capture rule to content that is already stored."""
    if not db_path().is_file():
        return
    with closing(_connect()) as conn, conn:
        if errors_only:
            conn.execute("UPDATE activity SET prompt = NULL, reply = NULL WHERE status != 'error'")
        for column in ("prompt", "reply"):
            conn.execute(
                f"UPDATE activity SET {column} = substr({column}, 1, ?), {column}_truncated = 1 "
                f"WHERE length({column}) > ?",
                (max_chars, max_chars),
            )


def delete_all() -> None:
    with closing(_connect()) as conn, conn:
        conn.execute("DELETE FROM activity")
        conn.execute("DELETE FROM sessions")


def _where(
    *,
    kind: str,
    account_id: Optional[str] = None,
    model: Optional[str] = None,
    status: Optional[str] = None,
    via_api_key: Optional[bool] = None,
    since: Optional[float] = None,
    before: Optional[float] = None,
) -> tuple[str, list]:
    clauses, params = ["kind = ?"], [kind]
    for clause, value in (
        ("account_id = ?", account_id),
        ("model = ?", model),
        ("status = ?", status),
        ("via_api_key = ?", None if via_api_key is None else int(via_api_key)),
        ("finished_at >= ?", since),
        ("finished_at < ?", before),
    ):
        if value is not None:
            clauses.append(clause)
            params.append(value)
    return " AND ".join(clauses), params


def list_activity(*, limit: int = 100, **filters) -> list[dict]:
    where, params = _where(**filters)
    with closing(_connect()) as conn:
        rows = conn.execute(
            f"SELECT {_SUMMARY_COLUMNS}, (prompt IS NOT NULL OR reply IS NOT NULL) AS has_content "
            f"FROM activity WHERE {where} ORDER BY finished_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [dict(row) for row in rows]


def get_activity(record_id: str) -> Optional[dict]:
    with closing(_connect()) as conn:
        row = conn.execute("SELECT * FROM activity WHERE id = ?", (record_id,)).fetchone()
    return dict(row) if row else None


def list_sessions(
    *, account_id: Optional[str] = None, since: Optional[float] = None, limit: int = 100
) -> list[dict]:
    clauses, params = [], []
    for clause, value in (("account_id = ?", account_id), ("last_seen_at >= ?", since)):
        if value is not None:
            clauses.append(clause)
            params.append(value)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with closing(_connect()) as conn:
        rows = conn.execute(
            "SELECT account_id, via_api_key, started_at, last_seen_at FROM sessions "
            f"{where} ORDER BY last_seen_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [dict(row) for row in rows]


_USAGE = (
    "COUNT(*) AS requests, SUM(status = 'error') AS errors, "
    "COALESCE(SUM(total_tokens), 0) AS total_tokens, "
    "COALESCE(SUM(duration_ms), 0) AS busy_ms"
)


def usage_by_account(**filters) -> dict[str, dict]:
    where, params = _where(kind = "request", **filters)
    with closing(_connect()) as conn:
        rows = conn.execute(
            f"SELECT account_id, {_USAGE} FROM activity WHERE {where} GROUP BY account_id", params
        ).fetchall()
    return {row["account_id"]: dict(row) for row in rows}


def usage_by_model(**filters) -> list[dict]:
    where, params = _where(kind = "request", **filters)
    with closing(_connect()) as conn:
        rows = conn.execute(
            f"SELECT model, COUNT(DISTINCT account_id) AS users, {_USAGE} "
            f"FROM activity WHERE {where} GROUP BY model ORDER BY requests DESC, model",
            params,
        ).fetchall()
    return [dict(row) for row in rows]
