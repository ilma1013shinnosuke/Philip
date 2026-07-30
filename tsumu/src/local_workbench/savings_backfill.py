"""Legacy data backfill orchestration for the savings ledger."""

from __future__ import annotations

import json
from typing import Any

from . import savings_storage
from .savings_measurement import (
    EXTERNAL_FIELDS,
    TIME_ESTIMATOR,
    TOKEN_ESTIMATOR,
    delivery_hard,
    estimated_from_hard,
)
from .savings_primitives import (
    _digest,
    _iso,
    _json,
    _nonnegative_int,
    _normalized_time,
    _parse_time,
    _utcnow,
)
from .task_classification import classify_task


def _measurement_id(project: str, source_kind: str, source_id: str) -> str:
    return "sm-" + _digest(project, source_kind, source_id)[:24]


def _insert(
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
    return savings_storage.insert_backfill(db, (
        _measurement_id(project, source_kind, source_id),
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
            estimated_from_hard(
                hard, include_snapshot=include_snapshot_estimate
            ),
            separators=(",", ":"),
        ),
        json.dumps(provenance, separators=(",", ":")),
    ))


def backfill_savings(project: str) -> dict[str, int]:
    now = _utcnow()
    counts = {"deliveries": 0, "context_packs": 0, "runs": 0}
    with savings_storage.transaction(immediate=True) as db:
        savings_storage.expire_prepared_deliveries(db, project, _iso(now))
        savings_storage.expire_open(db, project, _iso(now))
        for row in savings_storage.deliveries_for_backfill(db, project):
            payload = _json(row["payload_json"])
            proof = _json(row["proof_payload"])
            task = str((proof.get("task_contract") or {}).get("task") or "")
            hard = delivery_hard(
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
                        max(0.0, (acknowledged - created).total_seconds()), 3
                    )
            inserted = _insert(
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
                        "acknowledgement": "evidence_deliveries.state",
                        "local_runtime_ms": None,
                    },
                    "estimated": {
                        "tokens": TOKEN_ESTIMATOR,
                        "time": TIME_ESTIMATOR,
                    },
                    "evidence_content_stored": False,
                },
                include_snapshot_estimate=False,
            )
            counts["deliveries"] += int(inserted)
            if not inserted and state in {"acknowledged", "expired"}:
                savings_storage.close_backfilled_delivery(
                    db,
                    project,
                    row["delivery_id"],
                    state,
                    _normalized_time(
                        row["acknowledged_at"] or row["expires_at"]
                    ),
                )
        for row in savings_storage.context_packs_for_backfill(db, project):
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
            counts["context_packs"] += int(_insert(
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
                    "estimated": {
                        "tokens": TOKEN_ESTIMATOR,
                        "time": TIME_ESTIMATOR,
                    },
                    "evidence_content_stored": False,
                },
                include_snapshot_estimate=False,
            ))
        for row in savings_storage.runs_for_backfill(db, project):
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
                    "cache_hits": _nonnegative_int(summary.get("cache_hits")),
                    "files_scanned": _nonnegative_int(
                        summary.get("files_scanned")
                    ),
                    "publication_avoided": _nonnegative_int(
                        summary.get("publication_avoided")
                    ),
                }
                hard["repository_reread_bytes_avoided"] = (
                    _nonnegative_int(summary.get("bytes_reused"))
                )
            counts["runs"] += int(_insert(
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
    return {
        project: backfill_savings(project)
        for project in savings_storage.project_names()
    }
