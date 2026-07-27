"""Meaning-focused snapshot and verification deltas."""
from __future__ import annotations

import json
from typing import Any

from .reports import rows
from .store import connect

SCHEMA_VERSION = "2.0"


def structural_delta(project: str, base_snapshot: int, snapshot_id: int) -> dict[str, Any]:
    before = {row["path"]: row for row in rows(project, base_snapshot)}
    after = {row["path"]: row for row in rows(project, snapshot_id)}
    changes: list[dict[str, Any]] = []
    for path in sorted(before.keys() | after.keys()):
        old, new = before.get(path), after.get(path)
        if old is None:
            kind = "file_added"
        elif new is None:
            kind = "file_deleted"
        elif old["sha256"] == new["sha256"]:
            continue
        else:
            kind = "content_changed"
        old_symbols = {
            (item.get("kind"), item.get("name"))
            for item in json.loads(old["symbols_json"])
        } if old else set()
        new_symbols = {
            (item.get("kind"), item.get("name"))
            for item in json.loads(new["symbols_json"])
        } if new else set()
        changes.append({
            "path": path,
            "change": kind,
            "symbols_added": [
                {"kind": kind, "name": name}
                for kind, name in sorted(new_symbols - old_symbols)
            ][:100],
            "symbols_removed": [
                {"kind": kind, "name": name}
                for kind, name in sorted(old_symbols - new_symbols)
            ][:100],
            "content_hash_changed": bool(old and new),
        })
    return {
        "schema_version": SCHEMA_VERSION,
        "project": project,
        "base_snapshot": base_snapshot,
        "snapshot": snapshot_id,
        "changed_files": changes,
        "changed_file_count": len(changes),
        "unchanged_file_count": len(set(before) & set(after)) - sum(
            item["change"] == "content_changed" for item in changes
        ),
        "semantic_only": True,
    }


def verification_delta(project: str) -> dict[str, Any]:
    with connect() as db:
        rows_found = db.execute(
            """SELECT id,started_at,summary_json FROM runs
               WHERE project=? AND kind='verification'
               ORDER BY id DESC LIMIT 2""",
            (project,),
        ).fetchall()
    if not rows_found:
        return {
            "schema_version": SCHEMA_VERSION,
            "project": project,
            "baseline": None,
            "current": None,
            "status": "unknown",
            "reason": "no_verification_runs",
        }
    current = json.loads(rows_found[0]["summary_json"])
    baseline = json.loads(rows_found[1]["summary_json"]) if len(rows_found) > 1 else None
    current_failures = {
        item.get("name", item.get("command", "unknown"))
        for item in current.get("failures", [])
    }
    baseline_failures = {
        item.get("name", item.get("command", "unknown"))
        for item in (baseline or {}).get("failures", [])
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "project": project,
        "baseline": rows_found[1]["id"] if len(rows_found) > 1 else None,
        "current": rows_found[0]["id"],
        "status": "compared" if baseline is not None else "no_baseline",
        "new_failures": sorted(current_failures - baseline_failures),
        "resolved_failures": sorted(baseline_failures - current_failures),
        "unchanged_failures": sorted(current_failures & baseline_failures),
        "current_passed": current.get("passed"),
    }
