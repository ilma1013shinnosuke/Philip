"""Bounded, transaction-safe maintenance for Philip's local state."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from .store import connect_existing, connect_read_only, home

STATE_LIMIT_BYTES = 500 * 1024 * 1024
WARNING_RATIO = 0.8
REUSE_TTL_DAYS = 30
DEFAULT_MAX_DELETE = 1000
SCHEDULED_MAX_LOAD_PER_CPU = 0.75

_REQUIRED_COLUMNS = {
    "project_state": {"project", "current_snapshot_id"},
    "snapshots": {"id", "project", "state", "base_snapshot_id"},
    "snapshot_files": {"snapshot_id", "blob_sha256"},
    "content_blobs": {"sha256", "byte_count"},
    "context_packs": {"snapshot_id"},
    "tasks": {"snapshot_id"},
    "evidence_handles": {"snapshot_id"},
    "proof_bundles": {"snapshot_id"},
    "evidence_deliveries": {
        "delivery_id", "snapshot_id", "state", "expires_at",
        "payload_json", "private_fragments_json",
    },
    "receiver_evidence": {"acknowledged_delivery_id"},
    "savings_measurements": {"delivery_id"},
    "reuse_results": {"fingerprint", "size_bytes", "created_at"},
}


class _MaintenanceBusy(RuntimeError):
    pass


def _now(value: datetime | None = None) -> datetime:
    stamp = value or datetime.now(timezone.utc)
    if stamp.tzinfo is None:
        raise ValueError("maintenance time must include a timezone")
    return stamp.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def _ident(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", value):
        raise ValueError("unsafe database identifier")
    return f'"{value}"'


def _tables(db: sqlite3.Connection) -> set[str]:
    return {
        str(row["name"])
        for row in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }


def _schema_issues(db: sqlite3.Connection) -> list[str]:
    tables = _tables(db)
    issues: list[str] = []
    for table, required in _REQUIRED_COLUMNS.items():
        if table not in tables:
            issues.append(f"missing_table:{table}")
            continue
        columns = {
            str(row["name"])
            for row in db.execute(f"PRAGMA table_info({_ident(table)})")
        }
        for column in sorted(required - columns):
            issues.append(f"missing_column:{table}.{column}")
    return issues


def _physical_usage(root: Path) -> dict[str, Any]:
    database = root / "workbench.sqlite3"
    known = {
        database: "database",
        Path(f"{database}-wal"): "wal",
        Path(f"{database}-shm"): "shared_memory",
        root / "maintenance.lock": "maintenance_control",
    }
    totals = {
        "database": 0,
        "wal": 0,
        "shared_memory": 0,
        "maintenance_control": 0,
        "other_state": 0,
    }
    file_count = 0
    skipped_symlinks = 0
    scan_errors = 0
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            scan_errors += 1
            continue
        for entry in entries:
            try:
                if entry.is_symlink():
                    skipped_symlinks += 1
                elif entry.is_dir(follow_symlinks=False):
                    stack.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=False):
                    path = Path(entry.path)
                    category = known.get(path, "other_state")
                    totals[category] += entry.stat(follow_symlinks=False).st_size
                    file_count += 1
            except OSError:
                scan_errors += 1
                continue
    return {
        "total_bytes": sum(totals.values()),
        "file_count": file_count,
        "skipped_symlinks": skipped_symlinks,
        "scan_errors": scan_errors,
        "by_storage_file": totals,
    }


def _referenced_values(
    db: sqlite3.Connection,
    target_table: str,
    target_column: str,
    *,
    include_cascade: bool = True,
) -> set[Any]:
    values: set[Any] = set()
    for table in sorted(_tables(db)):
        if table.startswith("sqlite_"):
            continue
        for row in db.execute(f"PRAGMA foreign_key_list({_ident(table)})"):
            if (
                row["table"] != target_table
                or row["to"] != target_column
                or (not include_cascade and row["on_delete"] == "CASCADE")
            ):
                continue
            column = str(row["from"])
            query = (
                f"SELECT DISTINCT {_ident(column)} AS value "
                f"FROM {_ident(table)} WHERE {_ident(column)} IS NOT NULL"
            )
            values.update(item["value"] for item in db.execute(query))
    return values


def _snapshot_protection(db: sqlite3.Connection) -> dict[str, set[int]]:
    current = {
        int(row["current_snapshot_id"])
        for row in db.execute(
            "SELECT current_snapshot_id FROM project_state "
            "WHERE current_snapshot_id IS NOT NULL"
        )
    }
    rollback = {
        int(row["id"])
        for row in db.execute(
            """SELECT s.id FROM snapshots s
               WHERE s.state='superseded' AND s.id=(
                 SELECT MAX(newer.id) FROM snapshots newer
                 WHERE newer.project=s.project AND newer.state='superseded'
               )"""
        )
    }
    referenced = {
        int(value)
        for value in _referenced_values(
            db, "snapshots", "id", include_cascade=False
        )
    }
    # These legacy/extension columns intentionally have no foreign key.
    tables = _tables(db)
    if "tasks" in tables:
        referenced.update(
            int(row["snapshot_id"])
            for row in db.execute(
                "SELECT DISTINCT snapshot_id FROM tasks "
                "WHERE snapshot_id IS NOT NULL"
            )
        )
    if "project_memories" in tables:
        referenced.update(
            int(row["snapshot_id"])
            for row in db.execute(
                "SELECT DISTINCT snapshot_id FROM project_memories "
                "WHERE snapshot_id IS NOT NULL"
            )
        )
    return {
        "current": current,
        "rollback": rollback,
        "referenced": referenced,
        "all": current | rollback | referenced,
    }


def _candidate_rows(
    db: sqlite3.Connection,
    *,
    now: datetime,
    max_delete: int,
) -> dict[str, list[sqlite3.Row]]:
    if max_delete < 1 or max_delete > 100_000:
        raise ValueError("max_delete must be between 1 and 100000")
    remaining = max_delete
    cutoff = _iso(now - timedelta(days=REUSE_TTL_DAYS))
    reuse = list(db.execute(
        """SELECT fingerprint,size_bytes FROM reuse_results
           WHERE julianday(created_at)<julianday(?)
           ORDER BY created_at,fingerprint LIMIT ?""",
        (cutoff, remaining),
    ))
    remaining -= len(reuse)

    delivery_refs = _referenced_values(
        db, "evidence_deliveries", "delivery_id"
    )
    deliveries = [
        row for row in db.execute(
            """SELECT delivery_id,
                      length(CAST(payload_json AS BLOB))+
                      length(CAST(private_fragments_json AS BLOB)) AS byte_count
               FROM evidence_deliveries
               WHERE state IN ('prepared','expired')
                 AND julianday(expires_at)<=julianday(?)
               ORDER BY expires_at,delivery_id""",
            (_iso(now),),
        )
        if row["delivery_id"] not in delivery_refs
    ][:remaining]
    remaining -= len(deliveries)

    protected = _snapshot_protection(db)["all"]
    snapshots = [
        row for row in db.execute(
            """SELECT id,COALESCE(total_bytes,0) AS source_bytes
               FROM snapshots WHERE state='superseded'
               ORDER BY COALESCE(completed_at,started_at),id"""
        )
        if int(row["id"]) not in protected
    ][:remaining]
    remaining -= len(snapshots)

    blob_refs = _referenced_values(db, "content_blobs", "sha256")
    blobs = [
        row for row in db.execute(
            "SELECT sha256,byte_count FROM content_blobs ORDER BY created_at,sha256"
        )
        if row["sha256"] not in blob_refs
    ][:remaining]
    return {
        "reuse_cache": reuse,
        "expired_deliveries": deliveries,
        "superseded_snapshots": snapshots,
        "orphan_content_blobs": blobs,
    }


def _candidate_summary(candidates: dict[str, list[sqlite3.Row]]) -> dict[str, Any]:
    byte_columns = {
        "reuse_cache": "size_bytes",
        "expired_deliveries": "byte_count",
        "superseded_snapshots": "source_bytes",
        "orphan_content_blobs": "byte_count",
    }
    result: dict[str, Any] = {}
    for category, rows in candidates.items():
        result[category] = {
            "count": len(rows),
            "logical_bytes": sum(
                int(row[byte_columns[category]] or 0) for row in rows
            ),
        }
    return result


def _integrity(db: sqlite3.Connection) -> str:
    row = db.execute("PRAGMA quick_check(1)").fetchone()
    return str(row[0]) if row is not None else "unavailable"


def inventory(
    *,
    now: datetime | None = None,
    state_limit_bytes: int = STATE_LIMIT_BYTES,
    max_delete: int = DEFAULT_MAX_DELETE,
) -> dict[str, Any]:
    """Return an all-state inventory without creating or migrating state."""
    if state_limit_bytes < 1:
        raise ValueError("state_limit_bytes must be positive")
    stamp = _now(now)
    root = home()
    physical = _physical_usage(root)
    with connect_read_only() as db:
        issues = _schema_issues(db)
        integrity = _integrity(db)
        if issues or integrity != "ok":
            return {
                "status": "blocked",
                "reason": "schema_incompatible" if issues else "integrity_failed",
                "schema_issues": issues,
                "integrity": integrity,
                "physical": physical,
                "write_performed": False,
            }
        candidates = _candidate_rows(
            db, now=stamp, max_delete=max_delete
        )
        protection = _snapshot_protection(db)
        counts = {
            table: int(db.execute(
                f"SELECT COUNT(*) FROM {_ident(table)}"
            ).fetchone()[0])
            for table in (
                "snapshots", "snapshot_files", "content_blobs",
                "evidence_deliveries", "reuse_results",
            )
        }
        logical = {
            "snapshot_source_bytes": int(db.execute(
                "SELECT COALESCE(SUM(total_bytes),0) FROM snapshots"
            ).fetchone()[0]),
            "content_blob_bytes": int(db.execute(
                "SELECT COALESCE(SUM(byte_count),0) FROM content_blobs"
            ).fetchone()[0]),
            "reuse_cache_bytes": int(db.execute(
                "SELECT COALESCE(SUM(size_bytes),0) FROM reuse_results"
            ).fetchone()[0]),
        }
        previous = None
        if "storage_maintenance_runs" in _tables(db):
            previous = db.execute(
                """SELECT observed_state_bytes,created_at
                   FROM storage_maintenance_runs ORDER BY id DESC LIMIT 1"""
            ).fetchone()
    if physical["scan_errors"] or physical["skipped_symlinks"]:
        return {
            "status": "blocked",
            "reason": "physical_inventory_incomplete",
            "physical": physical,
            "integrity": "ok",
            "write_performed": False,
        }
    total = int(physical["total_bytes"])
    if total >= state_limit_bytes:
        capacity = "limit_exceeded"
    elif total >= int(state_limit_bytes * WARNING_RATIO):
        capacity = "warning"
    else:
        capacity = "normal"
    growth = (
        {
            "status": "compared",
            "bytes": total - int(previous["observed_state_bytes"]),
            "baseline_at": previous["created_at"],
        }
        if previous is not None else {"status": "baseline_unavailable"}
    )
    return {
        "status": "ready",
        "observed_at": _iso(stamp),
        "capacity": {
            "level": capacity,
            "state_bytes": total,
            "limit_bytes": state_limit_bytes,
            "remaining_bytes": max(0, state_limit_bytes - total),
        },
        "growth": growth,
        "physical": physical,
        "logical": logical,
        "counts": counts,
        "candidates": _candidate_summary(candidates),
        "protected_snapshots": {
            key: len(value)
            for key, value in protection.items() if key != "all"
        } | {"total": len(protection["all"])},
        "integrity": "ok",
        "write_performed": False,
        "network_used": False,
        "repository_indexed": False,
        "vacuum_performed": False,
        "vacuum_policy": "separate_explicit_approval_required",
    }


def maintenance_plan(
    *,
    now: datetime | None = None,
    max_delete: int = DEFAULT_MAX_DELETE,
) -> dict[str, Any]:
    report = inventory(now=now, max_delete=max_delete)
    return {
        **report,
        "mode": "dry_run",
        "apply_required": report.get("status") == "ready",
        "transactional": True,
        "single_flight": True,
    }


@contextmanager
def _exclusive_lock() -> Iterator[None]:
    try:
        import fcntl
    except ImportError as exc:  # pragma: no cover - unsupported platform
        raise _MaintenanceBusy("single-flight locking is unavailable") from exc
    root = home()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_path = root / "maintenance.lock"
    flags = os.O_RDWR | os.O_CREAT
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    descriptor = os.open(lock_path, flags, 0o600)
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise _MaintenanceBusy("maintenance is already running") from exc
        yield
    finally:
        os.close(descriptor)


def _delete_rows(
    db: sqlite3.Connection,
    candidates: dict[str, list[sqlite3.Row]],
    *,
    remaining: int,
) -> tuple[dict[str, int], int, int]:
    deleted = {category: 0 for category in candidates}
    logical_bytes = 0
    specs = (
        (
            "reuse_cache", "reuse_results", "fingerprint",
            "fingerprint", "size_bytes",
        ),
        (
            "expired_deliveries", "evidence_deliveries", "delivery_id",
            "delivery_id", "byte_count",
        ),
        (
            "superseded_snapshots", "snapshots", "id",
            "id", "source_bytes",
        ),
        (
            "orphan_content_blobs", "content_blobs", "sha256",
            "sha256", "byte_count",
        ),
    )
    for category, table, column, row_key, byte_key in specs:
        for row in candidates[category]:
            if remaining <= 0:
                return deleted, logical_bytes, remaining
            cursor = db.execute(
                f"DELETE FROM {_ident(table)} WHERE {_ident(column)}=?",
                (row[row_key],),
            )
            if cursor.rowcount:
                deleted[category] += 1
                logical_bytes += int(row[byte_key] or 0)
                remaining -= 1
    return deleted, logical_bytes, remaining


def run_maintenance(
    *,
    scheduled: bool = False,
    now: datetime | None = None,
    max_delete: int = DEFAULT_MAX_DELETE,
    load_average: float | None = None,
    cpu_count: int | None = None,
) -> dict[str, Any]:
    """Delete only proven-safe candidates inside one database transaction."""
    stamp = _now(now)
    if scheduled:
        cpus = cpu_count or os.cpu_count() or 1
        load = load_average
        if load is None:
            try:
                load = os.getloadavg()[0]
            except (AttributeError, OSError):
                return {
                    "status": "blocked", "reason": "load_unavailable",
                    "mode": "scheduled", "write_performed": False,
                }
        if cpus < 1 or load < 0:
            return {
                "status": "blocked", "reason": "invalid_load_state",
                "mode": "scheduled", "write_performed": False,
            }
        if load / cpus > SCHEDULED_MAX_LOAD_PER_CPU:
            return {
                "status": "blocked", "reason": "system_busy",
                "mode": "scheduled", "write_performed": False,
            }
    mode = "scheduled" if scheduled else "apply"
    try:
        preflight = inventory(now=stamp, max_delete=max_delete)
    except (OSError, sqlite3.Error, ValueError):
        return {
            "status": "blocked", "reason": "preflight_unavailable",
            "mode": mode, "write_performed": False,
        }
    if preflight.get("status") != "ready":
        return {
            **preflight,
            "mode": mode,
            "write_performed": False,
        }
    before = _physical_usage(home())
    try:
        with _exclusive_lock():
            db = connect_existing()
            try:
                db.execute("BEGIN IMMEDIATE")
                issues = _schema_issues(db)
                integrity = _integrity(db)
                if issues or integrity != "ok":
                    db.rollback()
                    return {
                        "status": "blocked",
                        "reason": (
                            "schema_incompatible" if issues
                            else "integrity_failed"
                        ),
                        "schema_issues": issues,
                        "integrity": integrity,
                        "mode": mode,
                        "write_performed": False,
                    }
                candidates = _candidate_rows(
                    db, now=stamp, max_delete=max_delete
                )
                deleted, logical_bytes, remaining = _delete_rows(
                    db, candidates, remaining=max_delete
                )
                # Snapshot deletion can make additional blobs unreferenced.
                if remaining > 0:
                    fresh = _candidate_rows(
                        db, now=stamp, max_delete=remaining
                    )
                    only_blobs = {
                        key: (fresh[key] if key == "orphan_content_blobs" else [])
                        for key in fresh
                    }
                    extra, extra_bytes, remaining = _delete_rows(
                        db, only_blobs, remaining=remaining
                    )
                    deleted["orphan_content_blobs"] += extra[
                        "orphan_content_blobs"
                    ]
                    logical_bytes += extra_bytes
                if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                    raise sqlite3.IntegrityError("foreign key check failed")
                if _integrity(db) != "ok":
                    raise sqlite3.DatabaseError("post-maintenance integrity failed")
                db.execute(
                    """CREATE TABLE IF NOT EXISTS storage_maintenance_runs (
                       id INTEGER PRIMARY KEY AUTOINCREMENT,
                       mode TEXT NOT NULL CHECK(mode IN ('apply','scheduled')),
                       observed_state_bytes INTEGER NOT NULL
                         CHECK(observed_state_bytes>=0),
                       logical_reclaimed_bytes INTEGER NOT NULL DEFAULT 0
                         CHECK(logical_reclaimed_bytes>=0),
                       deleted_json TEXT NOT NULL DEFAULT '{}',
                       created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
                    )"""
                )
                history_prune = db.execute(
                    """DELETE FROM storage_maintenance_runs
                       WHERE id NOT IN (
                         SELECT id FROM storage_maintenance_runs
                         ORDER BY id DESC LIMIT 99
                       )"""
                )
                deleted["maintenance_history"] = max(
                    0, history_prune.rowcount
                )
                db.execute(
                    """INSERT INTO storage_maintenance_runs(
                       mode,observed_state_bytes,logical_reclaimed_bytes,
                       deleted_json) VALUES(?,?,?,?)""",
                    (
                        mode,
                        int(before["total_bytes"]),
                        logical_bytes,
                        json.dumps(deleted, sort_keys=True, separators=(",", ":")),
                    ),
                )
                remaining_candidates = _candidate_rows(
                    db, now=stamp, max_delete=1
                )
                has_remaining = any(remaining_candidates.values())
                db.commit()
            except Exception:
                db.rollback()
                return {
                    "status": "rolled_back",
                    "reason": "maintenance_failed",
                    "mode": mode,
                    "write_performed": False,
                }
            finally:
                db.close()
    except _MaintenanceBusy:
        return {
            "status": "blocked",
            "reason": "maintenance_already_running",
            "mode": mode,
            "write_performed": False,
        }
    after = _physical_usage(home())
    return {
        "status": "completed",
        "mode": mode,
        "deleted": deleted,
        "deleted_count": sum(deleted.values()),
        "logical_bytes_reclaimed": logical_bytes,
        "state_bytes_before": int(before["total_bytes"]),
        "state_bytes_after": int(after["total_bytes"]),
        "physical_bytes_delta": (
            int(after["total_bytes"]) - int(before["total_bytes"])
        ),
        "write_performed": True,
        "transaction_committed": True,
        "network_used": False,
        "repository_indexed": False,
        "vacuum_performed": False,
        "vacuum_policy": "separate_explicit_approval_required",
        "remaining_candidates": has_remaining,
        "unprocessed_reason": (
            "max_delete_limit" if has_remaining else None
        ),
    }
