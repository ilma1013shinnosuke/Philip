"""Evidence-free savings ledger for Philip's measured development efficiency."""

from __future__ import annotations

import hashlib
import json
import math
import os
import plistlib
import re
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .store import connect

# The legacy names (``hard_measured`` and ``counterfactual``) remain in the
# public report.  These labels add an explicit meaning layer without changing
# a stored ledger row or requiring a database migration.
SCHEMA_VERSION = "1.1"
SCHEMA_COMPATIBILITY = ["1.0", "1.1"]
MEASUREMENT_CLASSES = {
    "observed": "directly observed locally or explicitly supplied",
    "estimated": "versioned deterministic estimate, not an actual saving",
    "potential": "reference comparison, not an actual saving",
    "verified": (
        "quality-verified same Task Contract A/B comparison with actual "
        "baseline and target measurements"
    ),
}
TOKEN_ESTIMATOR = {
    "name": "utf8_bytes_divisor",
    "version": "1",
    "bytes_per_token": 4,
}
TIME_ESTIMATOR = {
    "name": "avoided_local_and_delivery_work",
    "version": "1",
}
CONFIRMED_STATES = {"acknowledged", "finished"}
CURRENT_CYCLE = {
    "cycle_id": "philip-1.5-themis",
    "version": "1.5.0",
    "codename": "Themis",
}
EXTERNAL_FIELDS = {
    "total_input_tokens", "total_output_tokens", "task_elapsed_seconds",
    "request_count", "followup_count", "rework_count", "tests_passed",
    "acceptance_criteria_passed", "quality_score", "model_class",
    "reasoning_level", "final_review_findings",
}
INVESTMENT_FIELDS = {
    "development_hours", "development_cost", "currency",
    "labor_value_per_hour", "source",
}


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = str(value).strip().replace(" ", "T")
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _normalized_time(value: str | None) -> str:
    parsed = _parse_time(value)
    return _iso(parsed or _utcnow())


def _digest(*values: Any) -> str:
    raw = json.dumps(
        values, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _measurement_id(project: str, source_kind: str, source_id: str) -> str:
    return "sm-" + _digest(project, source_kind, source_id)[:24]


def _json(value: str | None) -> dict[str, Any]:
    parsed = json.loads(value or "{}")
    return parsed if isinstance(parsed, dict) else {}


def _nonnegative_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return None


def _nonnegative_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return max(0.0, number)


def classify_task(task: str) -> str:
    lowered = task.lower()
    rules = (
        ("security", ("security", "secret", "credential", "認証", "秘密", "脆弱")),
        ("architecture", ("architecture", "design", "boundary", "設計", "境界", "構造")),
        ("database", ("database", "schema", "migration", " db ", "データベース", "移行")),
        ("git", ("git", "commit", "push", "merge", "履歴")),
        ("external_or_device", ("api", "network", "device", "実機", "外部", "lan")),
        ("testing", ("test", "pytest", "lint", "build", "テスト", "試験", "検証")),
        ("implementation", ("implement", "code", "fix", "実装", "改修", "修正")),
        ("investigation", ("search", "inspect", "review", "調査", "確認", "分析")),
    )
    padded = f" {lowered} "
    for task_class, terms in rules:
        if any(term in padded for term in terms):
            return task_class
    return "routine"


def _delivery_hard(
    payload: dict[str, Any],
    *,
    proof: dict[str, Any] | None,
    local_runtime_ms: int | None,
    index_result: dict[str, Any] | None,
) -> dict[str, Any]:
    metrics = payload.get("metrics") or {}
    full = _nonnegative_int(metrics.get("full_bytes"))
    candidate = _nonnegative_int(metrics.get("candidate_bytes"))
    transmitted = _nonnegative_int(metrics.get("transmitted_bytes"))
    if full is None:
        full = candidate
    if candidate is None:
        candidate = full
    suppressed = (
        max(0, full - transmitted)
        if full is not None and transmitted is not None
        else None
    )
    quality = payload.get("quality") or proof or {}
    gate = quality.get("quality_gate") or {}
    index_metrics = (index_result or {}).get("metrics") or {}
    return {
        "measurement_scope": "delivery_context_utf8_before_cli_envelope",
        "candidate_bytes": candidate,
        "full_bytes": full,
        "transmitted_bytes": transmitted,
        "suppressed_bytes": suppressed,
        "full_fragment_count": _nonnegative_int(
            metrics.get("full_fragment_count")
        ),
        "patch_fragment_count": _nonnegative_int(
            metrics.get("patch_fragment_count")
        ),
        "reference_fragment_count": _nonnegative_int(
            metrics.get("reference_fragment_count")
        ),
        "prepare_attempt_count": 1,
        "delivery_cache_hit_count": int(
            bool((payload.get("cache") or {}).get("hit"))
        ),
        "local_runtime_ms": _nonnegative_int(local_runtime_ms),
        "snapshot": {
            "reused": (
                bool(index_result.get("reused"))
                if index_result is not None else None
            ),
            "cache_hits": _nonnegative_int(index_metrics.get("cache_hits")),
            "files_scanned": _nonnegative_int(
                index_metrics.get("files_scanned")
            ),
            "publication_avoided": _nonnegative_int(
                index_metrics.get("publication_avoided")
            ),
        },
        "workflow": {
            "request_count": None,
            "followup_count": None,
            "rework_count": None,
        },
        "quality": {
            "evidence_coverage": quality.get("evidence_coverage"),
            "quality_gate_passed": (
                bool(gate.get("passed")) if "passed" in gate else None
            ),
            "tests_passed": None,
            "acceptance_criteria_passed": None,
        },
        "external": {
            field: None for field in sorted(EXTERNAL_FIELDS)
        },
        "prepare_to_close_wall_seconds": None,
    }


def _estimated_from_hard(
    hard: dict[str, Any], *, include_snapshot: bool
) -> dict[str, Any]:
    suppressed = _nonnegative_int(hard.get("suppressed_bytes"))
    saved_tokens = (
        (suppressed + TOKEN_ESTIMATOR["bytes_per_token"] - 1)
        // TOKEN_ESTIMATOR["bytes_per_token"]
        if suppressed is not None else None
    )
    references = _nonnegative_int(hard.get("reference_fragment_count")) or 0
    patches = _nonnegative_int(hard.get("patch_fragment_count")) or 0
    snapshot = hard.get("snapshot") or {}
    cache_hits = (
        (_nonnegative_int(snapshot.get("cache_hits")) or 0)
        if include_snapshot else 0
    )
    ai_low = (saved_tokens / 1000) if saved_tokens is not None else None
    ai_high = (saved_tokens / 250) if saved_tokens is not None else None
    manual_low = references * 2 + patches + cache_hits * 0.02
    manual_high = references * 8 + patches * 4 + cache_hits * 0.10
    has_estimated_avoidance = (
        saved_tokens is not None or references > 0
        or patches > 0 or cache_hits > 0
    )
    total_low = (
        round(manual_low + (ai_low or 0), 3)
        if has_estimated_avoidance else None
    )
    total_high = (
        round(manual_high + (ai_high or 0), 3)
        if has_estimated_avoidance else None
    )
    basis = []
    if suppressed:
        basis.append("suppressed_delivery_bytes")
    if references:
        basis.append("reused_evidence_references")
    if patches:
        basis.append("verified_evidence_patches")
    if cache_hits:
        basis.append("avoided_file_rescan")
    return {
        "token_estimator": TOKEN_ESTIMATOR,
        "estimated_saved_input_tokens": saved_tokens,
        "time_estimator": TIME_ESTIMATOR,
        "estimated_ai_wait_seconds_range": (
            [round(ai_low, 3), round(ai_high, 3)]
            if ai_low is not None and ai_high is not None else None
        ),
        "estimated_manual_avoidance_seconds_range": [
            round(manual_low, 3), round(manual_high, 3)
        ],
        "estimated_total_avoidance_seconds_range": (
            [total_low, total_high]
            if total_low is not None and total_high is not None else None
        ),
        "basis": basis,
    }


def _merge_prepare_attempt(
    current: dict[str, Any],
    incoming: dict[str, Any],
) -> dict[str, Any]:
    current["prepare_attempt_count"] = (
        (_nonnegative_int(current.get("prepare_attempt_count")) or 0) + 1
    )
    current["delivery_cache_hit_count"] = (
        (_nonnegative_int(current.get("delivery_cache_hit_count")) or 0)
        + (_nonnegative_int(incoming.get("delivery_cache_hit_count")) or 0)
    )
    previous_runtime = _nonnegative_int(current.get("local_runtime_ms"))
    incoming_runtime = _nonnegative_int(incoming.get("local_runtime_ms"))
    current["local_runtime_ms"] = (
        (previous_runtime or 0) + (incoming_runtime or 0)
        if previous_runtime is not None or incoming_runtime is not None
        else None
    )
    current_snapshot = current.get("snapshot") or {}
    incoming_snapshot = incoming.get("snapshot") or {}
    for field in ("cache_hits", "files_scanned", "publication_avoided"):
        previous = _nonnegative_int(current_snapshot.get(field))
        added = _nonnegative_int(incoming_snapshot.get(field))
        current_snapshot[field] = (
            (previous or 0) + (added or 0)
            if previous is not None or added is not None else None
        )
    if incoming_snapshot.get("reused") is not None:
        current_snapshot["reused"] = bool(
            current_snapshot.get("reused")
            or incoming_snapshot.get("reused")
        )
    current["snapshot"] = current_snapshot
    return current


def record_prepare_measurement(
    project: str,
    task: str,
    payload: dict[str, Any],
    *,
    criteria: list[str] | None,
    proof: dict[str, Any],
    local_runtime_ms: int,
    index_result: dict[str, Any] | None,
    route: str = "philip_v14",
) -> dict[str, Any]:
    delivery_id = str(payload["delivery_id"])
    task_digest = _digest(task.strip(), criteria or [])
    measurement_id = _measurement_id(project, "delivery", delivery_id)
    hard = _delivery_hard(
        payload,
        proof=proof,
        local_runtime_ms=local_runtime_ms,
        index_result=index_result,
    )
    now = _iso(_utcnow())
    provenance = {
        "origin": "live_prepare",
        "hard_measured": {
            "delivery_bytes": "evidence_deliveries.payload_json.metrics",
            "local_runtime_ms": "time.perf_counter",
            "snapshot": "index.result.metrics",
        },
        "estimated": {
            "tokens": TOKEN_ESTIMATOR,
            "time": TIME_ESTIMATOR,
        },
        "evidence_content_stored": False,
    }
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """UPDATE savings_measurements
               SET state='expired',closed_at=COALESCE(closed_at,expires_at)
               WHERE project=? AND state='open'
                 AND datetime(expires_at)<=datetime(?)""",
            (project, now),
        )
        existing = db.execute(
            """SELECT * FROM savings_measurements
               WHERE project=? AND source_kind='delivery' AND source_id=?""",
            (project, delivery_id),
        ).fetchone()
        if existing is not None:
            hard = _merge_prepare_attempt(
                _json(existing["hard_measured_json"]), hard
            )
            estimated = _estimated_from_hard(hard, include_snapshot=False)
            db.execute(
                """UPDATE savings_measurements
                   SET hard_measured_json=?,estimated_json=?
                   WHERE measurement_id=?""",
                (
                    json.dumps(hard, separators=(",", ":")),
                    json.dumps(estimated, separators=(",", ":")),
                    existing["measurement_id"],
                ),
            )
            measurement_id = existing["measurement_id"]
            state = existing["state"]
        else:
            state = "open"
            estimated = _estimated_from_hard(hard, include_snapshot=False)
            db.execute(
                """INSERT INTO savings_measurements(
                   measurement_id,project,source_kind,source_id,delivery_id,
                   receiver_id,route,task_class,task_digest,state,started_at,
                   expires_at,hard_measured_json,estimated_json,provenance_json)
                   VALUES(?,?,'delivery',?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    measurement_id,
                    project,
                    delivery_id,
                    delivery_id,
                    payload.get("receiver_id"),
                    route,
                    classify_task(task),
                    task_digest,
                    state,
                    now,
                    payload.get("expires_at"),
                    json.dumps(hard, separators=(",", ":")),
                    json.dumps(estimated, separators=(",", ":")),
                    json.dumps(provenance, separators=(",", ":")),
                ),
            )
    return {
        "schema_version": SCHEMA_VERSION,
        "measurement_id": measurement_id,
        "task_contract_digest": task_digest,
        "state": state,
        "auto_started": True,
        "evidence_content_stored": False,
    }


def _validated_external(values: dict[str, Any] | None) -> dict[str, Any]:
    supplied = values or {}
    if not isinstance(supplied, dict) or not set(supplied) <= EXTERNAL_FIELDS:
        raise ValueError("savings finish contains unknown fields")
    validated: dict[str, Any] = {}
    numeric = {
        "total_input_tokens", "total_output_tokens", "task_elapsed_seconds",
        "request_count", "followup_count", "rework_count", "quality_score",
        "final_review_findings",
    }
    integer = {
        "total_input_tokens", "total_output_tokens", "request_count",
        "followup_count", "rework_count", "final_review_findings",
    }
    for field, value in supplied.items():
        if value is None:
            validated[field] = None
        elif field in numeric:
            number = _nonnegative_float(value)
            if number is None:
                raise ValueError(f"{field} must be non-negative or null")
            if field in integer and number != int(number):
                raise ValueError(f"{field} must be an integer or null")
            if field == "quality_score" and number > 1:
                raise ValueError("quality_score must be between 0 and 1")
            validated[field] = int(number) if field in integer else number
        elif field in {"tests_passed", "acceptance_criteria_passed"}:
            if not isinstance(value, bool):
                raise ValueError(f"{field} must be boolean or null")
            validated[field] = value
        else:
            allowed = (
                {"local", "lightweight_agent", "frontier_agent", "unknown"}
                if field == "model_class"
                else {"low", "medium", "high", "xhigh", "unknown"}
            )
            if value not in allowed:
                raise ValueError(
                    f"{field} must be one of {', '.join(sorted(allowed))}"
                )
            validated[field] = value
    return validated


def _finish_row(
    db: Any,
    row: Any,
    *,
    state: str,
    external: dict[str, Any],
) -> dict[str, Any]:
    hard = _json(row["hard_measured_json"])
    current_external = hard.get("external") or {
        field: None for field in sorted(EXTERNAL_FIELDS)
    }
    current_external.update(external)
    hard["external"] = current_external
    workflow = hard.get("workflow") or {}
    quality = hard.get("quality") or {}
    for field in ("request_count", "followup_count", "rework_count"):
        if field in external:
            workflow[field] = external[field]
    for field in ("tests_passed", "acceptance_criteria_passed"):
        if field in external:
            quality[field] = external[field]
    hard["workflow"], hard["quality"] = workflow, quality
    started = _parse_time(row["started_at"])
    closed = _utcnow()
    if row["state"] not in CONFIRMED_STATES and started is not None:
        hard["prepare_to_close_wall_seconds"] = round(
            max(0.0, (closed - started).total_seconds()), 3
        )
    closed_at = row["closed_at"] or _iso(closed)
    provenance = _json(row["provenance_json"])
    if external:
        provenance["external_hard_measured"] = {
            field: "caller_reported" for field in sorted(external)
        }
    db.execute(
        """UPDATE savings_measurements
           SET state=?,closed_at=?,hard_measured_json=?,provenance_json=?
           WHERE measurement_id=?""",
        (
            state,
            closed_at,
            json.dumps(hard, separators=(",", ":")),
            json.dumps(provenance, separators=(",", ":")),
            row["measurement_id"],
        ),
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "measurement_id": row["measurement_id"],
        "delivery_id": row["delivery_id"],
        "state": state,
        "external_fields_recorded": sorted(external),
        "evidence_content_stored": False,
    }


def finish_measurement(
    project: str,
    identifier: str,
    values: dict[str, Any] | None = None,
    *,
    state: str = "finished",
) -> dict[str, Any]:
    if state not in CONFIRMED_STATES:
        raise ValueError("invalid savings completion state")
    external = _validated_external(values)
    backfill_savings(project)
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """SELECT * FROM savings_measurements
               WHERE project=? AND (measurement_id=? OR delivery_id=?)""",
            (project, identifier, identifier),
        ).fetchone()
        if row is None:
            raise ValueError("unknown savings measurement")
        if row["state"] == "expired":
            raise ValueError("expired savings measurement cannot be finished")
        final_state = (
            row["state"] if row["state"] in CONFIRMED_STATES else state
        )
        return _finish_row(
            db, row, state=final_state, external=external
        )


def acknowledge_measurement(
    project: str, delivery_id: str
) -> dict[str, Any] | None:
    try:
        return finish_measurement(
            project, delivery_id, {}, state="acknowledged"
        )
    except ValueError as exc:
        if str(exc) == "unknown savings measurement":
            return None
        raise


def _insert_backfill(
    db: Any,
    *,
    project: str,
    source_kind: str,
    source_id: str,
    delivery_id: str | None,
    receiver_id: str | None,
    route: str,
    task_class: str,
    task_digest: str | None,
    state: str,
    started_at: str,
    closed_at: str | None,
    expires_at: str | None,
    hard: dict[str, Any],
    provenance: dict[str, Any],
    include_snapshot_estimate: bool,
) -> bool:
    measurement_id = _measurement_id(project, source_kind, source_id)
    cursor = db.execute(
        """INSERT OR IGNORE INTO savings_measurements(
           measurement_id,project,source_kind,source_id,delivery_id,receiver_id,
           route,task_class,task_digest,state,started_at,closed_at,expires_at,
           hard_measured_json,estimated_json,provenance_json)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            measurement_id,
            project,
            source_kind,
            source_id,
            delivery_id,
            receiver_id,
            route,
            task_class,
            task_digest,
            state,
            started_at,
            closed_at,
            expires_at,
            json.dumps(hard, separators=(",", ":")),
            json.dumps(
                _estimated_from_hard(
                    hard, include_snapshot=include_snapshot_estimate
                ),
                separators=(",", ":"),
            ),
            json.dumps(provenance, separators=(",", ":")),
        ),
    )
    return bool(cursor.rowcount)


def backfill_savings(project: str) -> dict[str, int]:
    now = _utcnow()
    counts = {"deliveries": 0, "context_packs": 0, "runs": 0}
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """UPDATE evidence_deliveries SET state='expired'
               WHERE project=? AND state='prepared'
                 AND datetime(expires_at)<=datetime(?)""",
            (project, _iso(now)),
        )
        db.execute(
            """UPDATE savings_measurements
               SET state='expired',closed_at=COALESCE(closed_at,expires_at)
               WHERE project=? AND state='open'
                 AND datetime(expires_at)<=datetime(?)""",
            (project, _iso(now)),
        )
        deliveries = db.execute(
            """SELECT d.*,p.task_digest,p.payload_json AS proof_payload
               FROM evidence_deliveries d
               LEFT JOIN proof_bundles p
                 ON p.proof_bundle_id=d.proof_bundle_id
               LEFT JOIN savings_measurements sm
                 ON sm.project=d.project
                AND sm.source_kind='delivery'
                AND sm.source_id=d.delivery_id
               WHERE d.project=?
                 AND (
                   sm.measurement_id IS NULL
                   OR (
                     sm.state='open'
                     AND d.state IN ('acknowledged','expired')
                   )
                 )
               ORDER BY d.created_at""",
            (project,),
        ).fetchall()
        for row in deliveries:
            payload = _json(row["payload_json"])
            proof = _json(row["proof_payload"])
            task = str((proof.get("task_contract") or {}).get("task") or "")
            hard = _delivery_hard(
                payload,
                proof=proof,
                local_runtime_ms=None,
                index_result=None,
            )
            state = (
                "acknowledged" if row["state"] == "acknowledged"
                else "expired" if row["state"] == "expired"
                else "open"
            )
            if state == "acknowledged" and row["acknowledged_at"]:
                created = _parse_time(row["created_at"])
                acknowledged = _parse_time(row["acknowledged_at"])
                if created is not None and acknowledged is not None:
                    hard["prepare_to_close_wall_seconds"] = round(
                        max(0.0, (acknowledged - created).total_seconds()),
                        3,
                    )
            inserted = _insert_backfill(
                db,
                project=project,
                source_kind="delivery",
                source_id=row["delivery_id"],
                delivery_id=row["delivery_id"],
                receiver_id=row["receiver_id"],
                route="philip_v13",
                task_class=classify_task(task) if task else "unknown",
                task_digest=row["task_digest"],
                state=state,
                started_at=_normalized_time(row["created_at"]),
                closed_at=(
                    _normalized_time(row["acknowledged_at"])
                    if row["acknowledged_at"] else
                    _normalized_time(row["expires_at"])
                    if state == "expired" else None
                ),
                expires_at=_normalized_time(row["expires_at"]),
                hard=hard,
                provenance={
                    "origin": "backfill_delivery",
                    "hard_measured": {
                        "delivery_bytes":
                            "evidence_deliveries.payload_json.metrics",
                        "acknowledgement":
                            "evidence_deliveries.state",
                        "local_runtime_ms": None,
                    },
                    "estimated": {"tokens": TOKEN_ESTIMATOR,
                                  "time": TIME_ESTIMATOR},
                    "evidence_content_stored": False,
                },
                include_snapshot_estimate=False,
            )
            counts["deliveries"] += int(inserted)
            if not inserted and state in {"acknowledged", "expired"}:
                db.execute(
                    """UPDATE savings_measurements
                       SET state=?,closed_at=COALESCE(closed_at,?)
                       WHERE project=? AND source_kind='delivery'
                         AND source_id=? AND state='open'""",
                    (
                        state,
                        _normalized_time(
                            row["acknowledged_at"] or row["expires_at"]
                        ),
                        project,
                        row["delivery_id"],
                    ),
                )
        packs = db.execute(
            """SELECT cp.* FROM context_packs cp
               LEFT JOIN savings_measurements sm
                 ON sm.project=cp.project
                AND sm.source_kind='context_pack'
                AND sm.source_id=cp.pack_id
               WHERE cp.project=? AND sm.measurement_id IS NULL
               ORDER BY cp.created_at""",
            (project,),
        ).fetchall()
        for row in packs:
            candidate = _nonnegative_int(row["candidate_bytes"])
            transmitted = _nonnegative_int(row["transmitted_bytes"])
            hard = {
                "measurement_scope": "legacy_context_pack_generated",
                "candidate_bytes": candidate,
                "full_bytes": candidate,
                "selected_bytes": _nonnegative_int(row["selected_bytes"]),
                "transmitted_bytes": transmitted,
                "suppressed_bytes": (
                    max(0, candidate - transmitted)
                    if candidate is not None and transmitted is not None
                    else None
                ),
                "full_fragment_count": None,
                "patch_fragment_count": None,
                "reference_fragment_count": None,
                "local_runtime_ms": None,
                "workflow": {
                    "request_count": None,
                    "followup_count": None,
                    "rework_count": None,
                },
                "quality": {
                    "tests_passed": None,
                    "acceptance_criteria_passed": None,
                },
                "external": {
                    field: None for field in sorted(EXTERNAL_FIELDS)
                },
            }
            counts["context_packs"] += int(_insert_backfill(
                db,
                project=project,
                source_kind="context_pack",
                source_id=row["pack_id"],
                delivery_id=None,
                receiver_id=None,
                route="legacy_context_pack",
                task_class=classify_task(row["question"]),
                task_digest=_digest(row["question"]),
                state="historical",
                started_at=_normalized_time(row["created_at"]),
                closed_at=_normalized_time(row["created_at"]),
                expires_at=None,
                hard=hard,
                provenance={
                    "origin": "backfill_context_pack",
                    "confirmation": None,
                    "hard_measured": {
                        "bytes": "context_packs columns",
                        "actual_ai_tokens": None,
                        "actual_wall_time": None,
                    },
                    "estimated": {"tokens": TOKEN_ESTIMATOR,
                                  "time": TIME_ESTIMATOR},
                    "evidence_content_stored": False,
                },
                include_snapshot_estimate=False,
            ))
        runs = db.execute(
            """SELECT r.id,r.kind,r.started_at,r.duration_ms,r.summary_json
               FROM runs r
               LEFT JOIN savings_measurements sm
                 ON sm.project=r.project
                AND sm.source_kind=('run:' || r.kind)
                AND sm.source_id=CAST(r.id AS TEXT)
               WHERE r.project=? AND r.kind IN
                 ('index','context_followup','verification')
                 AND sm.measurement_id IS NULL
               ORDER BY r.id""",
            (project,),
        ).fetchall()
        for row in runs:
            summary = _json(row["summary_json"])
            hard: dict[str, Any] = {
                "measurement_scope": "legacy_local_run",
                "candidate_bytes": None,
                "full_bytes": None,
                "transmitted_bytes": None,
                "suppressed_bytes": None,
                "local_runtime_ms": _nonnegative_int(row["duration_ms"]),
                "workflow": {
                    "request_count": None,
                    "followup_count": (
                        1 if row["kind"] == "context_followup" else None
                    ),
                    "rework_count": None,
                },
                "quality": {
                    "tests_passed": (
                        bool(summary.get("passed"))
                        if row["kind"] == "verification"
                        and "passed" in summary else None
                    ),
                    "acceptance_criteria_passed": None,
                },
                "external": {
                    field: None for field in sorted(EXTERNAL_FIELDS)
                },
            }
            if row["kind"] == "index":
                hard["snapshot"] = {
                    "reused": (
                        bool(summary.get("snapshot_reused"))
                        if "snapshot_reused" in summary else None
                    ),
                    "cache_hits": _nonnegative_int(
                        summary.get("cache_hits")
                    ),
                    "files_scanned": _nonnegative_int(
                        summary.get("files_scanned")
                    ),
                    "publication_avoided": _nonnegative_int(
                        summary.get("publication_avoided")
                    ),
                }
                # ``bytes_reused`` is an observed local quantity.  Its token
                # conversion is deliberately reported only in ``potential``.
                hard["repository_reread_bytes_avoided"] = (
                    _nonnegative_int(summary.get("bytes_reused"))
                )
            counts["runs"] += int(_insert_backfill(
                db,
                project=project,
                source_kind=f"run:{row['kind']}",
                source_id=str(row["id"]),
                delivery_id=None,
                receiver_id=None,
                route="legacy_local",
                task_class=(
                    "indexing" if row["kind"] == "index"
                    else "testing" if row["kind"] == "verification"
                    else "followup"
                ),
                task_digest=None,
                state="historical",
                started_at=_normalized_time(row["started_at"]),
                closed_at=_normalized_time(row["started_at"]),
                expires_at=None,
                hard=hard,
                provenance={
                    "origin": "backfill_run",
                    "run_kind": row["kind"],
                    "hard_measured": {
                        "local_runtime_ms": "runs.duration_ms",
                        "summary_fields": "runs.summary_json",
                    },
                    "estimated": {
                        "tokens": TOKEN_ESTIMATOR,
                        "time": TIME_ESTIMATOR,
                    },
                    "evidence_content_stored": False,
                },
                include_snapshot_estimate=row["kind"] == "index",
            ))
    return counts


def backfill_all_savings() -> dict[str, dict[str, int]]:
    with connect() as db:
        projects = [
            row["name"]
            for row in db.execute(
                "SELECT name FROM projects ORDER BY name"
            ).fetchall()
        ]
    return {
        project: backfill_savings(project) for project in projects
    }


def record_investment(
    project: str, values: dict[str, Any]
) -> dict[str, Any]:
    if not isinstance(values, dict) or not set(values) <= INVESTMENT_FIELDS:
        raise ValueError("savings investment contains unknown fields")
    development_hours = _nonnegative_float(values.get("development_hours"))
    development_cost = _nonnegative_float(values.get("development_cost"))
    labor_value = _nonnegative_float(values.get("labor_value_per_hour"))
    currency = values.get("currency")
    if currency is not None and (
        not isinstance(currency, str)
        or not re.fullmatch(r"[A-Z]{3}", currency)
    ):
        raise ValueError("currency must be a three-letter uppercase code")
    source = values.get("source", "user_provided")
    if source not in {"user_provided", "owner_record", "imported_budget"}:
        raise ValueError(
            "source must be user_provided, owner_record, or imported_budget"
        )
    if development_hours is None and development_cost is None:
        raise ValueError("development_hours or development_cost is required")
    updated_at = _iso(_utcnow())
    with connect() as db:
        db.execute(
            """INSERT INTO savings_investments(
               project,development_hours,development_cost,currency,
               labor_value_per_hour,source,updated_at)
               VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(project) DO UPDATE SET
                 development_hours=excluded.development_hours,
                 development_cost=excluded.development_cost,
                 currency=excluded.currency,
                 labor_value_per_hour=excluded.labor_value_per_hour,
                 source=excluded.source,
                 updated_at=excluded.updated_at""",
            (
                project, development_hours, development_cost, currency,
                labor_value, source, updated_at,
            ),
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "project": project,
        "development_hours": development_hours,
        "development_cost": development_cost,
        "currency": currency,
        "labor_value_per_hour": labor_value,
        "source": source,
        "updated_at": updated_at,
    }


def _counterfactual(
    project: str | None,
    *,
    since: datetime | None = None,
) -> dict[str, Any] | None:
    with connect() as db:
        if project is None:
            rows = db.execute(
                """SELECT project,started_at,summary_json FROM runs
                   WHERE kind='experiment' ORDER BY id DESC"""
            ).fetchall()
        else:
            rows = db.execute(
                """SELECT project,started_at,summary_json FROM runs
                   WHERE project=? AND kind='experiment' ORDER BY id DESC""",
                (project,),
            ).fetchall()
    groups: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    for row in rows:
        if since is not None:
            started = _parse_time(row["started_at"])
            if started is None or started < since:
                continue
        record = _json(row["summary_json"])
        digest = record.get("task_contract_digest")
        route = record.get("route")
        if not digest or not route:
            continue
        key = (str(row["project"]), str(digest))
        groups.setdefault(key, {}).setdefault(str(route), record)
    comparisons = []
    for (project_name, digest), routes in groups.items():
        if "without_tsumu" not in routes or len(routes) < 2:
            continue
        values = {
            route: {
                "total_input_tokens": record.get("total_input_tokens"),
                "total_output_tokens": record.get("total_output_tokens"),
                "elapsed_seconds": record.get("elapsed_seconds"),
            }
            for route, record in sorted(routes.items())
        }
        target_route = next(
            (
                candidate
                for candidate in (
                    "philip_v14", "philip_v13", "philip_v1",
                    "tsumu_v04", "tsumu_v03",
                )
                if candidate in values
            ),
            sorted(
                route for route in values if route != "without_tsumu"
            )[-1],
        )
        baseline = values["without_tsumu"]
        target = values[target_route]
        baseline_record = routes["without_tsumu"]
        target_record = routes[target_route]
        target_passed = (
            target_record.get("tests_passed") is True
            and target_record.get("acceptance_criteria_passed") is True
        )
        baseline_quality = target_quality = None
        try:
            if baseline_record.get("quality_score") is not None:
                baseline_quality = float(baseline_record["quality_score"])
            if target_record.get("quality_score") is not None:
                target_quality = float(target_record["quality_score"])
        except (TypeError, ValueError):
            baseline_quality = target_quality = None
        quality_not_lower = (
            target_quality >= baseline_quality
            if baseline_quality is not None and target_quality is not None
            else True
        )
        quality_verified = target_passed and quality_not_lower
        elapsed_saved = (
            float(baseline["elapsed_seconds"]) - float(target["elapsed_seconds"])
            if baseline["elapsed_seconds"] is not None
            and target["elapsed_seconds"] is not None else None
        )
        baseline_tokens = (
            int(baseline["total_input_tokens"])
            + int(baseline["total_output_tokens"])
            if baseline["total_input_tokens"] is not None
            and baseline["total_output_tokens"] is not None else None
        )
        target_tokens = (
            int(target["total_input_tokens"])
            + int(target["total_output_tokens"])
            if target["total_input_tokens"] is not None
            and target["total_output_tokens"] is not None else None
        )
        comparisons.append({
            "project": project_name,
            "task_contract_digest": digest,
            "route_count": len(values),
            "routes": values,
            "baseline_route": "without_tsumu",
            "target_route": target_route,
            "actual_elapsed_seconds_saved": elapsed_saved,
            "actual_input_tokens_saved": (
                int(baseline["total_input_tokens"])
                - int(target["total_input_tokens"])
                if baseline["total_input_tokens"] is not None
                and target["total_input_tokens"] is not None else None
            ),
            "actual_output_tokens_saved": (
                int(baseline["total_output_tokens"])
                - int(target["total_output_tokens"])
                if baseline["total_output_tokens"] is not None
                and target["total_output_tokens"] is not None else None
            ),
            "actual_tokens_saved": (
                baseline_tokens - target_tokens
                if baseline_tokens is not None and target_tokens is not None
                else None
            ),
            "quality_verified": quality_verified,
            "quality_verification": {
                "tests_passed": target_record.get("tests_passed"),
                "acceptance_criteria_passed":
                    target_record.get("acceptance_criteria_passed"),
                "baseline_quality_score": baseline_quality,
                "target_quality_score": target_quality,
                "quality_not_lower": quality_not_lower,
            },
            "source": "same_task_contract_actual_experiments",
        })
    if not comparisons:
        return None
    return {
        "comparison_count": len(comparisons),
        "comparisons": comparisons,
        "actual_elapsed_seconds_saved": _sum_known([
            item["actual_elapsed_seconds_saved"] for item in comparisons
        ]),
        "actual_input_tokens_saved": _sum_known([
            item["actual_input_tokens_saved"] for item in comparisons
        ]),
        "actual_output_tokens_saved": _sum_known([
            item["actual_output_tokens_saved"] for item in comparisons
        ]),
        "actual_tokens_saved": _sum_known([
            item["actual_tokens_saved"] for item in comparisons
        ]),
        "quality_verified_comparison_count": sum(
            item["quality_verified"] for item in comparisons
        ),
        "verified_actual_elapsed_seconds_saved": _sum_known([
            item["actual_elapsed_seconds_saved"]
            for item in comparisons if item["quality_verified"]
        ]),
        "verified_actual_tokens_saved": _sum_known([
            item["actual_tokens_saved"]
            for item in comparisons if item["quality_verified"]
        ]),
        "estimated_values_included": False,
    }


def configure_cycle(
    *,
    version: str,
    codename: str,
    development_tokens: int | None = None,
    development_seconds: float | None = None,
    token_multiplier: float = 2.0,
    time_multiplier: float = 2.0,
) -> dict[str, Any]:
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("version must use semantic version form")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}", codename):
        raise ValueError("codename must be a short identifier")
    tokens = _nonnegative_int(development_tokens)
    seconds = _nonnegative_float(development_seconds)
    if development_tokens is not None and tokens is None:
        raise ValueError("development_tokens must be non-negative or null")
    if development_seconds is not None and seconds is None:
        raise ValueError("development_seconds must be non-negative or null")
    if tokens == 0 or seconds == 0:
        raise ValueError("development cost values must be greater than zero")
    token_factor = _nonnegative_float(token_multiplier)
    time_factor = _nonnegative_float(time_multiplier)
    if token_factor is None or token_factor < 1:
        raise ValueError("token_multiplier must be at least 1")
    if time_factor is None or time_factor < 1:
        raise ValueError("time_multiplier must be at least 1")
    cycle_id = f"philip-{version.rsplit('.', 1)[0]}-{codename.lower()}"
    now_time = _utcnow()
    now = _iso(now_time)
    # SQLite run timestamps have one-second precision. Align the cycle boundary
    # so experiments recorded in the same second are not incorrectly excluded.
    started_at = _iso(now_time.replace(microsecond=0))
    with connect() as db:
        db.execute(
            """INSERT INTO improvement_cycles(
               cycle_id,version,codename,state,development_tokens,
               development_seconds,token_multiplier,time_multiplier,
               started_at,updated_at)
               VALUES(?,?,?,'active',?,?,?,?,?,?)
               ON CONFLICT(version) DO UPDATE SET
                 codename=excluded.codename,
                 development_tokens=excluded.development_tokens,
                 development_seconds=excluded.development_seconds,
                 token_multiplier=excluded.token_multiplier,
                 time_multiplier=excluded.time_multiplier,
                 state='active',
                 eligible_at=NULL,
                 notified_at=NULL,
                 notification_acknowledged_at=NULL,
                 updated_at=excluded.updated_at""",
            (
                cycle_id, version, codename, tokens, seconds,
                token_factor, time_factor, started_at, now,
            ),
        )
    return cycle_status(version=version)


def _ensure_current_cycle() -> None:
    with connect() as db:
        exists = db.execute(
            "SELECT 1 FROM improvement_cycles WHERE version=?",
            (CURRENT_CYCLE["version"],),
        ).fetchone()
    if exists is None:
        configure_cycle(
            version=CURRENT_CYCLE["version"],
            codename=CURRENT_CYCLE["codename"],
        )


def _release_gate(
    cycle: dict[str, Any],
    counterfactual: dict[str, Any] | None,
    provisional: dict[str, Any] | None = None,
) -> dict[str, Any]:
    development_tokens = _nonnegative_int(cycle["development_tokens"])
    development_seconds = _nonnegative_float(
        cycle["development_seconds"]
    )
    token_multiplier = float(cycle["token_multiplier"])
    time_multiplier = float(cycle["time_multiplier"])
    saved_tokens = (
        counterfactual.get("verified_actual_tokens_saved")
        if counterfactual is not None else None
    )
    saved_seconds = (
        counterfactual.get("verified_actual_elapsed_seconds_saved")
        if counterfactual is not None else None
    )
    token_target = (
        round(development_tokens * token_multiplier)
        if development_tokens is not None else None
    )
    time_target = (
        round(development_seconds * time_multiplier, 3)
        if development_seconds is not None else None
    )
    token_ratio = (
        round(float(saved_tokens) / development_tokens, 4)
        if saved_tokens is not None
        and development_tokens not in (None, 0) else None
    )
    time_ratio = (
        round(float(saved_seconds) / development_seconds, 4)
        if saved_seconds is not None
        and development_seconds not in (None, 0) else None
    )
    provisional_tokens = (
        provisional.get("estimated_input_tokens_saved")
        if provisional is not None else None
    )
    provisional_time_range = (
        provisional.get("estimated_time_saved_seconds_range")
        if provisional is not None else None
    )
    provisional_seconds = (
        provisional_time_range[0]
        if isinstance(provisional_time_range, list)
        and len(provisional_time_range) == 2 else None
    )
    provisional_token_ratio = (
        round(float(provisional_tokens) / development_tokens, 4)
        if provisional_tokens is not None
        and development_tokens not in (None, 0) else None
    )
    provisional_time_ratio = (
        round(float(provisional_seconds) / development_seconds, 4)
        if provisional_seconds is not None
        and development_seconds not in (None, 0) else None
    )
    provisional_known = all(
        value is not None
        for value in (
            development_tokens, development_seconds,
            provisional_tokens, provisional_seconds,
        )
    )
    provisional_eligible = (
        bool(
            float(provisional_tokens) >= float(token_target)
            and float(provisional_seconds) >= float(time_target)
        )
        if provisional_known else None
    )
    known = all(
        value is not None
        for value in (
            development_tokens, development_seconds,
            saved_tokens, saved_seconds,
        )
    )
    eligible = (
        bool(
            float(saved_tokens) >= float(token_target)
            and float(saved_seconds) >= float(time_target)
        )
        if known else None
    )
    reasons = []
    if development_tokens is None or development_seconds is None:
        reasons.append("development_cost_not_recorded")
    if saved_tokens is None or saved_seconds is None:
        reasons.append("matched_actual_baseline_not_available")
    if eligible is False:
        if token_ratio is not None and token_ratio < token_multiplier:
            reasons.append("token_recovery_below_threshold")
        if time_ratio is not None and time_ratio < time_multiplier:
            reasons.append("time_recovery_below_threshold")
    recovery_status = (
        "verified_reached" if eligible is True
        else "forecast_reached" if provisional_eligible is True
        else "measurement_setup_required"
        if development_tokens is None or development_seconds is None
        else "collecting"
    )
    safe_budget = {
        "tokens": (
            min(
                development_tokens,
                max(0, int(float(saved_tokens) / token_multiplier)),
            )
            if eligible else 0 if eligible is False else None
        ),
        "seconds": (
            round(
                min(
                    development_seconds,
                    max(0.0, float(saved_seconds) / time_multiplier),
                ),
                3,
            )
            if eligible else 0 if eligible is False else None
        ),
        "policy": (
            "at most one development-cost unit after twofold recovery"
        ),
    }
    return {
        "cycle_id": cycle["cycle_id"],
        "version": cycle["version"],
        "codename": cycle["codename"],
        "policy": {
            "token_multiplier": token_multiplier,
            "time_multiplier": time_multiplier,
            "both_required": True,
            "estimated_values_can_unlock": False,
            "quality_must_be_verified": True,
            "automatic_development_start": False,
        },
        "development_cost": {
            "tokens": development_tokens,
            "seconds": development_seconds,
        },
        "verified_savings": {
            "tokens": saved_tokens,
            "seconds": saved_seconds,
            "comparison_count": (
                counterfactual.get("quality_verified_comparison_count")
                if counterfactual is not None else 0
            ),
        },
        "provisional_savings": {
            "estimated_input_tokens": provisional_tokens,
            "estimated_time_seconds_range": provisional_time_range,
            "potential_repository_reread_tokens_avoided": (
                provisional.get(
                    "potential_repository_reread_tokens_avoided"
                )
                if provisional is not None else None
            ),
            "measurement_count": (
                provisional.get("measurement_count")
                if provisional is not None else 0
            ),
            "basis": (
                provisional.get("basis")
                if provisional is not None else []
            ),
            "informational_basis": (
                provisional.get("informational_basis")
                if provisional is not None else []
            ),
            "can_unlock": False,
        },
        "targets": {
            "tokens": token_target,
            "seconds": time_target,
        },
        "recovery_ratio": {
            "tokens": token_ratio,
            "time": time_ratio,
        },
        "provisional_recovery_ratio": {
            "tokens": provisional_token_ratio,
            "time_lower_bound": provisional_time_ratio,
        },
        "provisional_twofold_recovery_reached": provisional_eligible,
        "recovery_status": recovery_status,
        "next_minor_update_recommended": eligible,
        "reasons": reasons,
        "safe_reinvestment_budget": safe_budget,
        "evaluation_load": "on_demand_sql_only",
    }


def _provisional_savings_since(started_at: str) -> dict[str, Any]:
    """Return labelled estimates without weakening the verified gate."""
    with connect() as db:
        measurement_rows = db.execute(
            """SELECT source_kind,estimated_json
               FROM savings_measurements
               WHERE datetime(started_at)>=datetime(?)
                 AND (
                   state IN ('acknowledged','finished')
                   OR source_kind='run:index'
                 )""",
            (started_at,),
        ).fetchall()
        index_rows = db.execute(
            """SELECT summary_json FROM runs
               WHERE kind='index' AND datetime(started_at)>=datetime(?)""",
            (started_at,),
        ).fetchall()
    token_estimates: list[Any] = []
    time_ranges: list[list[Any]] = []
    for row in measurement_rows:
        estimated = _json(row["estimated_json"])
        if row["source_kind"] != "run:index":
            token_estimates.append(
                estimated.get("estimated_saved_input_tokens")
            )
        value = estimated.get("estimated_total_avoidance_seconds_range")
        if isinstance(value, list) and len(value) == 2:
            time_ranges.append(value)
    reused_bytes = _sum_known([
        _nonnegative_int(_json(row["summary_json"]).get("bytes_reused"))
        for row in index_rows
    ])
    index_tokens = (
        int(reused_bytes) // TOKEN_ESTIMATOR["bytes_per_token"]
        if reused_bytes is not None else None
    )
    tokens = _sum_known(token_estimates)
    return {
        "estimated_input_tokens_saved": (
            int(tokens) if tokens is not None else None
        ),
        "estimated_time_saved_seconds_range": (
            [
                round(sum(float(value[0]) for value in time_ranges), 3),
                round(sum(float(value[1]) for value in time_ranges), 3),
            ]
            if time_ranges else None
        ),
        "potential_repository_reread_tokens_avoided": index_tokens,
        "measurement_count": len(measurement_rows),
        "basis": [
            "versioned_delivery_estimates",
        ],
        "informational_basis": ["index_bytes_reused_counterfactual"],
        "confidence": "provisional",
        "actual_values": False,
        "can_unlock": False,
    }


def cycle_status(*, version: str | None = None) -> dict[str, Any]:
    with connect() as db:
        if version is None:
            row = db.execute(
                """SELECT * FROM improvement_cycles
                   ORDER BY started_at DESC LIMIT 1"""
            ).fetchone()
        else:
            row = db.execute(
                "SELECT * FROM improvement_cycles WHERE version=?",
                (version,),
            ).fetchone()
    if row is None:
        return {
            "schema_version": SCHEMA_VERSION,
            "schema_compatibility": SCHEMA_COMPATIBILITY,
            "cycle": None,
            "next_minor_update_recommended": None,
            "reasons": ["improvement_cycle_not_configured"],
        }
    cycle = dict(row)
    counterfactual = _counterfactual(
        None, since=_parse_time(cycle["started_at"])
    )
    provisional = _provisional_savings_since(cycle["started_at"])
    return {
        "schema_version": SCHEMA_VERSION,
        "schema_compatibility": SCHEMA_COMPATIBILITY,
        "cycle": cycle,
        "gate": _release_gate(cycle, counterfactual, provisional),
    }


def notification_check(*, notify: bool = True) -> dict[str, Any]:
    _ensure_current_cycle()
    status = cycle_status()
    cycle = status.get("cycle")
    gate = status.get("gate") or {}
    if cycle is None:
        return {
            "schema_version": SCHEMA_VERSION,
            "checked": True,
            "notification_sent": False,
            "reason": "improvement_cycle_not_configured",
        }
    now = _iso(_utcnow())
    now_time = _parse_time(now) or _utcnow()
    eligible = gate.get("next_minor_update_recommended")
    forecast_eligible = gate.get("provisional_twofold_recovery_reached")
    setup_required = gate.get("recovery_status") == (
        "measurement_setup_required"
    )
    notification_kind = (
        "verified_recovery" if eligible is True
        else "provisional_recovery" if forecast_eligible is True
        else "measurement_setup_required" if setup_required
        else None
    )
    already_notified = cycle.get("notified_at") is not None
    acknowledged = cycle.get("notification_acknowledged_at") is not None
    previous_notification = _parse_time(cycle.get("notified_at"))
    repeat_due = (
        previous_notification is None
        or now_time - previous_notification >= timedelta(hours=24)
    )
    sent = False
    error = None
    if notification_kind and not acknowledged and repeat_due and notify:
        if sys.platform != "darwin":
            error = "macos_notification_unavailable"
        else:
            message = {
                "verified_recovery": (
                    "実測でトークンと時間を2倍回収しました。"
                    "次の更新を検討できます。"
                ),
                "provisional_recovery": (
                    "推定でトークンと時間を2倍回収しました。"
                    "正式判定には実測確認が必要です。"
                ),
                "measurement_setup_required": (
                    "2倍回収の判定に必要な開発トークンと"
                    "開発時間が未登録です。"
                ),
            }[notification_kind]
            try:
                subprocess.run(
                    [
                        "osascript", "-e",
                        f'display notification "{message}" '
                        f'with title "Philip {cycle["codename"]}"',
                    ],
                    check=True,
                    capture_output=True,
                    timeout=5,
                )
                sent = True
            except (OSError, subprocess.SubprocessError) as exc:
                error = type(exc).__name__
    with connect() as db:
        db.execute(
            """UPDATE improvement_cycles
               SET state=CASE WHEN ?=1 THEN 'eligible' ELSE state END,
                   last_checked_at=?,
                   eligible_at=CASE
                     WHEN ?=1 THEN COALESCE(eligible_at,?)
                     ELSE eligible_at END,
                   notified_at=CASE
                     WHEN ?=1 THEN ?
                     ELSE notified_at END,
                   updated_at=?
               WHERE cycle_id=?""",
            (
                int(eligible is True), now, int(eligible is True), now,
                int(sent), now, now, cycle["cycle_id"],
            ),
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "checked": True,
        "cycle_id": cycle["cycle_id"],
        "next_minor_update_recommended": eligible,
        "provisional_twofold_recovery_reached": forecast_eligible,
        "notification_kind": notification_kind,
        "notification_sent": sent,
        "already_notified": already_notified,
        "notification_acknowledged": acknowledged,
        "repeat_due": repeat_due,
        "repeat_interval_hours": 24,
        "error": error,
        "checked_at": now,
        "evaluation_load": "on_demand_sql_only",
    }


def acknowledge_notification(
    *, version: str | None = None
) -> dict[str, Any]:
    _ensure_current_cycle()
    now = _iso(_utcnow())
    with connect() as db:
        if version is None:
            row = db.execute(
                """SELECT * FROM improvement_cycles
                   ORDER BY started_at DESC LIMIT 1"""
            ).fetchone()
        else:
            row = db.execute(
                "SELECT * FROM improvement_cycles WHERE version=?",
                (version,),
            ).fetchone()
        if row is None:
            raise ValueError("improvement cycle is not configured")
        db.execute(
            """UPDATE improvement_cycles
               SET notification_acknowledged_at=?,updated_at=?
               WHERE cycle_id=?""",
            (now, now, row["cycle_id"]),
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "cycle_id": row["cycle_id"],
        "notification_acknowledged": True,
        "acknowledged_at": now,
    }


def install_notification_schedule(
    *, interval_hours: int = 3
) -> dict[str, Any]:
    if sys.platform != "darwin":
        raise ValueError("notification schedule is supported on macOS")
    if not 1 <= int(interval_hours) <= 24:
        raise ValueError("interval_hours must be between 1 and 24")
    executable = shutil.which("philip")
    if executable is None:
        raise ValueError("philip executable is not available on PATH")
    home = Path.home()
    launch_agents = home / "Library" / "LaunchAgents"
    logs = home / "Library" / "Logs" / "Philip"
    launch_agents.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    label = "com.philip.savings-gate"
    destination = launch_agents / f"{label}.plist"
    payload = {
        "Label": label,
        "ProgramArguments": [
            executable, "savings", "notify", "check", "--json",
        ],
        "RunAtLoad": True,
        "StartInterval": int(interval_hours) * 3600,
        "ProcessType": "Background",
        "LowPriorityIO": True,
        "StandardOutPath": str(logs / "savings-gate.log"),
        "StandardErrorPath": str(logs / "savings-gate-error.log"),
    }
    temporary = destination.with_suffix(".plist.tmp")
    temporary.write_bytes(plistlib.dumps(payload, sort_keys=True))
    temporary.chmod(0o600)
    os.replace(temporary, destination)
    domain = f"gui/{os.getuid()}"
    subprocess.run(
        ["launchctl", "bootout", domain, str(destination)],
        check=False,
        capture_output=True,
        timeout=5,
    )
    loaded = subprocess.run(
        ["launchctl", "bootstrap", domain, str(destination)],
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )
    if loaded.returncode:
        raise OSError(
            "launchd could not load the Philip savings schedule"
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "installed": True,
        "label": label,
        "interval_hours": int(interval_hours),
        "run_at_load": True,
        "low_priority_io": True,
        "plist": str(destination),
        "repository_scans": False,
        "ai_started": False,
    }


def _sum_known(values: list[Any]) -> int | float | None:
    present = [value for value in values if value is not None]
    return sum(present) if present else None


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    delivery_rows = [
        row for row in rows if row["source_kind"] == "delivery"
    ]
    confirmed = [
        row for row in delivery_rows if row["state"] in CONFIRMED_STATES
    ]
    historical_context = [
        row for row in rows if row["source_kind"] == "context_pack"
    ]
    index_rows = [
        row for row in rows if row["source_kind"] == "run:index"
    ]
    states: dict[str, int] = {}
    sources: dict[str, int] = {}
    for row in rows:
        states[row["state"]] = states.get(row["state"], 0) + 1
        sources[row["source_kind"]] = sources.get(row["source_kind"], 0) + 1

    def hard_values(selected: list[dict[str, Any]], field: str) -> list[Any]:
        return [row["hard"].get(field) for row in selected]

    candidate = _sum_known(hard_values(confirmed, "candidate_bytes")) or 0
    full = _sum_known(hard_values(confirmed, "full_bytes")) or 0
    transmitted = _sum_known(
        hard_values(confirmed, "transmitted_bytes")
    ) or 0
    suppressed = max(0, full - transmitted)
    estimated_tokens = _sum_known([
        row["estimated"].get("estimated_saved_input_tokens")
        for row in confirmed
    ])
    estimate_rows = [*confirmed, *index_rows]
    time_ranges = [
        row["estimated"].get("estimated_total_avoidance_seconds_range")
        for row in estimate_rows
    ]
    time_ranges = [
        value for value in time_ranges
        if isinstance(value, list) and len(value) == 2
    ]
    external_rows = [row["hard"].get("external") or {} for row in confirmed]
    workflow_rows = [row["hard"].get("workflow") or {} for row in confirmed]
    quality_rows = [row["hard"].get("quality") or {} for row in confirmed]
    evidence_coverage: dict[str, int] = {}
    for quality in quality_rows:
        value = quality.get("evidence_coverage")
        if value is not None:
            evidence_coverage[str(value)] = (
                evidence_coverage.get(str(value), 0) + 1
            )
    quality_scores = [
        item.get("quality_score") for item in external_rows
        if item.get("quality_score") is not None
    ]
    historical_candidate = _sum_known(
        hard_values(historical_context, "candidate_bytes")
    ) or 0
    historical_transmitted = _sum_known(
        hard_values(historical_context, "transmitted_bytes")
    ) or 0
    repository_reread_bytes = _sum_known([
        _nonnegative_int(
            row["hard"].get("repository_reread_bytes_avoided")
        )
        for row in index_rows
    ])
    basis_counts: dict[str, int] = {}
    for row in estimate_rows:
        for basis in row["estimated"].get("basis") or []:
            basis_counts[basis] = basis_counts.get(basis, 0) + 1
    result = {
        "measurement_count": len(rows),
        "delivery_measurement_count": len(delivery_rows),
        "confirmed_delivery_count": len(confirmed),
        "states": states,
        "source_counts": sources,
        "coverage": {
            "confirmed_delivery_ratio": (
                round(len(confirmed) / len(delivery_rows), 4)
                if delivery_rows else None
            ),
            "external_token_measurements": sum(
                item.get("total_input_tokens") is not None
                or item.get("total_output_tokens") is not None
                for item in external_rows
            ),
            "external_elapsed_measurements": sum(
                item.get("task_elapsed_seconds") is not None
                for item in external_rows
            ),
            "tests_measurements": sum(
                item.get("tests_passed") is not None
                for item in quality_rows
            ),
            "criteria_measurements": sum(
                item.get("acceptance_criteria_passed") is not None
                for item in quality_rows
            ),
            "historical_generated_unconfirmed": len(historical_context),
        },
        "hard_measured": {
            "candidate_bytes": int(candidate),
            "full_bytes": int(full),
            "transmitted_bytes": int(transmitted),
            "suppressed_bytes": int(suppressed),
            "reduction_rate": (
                round(suppressed / full, 4) if full else None
            ),
            "delivery_reuse": {
                "full_fragment_count": int(
                    _sum_known(hard_values(
                        confirmed, "full_fragment_count"
                    )) or 0
                ),
                "patch_fragment_count": int(
                    _sum_known(hard_values(
                        confirmed, "patch_fragment_count"
                    )) or 0
                ),
                "reference_fragment_count": int(
                    _sum_known(hard_values(
                        confirmed, "reference_fragment_count"
                    )) or 0
                ),
                "prepare_attempt_count": int(
                    _sum_known(hard_values(
                        confirmed, "prepare_attempt_count"
                    )) or 0
                ),
                "delivery_cache_hit_count": int(
                    _sum_known(hard_values(
                        confirmed, "delivery_cache_hit_count"
                    )) or 0
                ),
            },
            "snapshot_reuse": {
                "index_run_count": len(index_rows),
                "reused_run_count": sum(
                    bool((row["hard"].get("snapshot") or {}).get("reused"))
                    for row in index_rows
                ),
                "cache_hits": int(_sum_known([
                    (row["hard"].get("snapshot") or {}).get("cache_hits")
                    for row in index_rows
                ]) or 0),
                "publication_avoided": int(_sum_known([
                    (row["hard"].get("snapshot") or {}).get(
                        "publication_avoided"
                    )
                    for row in index_rows
                ]) or 0),
                "repository_reread_bytes_avoided": (
                    int(repository_reread_bytes)
                    if repository_reread_bytes is not None else None
                ),
            },
            "local_runtime_ms": _sum_known(
                hard_values(confirmed, "local_runtime_ms")
            ),
            "prepare_to_close_wall_seconds": _sum_known(
                hard_values(confirmed, "prepare_to_close_wall_seconds")
            ),
            "external_task_elapsed_seconds": _sum_known([
                item.get("task_elapsed_seconds") for item in external_rows
            ]),
            "total_input_tokens": _sum_known([
                item.get("total_input_tokens") for item in external_rows
            ]),
            "total_output_tokens": _sum_known([
                item.get("total_output_tokens") for item in external_rows
            ]),
            "request_count": _sum_known([
                item.get("request_count") for item in workflow_rows
            ]),
            "followup_count": _sum_known([
                item.get("followup_count") for item in workflow_rows
            ]),
            "rework_count": _sum_known([
                item.get("rework_count") for item in workflow_rows
            ]),
            "final_review_findings": _sum_known([
                item.get("final_review_findings") for item in external_rows
            ]),
            "quality_score_average": (
                round(sum(quality_scores) / len(quality_scores), 4)
                if quality_scores else None
            ),
            "evidence_coverage_counts": evidence_coverage,
            "quality_gate_passed_count": sum(
                item.get("quality_gate_passed") is True
                for item in quality_rows
            ),
            "quality_gate_failed_count": sum(
                item.get("quality_gate_passed") is False
                for item in quality_rows
            ),
            "tests_passed_count": sum(
                item.get("tests_passed") is True for item in quality_rows
            ),
            "tests_failed_count": sum(
                item.get("tests_passed") is False for item in quality_rows
            ),
            "criteria_passed_count": sum(
                item.get("acceptance_criteria_passed") is True
                for item in quality_rows
            ),
            "criteria_failed_count": sum(
                item.get("acceptance_criteria_passed") is False
                for item in quality_rows
            ),
            "historical_generated": {
                "context_pack_count": len(historical_context),
                "candidate_bytes": int(historical_candidate),
                "transmitted_bytes": int(historical_transmitted),
                "confirmation": None,
            },
        },
        "estimated": {
            "token_estimator": TOKEN_ESTIMATOR,
            "estimated_saved_input_tokens": (
                int(estimated_tokens)
                if estimated_tokens is not None else None
            ),
            "time_estimator": TIME_ESTIMATOR,
            "estimated_time_saved_seconds_range": (
                [
                    round(sum(value[0] for value in time_ranges), 3),
                    round(sum(value[1] for value in time_ranges), 3),
                ]
                if time_ranges else None
            ),
            "basis_counts": basis_counts,
            "actual_ab_time_comparison_used": False,
        },
    }
    return result


def _measurement_breakdown(
    aggregate: dict[str, Any],
    counterfactual: dict[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    """Return mutually exclusive labels for report display and policy checks.

    The values intentionally remain derived from the existing ledger fields:
    no guessed tokens or elapsed time are introduced for old measurements.
    """
    observed = aggregate["hard_measured"]
    estimated = aggregate["estimated"]
    reread_bytes = (
        observed.get("snapshot_reuse") or {}
    ).get("repository_reread_bytes_avoided")
    transmitted = observed.get("transmitted_bytes")
    potential_tokens = (
        (int(reread_bytes) + TOKEN_ESTIMATOR["bytes_per_token"] - 1)
        // TOKEN_ESTIMATOR["bytes_per_token"]
        if reread_bytes is not None else None
    )
    concentration = (
        round(
            max(0.0, 1 - min(int(transmitted), int(reread_bytes))
            / int(reread_bytes)),
            4,
        )
        if reread_bytes not in (None, 0) and transmitted not in (None, 0)
        else None
    )
    baseline_available = bool(
        counterfactual and counterfactual.get("comparison_count")
    )
    quality_comparisons = (
        int(counterfactual.get("quality_verified_comparison_count") or 0)
        if baseline_available else 0
    )
    verified_tokens = (
        counterfactual.get("verified_actual_tokens_saved")
        if baseline_available else None
    )
    verified_seconds = (
        counterfactual.get("verified_actual_elapsed_seconds_saved")
        if baseline_available else None
    )
    verified_gate_eligible = bool(
        quality_comparisons > 0
        and verified_tokens is not None
        and verified_seconds is not None
    )
    return {
        "observed": {
            "measurement_class": "observed",
            "candidate_bytes": observed.get("candidate_bytes"),
            "full_bytes": observed.get("full_bytes"),
            "transmitted_bytes": observed.get("transmitted_bytes"),
            "suppressed_bytes": observed.get("suppressed_bytes"),
            "delivery_reduction_rate": observed.get("reduction_rate"),
            "local_runtime_ms": observed.get("local_runtime_ms"),
            "actual_input_tokens": observed.get("total_input_tokens"),
            "actual_output_tokens": observed.get("total_output_tokens"),
            "actual_task_elapsed_seconds": observed.get(
                "external_task_elapsed_seconds"
            ),
            "gate_eligible": False,
        },
        "estimated": {
            "measurement_class": "estimated",
            "estimated_delivery_input_tokens_saved": estimated.get(
                "estimated_saved_input_tokens"
            ),
            "estimated_time_saved_seconds_range": estimated.get(
                "estimated_time_saved_seconds_range"
            ),
            "token_estimator": estimated.get("token_estimator"),
            "time_estimator": estimated.get("time_estimator"),
            "gate_eligible": False,
        },
        "potential": {
            "measurement_class": "potential",
            "baseline": "full_repository_resend",
            "repository_reread_bytes_avoided": reread_bytes,
            "potential_repository_reread_tokens_avoided": potential_tokens,
            "context_concentration_rate": concentration,
            "actual_token_reduction": None,
            "actual_time_reduction_seconds": None,
            "gate_eligible": False,
        },
        "verified": {
            "measurement_class": "verified",
            "without_philip_baseline_available": baseline_available,
            "quality_verified_comparison_count": quality_comparisons,
            "actual_token_reduction": verified_tokens,
            "actual_time_reduction_seconds": verified_seconds,
            "actual_reduction_status": (
                "verified" if verified_gate_eligible
                else "quality_not_verified" if baseline_available
                else "unverified"
            ),
            "gate_eligible": verified_gate_eligible,
        },
    }


def _roi(
    project: str,
    aggregate: dict[str, Any],
    counterfactual: dict[str, Any] | None,
) -> dict[str, Any]:
    with connect() as db:
        investment = db.execute(
            "SELECT * FROM savings_investments WHERE project=?", (project,)
        ).fetchone()
    if investment is None:
        return {
            "status": "unknown",
            "reason": "development_investment_not_registered",
            "recovery_rate": None,
            "break_even": None,
        }
    hours = investment["development_hours"]
    estimate = aggregate["estimated"].get(
        "estimated_time_saved_seconds_range"
    )
    actual_saved_seconds = (
        counterfactual.get("actual_elapsed_seconds_saved")
        if counterfactual is not None else None
    )
    actual_recovery = (
        round(actual_saved_seconds / 3600 / hours, 4)
        if actual_saved_seconds is not None
        and hours is not None and hours > 0 else None
    )
    recovery_range = None
    break_even = None
    confirmed = aggregate["confirmed_delivery_count"]
    if hours is not None and estimate is not None and hours > 0:
        recovery_range = [
            round(estimate[0] / 3600 / hours, 4),
            round(estimate[1] / 3600 / hours, 4),
        ]
        if confirmed and estimate[0] > 0 and estimate[1] > 0:
            lower_per_task = estimate[0] / 3600 / confirmed
            upper_per_task = estimate[1] / 3600 / confirmed
            break_even = {
                "estimated_task_count_range": [
                    math.ceil(hours / upper_per_task),
                    math.ceil(hours / lower_per_task),
                ]
            }
    recovered_value_range = None
    if estimate is not None and investment["labor_value_per_hour"] is not None:
        recovered_value_range = [
            round(estimate[0] / 3600 * investment["labor_value_per_hour"], 2),
            round(estimate[1] / 3600 * investment["labor_value_per_hour"], 2),
        ]
    actual_recovered_value = (
        round(
            actual_saved_seconds / 3600
            * investment["labor_value_per_hour"],
            2,
        )
        if actual_saved_seconds is not None
        and investment["labor_value_per_hour"] is not None else None
    )
    cost_roi = (
        round(
            (actual_recovered_value - investment["development_cost"])
            / investment["development_cost"],
            4,
        )
        if actual_recovered_value is not None
        and investment["development_cost"] not in (None, 0) else None
    )
    if (
        actual_saved_seconds is not None and actual_saved_seconds > 0
        and hours is not None and hours > 0
    ):
        actual_tasks = counterfactual["comparison_count"]
        per_task_hours = actual_saved_seconds / 3600 / actual_tasks
        break_even = {
            "actual_task_count": math.ceil(hours / per_task_hours)
        }
    return {
        "status": (
            "counterfactual_available"
            if actual_saved_seconds is not None else "estimated_only"
        ),
        "investment": {
            "development_hours": hours,
            "development_cost": investment["development_cost"],
            "currency": investment["currency"],
            "labor_value_per_hour": investment["labor_value_per_hour"],
            "source": investment["source"],
        },
        "recovery_rate": actual_recovery,
        "estimated_recovery_rate_range": recovery_range,
        "actual_recovered_value": actual_recovered_value,
        "cost_roi": cost_roi,
        "estimated_recovered_value_range": recovered_value_range,
        "break_even": break_even,
        "actual_counterfactual_required_for_actual_roi": True,
    }


def _row_data(row: Any) -> dict[str, Any]:
    return {
        **dict(row),
        "hard": _json(row["hard_measured_json"]),
        "estimated": _json(row["estimated_json"]),
        "provenance": _json(row["provenance_json"]),
    }


def savings_report(
    project: str | None,
    *,
    since: str | None = None,
    until: str | None = None,
    recent_days: int = 30,
    task_class: str | None = None,
    receiver_id: str | None = None,
    route: str | None = None,
    summary_only: bool = False,
) -> dict[str, Any]:
    if not 1 <= int(recent_days) <= 3650:
        raise ValueError("recent_days must be between 1 and 3650")
    since_time = _parse_time(since) if since else None
    until_time = _parse_time(until) if until else None
    if since_time and until_time and since_time > until_time:
        raise ValueError("since must not be after until")
    _ensure_current_cycle()
    backfill: dict[str, Any] = (
        {project: backfill_savings(project)}
        if project is not None else backfill_all_savings()
    )
    with connect() as db:
        if project is None:
            records = db.execute(
                """SELECT * FROM savings_measurements
                   ORDER BY started_at"""
            ).fetchall()
        else:
            records = db.execute(
                """SELECT * FROM savings_measurements
                   WHERE project=? ORDER BY started_at""",
                (project,),
            ).fetchall()
        rows = [_row_data(row) for row in records]
    rows = [
        row for row in rows
        if (task_class is None or row["task_class"] == task_class)
        and (receiver_id is None or row["receiver_id"] == receiver_id)
        and (route is None or row["route"] == route)
    ]
    selected = [
        row for row in rows
        if (
            since_time is None
            or (_parse_time(row["started_at"]) or _utcnow()) >= since_time
        )
        and (
            until_time is None
            or (_parse_time(row["started_at"]) or _utcnow()) <= until_time
        )
    ]
    recent_cutoff = _utcnow() - timedelta(days=int(recent_days))
    recent = [
        row for row in rows
        if (_parse_time(row["started_at"]) or _utcnow()) >= recent_cutoff
    ]
    selected_aggregate = _aggregate(selected)
    counterfactual = _counterfactual(project)
    measurement_breakdown = _measurement_breakdown(
        selected_aggregate, counterfactual
    )
    roi = (
        _roi(project, selected_aggregate, counterfactual)
        if project is not None else {
            "status": "cross_project",
            "project_roi_available_in_project_reports": True,
        }
    )
    cycle = cycle_status()
    by_project: dict[str, Any] = {}
    comparison_projects = {
        item["project"]
        for item in (counterfactual or {}).get("comparisons", [])
    }
    for project_name in sorted(
        {row["project"] for row in selected} | comparison_projects
    ):
        aggregate = _aggregate([
            row for row in selected if row["project"] == project_name
        ])
        project_comparisons = [
            item for item in (counterfactual or {}).get("comparisons", [])
            if item["project"] == project_name and item["quality_verified"]
        ]
        by_project[project_name] = {
            "measurement_count": aggregate["measurement_count"],
            "confirmed_delivery_count":
                aggregate["confirmed_delivery_count"],
            "suppressed_bytes":
                aggregate["hard_measured"]["suppressed_bytes"],
            "estimated_saved_input_tokens":
                aggregate["estimated"]["estimated_saved_input_tokens"],
            "verified_actual_tokens_saved": _sum_known([
                item["actual_tokens_saved"] for item in project_comparisons
            ]),
            "verified_actual_seconds_saved": _sum_known([
                item["actual_elapsed_seconds_saved"]
                for item in project_comparisons
            ]),
        }
    summary = {
        "measurement_count": selected_aggregate["measurement_count"],
        "confirmed_delivery_count":
            selected_aggregate["confirmed_delivery_count"],
        "coverage": selected_aggregate["coverage"],
        "suppressed_bytes":
            selected_aggregate["hard_measured"]["suppressed_bytes"],
        "reduction_rate":
            selected_aggregate["hard_measured"]["reduction_rate"],
        "estimated_saved_input_tokens":
            selected_aggregate["estimated"][
                "estimated_saved_input_tokens"
            ],
        "estimated_time_saved_seconds_range":
            selected_aggregate["estimated"][
                "estimated_time_saved_seconds_range"
            ],
        "actual_total_input_tokens":
            selected_aggregate["hard_measured"]["total_input_tokens"],
        "actual_total_output_tokens":
            selected_aggregate["hard_measured"]["total_output_tokens"],
        "actual_reduction_status": measurement_breakdown["verified"][
            "actual_reduction_status"
        ],
        "roi_status": roi["status"],
    }
    result = {
        "schema_version": SCHEMA_VERSION,
        "schema_compatibility": SCHEMA_COMPATIBILITY,
        "project": project,
        "scope": "project" if project is not None else "all_projects",
        "filters": {
            "since": _iso(since_time) if since_time else None,
            "until": _iso(until_time) if until_time else None,
            "recent_days": int(recent_days),
            "task_class": task_class,
            "receiver": receiver_id,
            "route": route,
        },
        "measurement_categories": {
            **MEASUREMENT_CLASSES,
            "hard_measured": "legacy alias for observed",
            "counterfactual":
                "legacy source for verified same Task Contract A/B results",
        },
        "measurement_breakdown": measurement_breakdown,
        "summary": summary,
        "backfill_added": backfill,
        "project_breakdown": by_project,
        "release_cycle": cycle,
    }
    if not summary_only:
        result.update({
            "selected_period": selected_aggregate,
            "all_time": _aggregate(rows),
            "recent": _aggregate(recent),
            "counterfactual": counterfactual,
            "roi": roi,
            "evidence_content_stored": False,
        })
    return result
