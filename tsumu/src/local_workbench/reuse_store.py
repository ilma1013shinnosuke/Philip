"""Bounded persistence for reusable, content-minimized success summaries."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from .reuse import (
    DEFAULT_MAX_BYTES,
    fingerprint,
    retention_plan,
    reuse_decision,
)
from .store import connect

MAX_SUMMARY_BYTES = 64 * 1024
_SENSITIVE_KEY = re.compile(
    r"(?i)(password|passwd|secret|token|credential|private.?key|api.?key)"
)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _has_sensitive_key(value: Any) -> bool:
    if isinstance(value, dict):
        return any(
            _SENSITIVE_KEY.search(str(key))
            or _has_sensitive_key(item)
            for key, item in value.items()
        )
    if isinstance(value, list):
        return any(_has_sensitive_key(item) for item in value)
    return False


def store_success(
    conditions: dict[str, Any],
    summary: dict[str, Any],
    *,
    created_at: datetime | None = None,
) -> dict[str, Any]:
    if not isinstance(summary, dict):
        raise ValueError("reuse summary must be an object")
    if _has_sensitive_key(summary):
        raise ValueError("reuse summary contains a sensitive field name")
    conditions_json = json.dumps(
        conditions, sort_keys=True, separators=(",", ":")
    )
    summary_json = json.dumps(
        summary, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    size_bytes = len(summary_json.encode())
    if size_bytes > MAX_SUMMARY_BYTES:
        raise ValueError("reuse summary exceeds 65536 bytes")
    key = fingerprint(conditions)
    stamp = _iso(created_at or _now())
    with connect() as db:
        db.execute(
            """INSERT INTO reuse_results(
               fingerprint,kind,conditions_json,summary_json,status,size_bytes,
               contains_sensitive_data,created_at)
               VALUES(?,?,?,?,'success',?,0,?)
               ON CONFLICT(fingerprint) DO UPDATE SET
                 summary_json=excluded.summary_json,
                 status='success',
                 size_bytes=excluded.size_bytes,
                 contains_sensitive_data=0,
                 created_at=excluded.created_at""",
            (
                key,
                str(conditions["kind"]),
                conditions_json,
                summary_json,
                size_bytes,
                stamp,
            ),
        )
    return {
        "fingerprint": key,
        "status": "success",
        "size_bytes": size_bytes,
        "created_at": stamp,
        "content_stored": "summary_only",
    }


def lookup(
    conditions: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    key = fingerprint(conditions)
    with connect() as db:
        row = db.execute(
            "SELECT * FROM reuse_results WHERE fingerprint=?", (key,)
        ).fetchone()
    cached = dict(row) if row is not None else None
    if cached is not None:
        cached["contains_sensitive_data"] = bool(
            cached["contains_sensitive_data"]
        )
    decision = reuse_decision(cached, conditions, now=now)
    return {
        **decision,
        "summary": (
            json.loads(row["summary_json"])
            if row is not None and decision["reusable"] else None
        ),
    }


def prune(
    *,
    now: datetime | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> dict[str, Any]:
    with connect() as db:
        rows = db.execute(
            """SELECT fingerprint,size_bytes,created_at,
                      contains_sensitive_data
               FROM reuse_results"""
        ).fetchall()
        plan = retention_plan(
            [dict(row) for row in rows],
            now=now,
            max_bytes=max_bytes,
        )
        targets = [item["fingerprint"] for item in plan["delete"]]
        if targets:
            db.executemany(
                "DELETE FROM reuse_results WHERE fingerprint=?",
                [(target,) for target in targets],
            )
    return {
        **plan,
        "deleted_count": len(targets),
        "rebuildable": True,
    }


def report() -> dict[str, Any]:
    with connect() as db:
        row = db.execute(
            """SELECT COUNT(*) AS entry_count,
                      COALESCE(SUM(size_bytes),0) AS total_bytes,
                      MIN(created_at) AS oldest_at,
                      MAX(created_at) AS newest_at
               FROM reuse_results"""
        ).fetchone()
    return {
        "entry_count": int(row["entry_count"]),
        "total_bytes": int(row["total_bytes"]),
        "max_bytes": DEFAULT_MAX_BYTES,
        "oldest_at": row["oldest_at"],
        "newest_at": row["newest_at"],
        "summary_only": True,
        "secret_values_allowed": False,
    }
