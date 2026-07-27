from __future__ import annotations

import json
import math
import re
import uuid
from typing import Any

from .store import connect, record_run

EXPERIMENT_FIELDS = (
    "experiment_id", "route", "task_class", "cold_or_warm", "model_class",
    "reasoning_level", "total_input_tokens", "total_output_tokens",
    "estimated_tokens", "context_pack_bytes", "request_count", "followup_count",
    "elapsed_seconds", "tests_passed", "acceptance_criteria_passed",
    "rework_count", "final_review_findings", "quality_score",
    "task_contract_digest",
)
_NULLABLE_NUMERIC = {
    "total_input_tokens", "total_output_tokens", "estimated_tokens",
    "context_pack_bytes", "request_count", "followup_count", "elapsed_seconds",
    "rework_count", "final_review_findings", "quality_score",
}


def record_experiment(project: str, values: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(values, dict) or not set(values) <= set(EXPERIMENT_FIELDS):
        raise ValueError("experiment data contains unknown fields")
    record = {field: values.get(field) for field in EXPERIMENT_FIELDS}
    record["experiment_id"] = record["experiment_id"] or uuid.uuid4().hex
    if record["route"] not in {
        "without_tsumu", "tsumu_v03", "tsumu_v04", "philip_v1",
        "philip_v13", "philip_v14", "philip_v15",
    }:
        raise ValueError(
            "route must be without_tsumu, tsumu_v03, tsumu_v04, "
            "philip_v1, philip_v13, philip_v14, or philip_v15"
        )
    if record["cold_or_warm"] not in {"cold", "warm", "unknown"}:
        raise ValueError("cold_or_warm must be cold, warm, or unknown")
    for field in _NULLABLE_NUMERIC:
        value = record[field]
        if value is not None and (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
            or float(value) < 0
        ):
            raise ValueError(f"{field} must be non-negative numeric or null")
    if record["quality_score"] is not None and record["quality_score"] > 1:
        raise ValueError("quality_score must be between 0 and 1")
    for field in ("tests_passed", "acceptance_criteria_passed"):
        if record[field] is not None and not isinstance(record[field], bool):
            raise ValueError(f"{field} must be boolean or null")
    if record["task_contract_digest"] is not None and (
        not isinstance(record["task_contract_digest"], str)
        or not re.fullmatch(r"[0-9a-f]{16,64}", record["task_contract_digest"])
    ):
        raise ValueError("task_contract_digest must be a hexadecimal digest or null")
    elapsed_ms = round(float(record["elapsed_seconds"] or 0) * 1000)
    record_run(project, "experiment", elapsed_ms, record)
    return {
        "schema_version": "1.1",
        "schema_compatibility": ["1.0"],
        **record,
    }


def experiment_report(project: str, limit: int = 100) -> dict[str, Any]:
    bounded = max(1, min(int(limit), 1000))
    with connect() as db:
        rows = db.execute(
            "SELECT summary_json FROM runs WHERE project=? AND kind='experiment' "
            "ORDER BY id DESC LIMIT ?",
            (project, bounded),
        ).fetchall()
    return {
        "schema_version": "1.1",
        "schema_compatibility": ["1.0"],
        "project": project,
        "experiments": [json.loads(row["summary_json"]) for row in rows],
        "count": len(rows),
    }


def metrics_report(project: str, limit: int = 100) -> dict[str, Any]:
    bounded = max(1, min(int(limit), 1000))
    with connect() as db:
        snapshots = db.execute(
            "SELECT * FROM snapshots WHERE project=? AND state='published' "
            "ORDER BY id DESC LIMIT ?",
            (project, bounded),
        ).fetchall()
        packs = db.execute(
            "SELECT * FROM context_packs WHERE project=? ORDER BY created_at DESC LIMIT ?",
            (project, bounded),
        ).fetchall()
        task_columns = {
            row["name"] for row in db.execute("PRAGMA table_info(tasks)").fetchall()
        }
        tasks = db.execute(
            "SELECT * FROM tasks WHERE project=? ORDER BY created_at DESC LIMIT ?",
            (project, bounded),
        ).fetchall() if task_columns else []
        index_runs = db.execute(
            "SELECT summary_json,duration_ms FROM runs WHERE project=? AND kind='index' "
            "ORDER BY id DESC LIMIT ?",
            (project, bounded),
        ).fetchall()
        context_runs = db.execute(
            "SELECT kind,summary_json FROM runs WHERE project=? "
            "AND kind IN ('context_pack','context_followup') ORDER BY id DESC LIMIT ?",
            (project, bounded),
        ).fetchall()
        session_count = db.execute(
            "SELECT COUNT(*) AS n FROM context_sessions WHERE project=?", (project,)
        ).fetchone()["n"]
        session_evidence = db.execute(
            """SELECT COUNT(*) AS evidence_count,COALESCE(SUM(reuse_count),0) AS reuse_count
               FROM session_evidence WHERE project=?""",
            (project,),
        ).fetchone()
        deliveries = db.execute(
            """SELECT state,payload_json FROM evidence_deliveries
               WHERE project=? ORDER BY created_at DESC LIMIT ?""",
            (project, bounded),
        ).fetchall()
    snapshot_metrics = [json.loads(row["metrics_json"] or "{}") for row in snapshots]
    files_scanned = sum(item.get("files_scanned", 0) for item in snapshot_metrics)
    cache_hits = sum(item.get("cache_hits", 0) for item in snapshot_metrics)
    candidate_bytes = sum(row["candidate_bytes"] for row in packs)
    selected_bytes = sum(row["selected_bytes"] for row in packs)
    transmitted_bytes = sum(row["transmitted_bytes"] for row in packs)
    task_states: dict[str, int] = {}
    retries = 0
    for row in tasks:
        task_states[row["state"]] = task_states.get(row["state"], 0) + 1
        if "retry_count" in row.keys():
            retries += int(row["retry_count"] or 0)
    durations = [
        int(item.get("duration_ms", 0)) for item in snapshot_metrics
        if item.get("duration_ms") is not None
    ]
    run_summaries = [json.loads(row["summary_json"] or "{}") for row in index_runs]
    avoided = sum(int(item.get("publication_avoided", 0)) for item in run_summaries)
    reused_runs = [item for item in run_summaries if item.get("snapshot_reused")]
    files_scanned += sum(int(item.get("files_scanned", 0)) for item in reused_runs)
    cache_hits += sum(int(item.get("cache_hits", 0)) for item in reused_runs)
    pack_payloads = [json.loads(row["payload_json"] or "{}") for row in packs]
    session_suppressed = sum(
        int((payload.get("session") or {}).get("already_sent_count", 0))
        for payload in pack_payloads
    )
    context_events = [
        (row["kind"], json.loads(row["summary_json"] or "{}")) for row in context_runs
    ]
    pack_events = [item for kind, item in context_events if kind == "context_pack"]
    followup_events = [item for kind, item in context_events if kind == "context_followup"]
    cache_hit_count = (
        sum(bool(item.get("cache_hit")) for item in pack_events)
        if pack_events else None
    )
    actual_followups = len(followup_events) if context_events else None
    cold_count = sum(not bool(item.get("cache_hit")) for item in pack_events)
    warm_count = sum(bool(item.get("cache_hit")) for item in pack_events)
    cache_state = (
        "mixed" if cold_count and warm_count else
        "warm" if warm_count else
        "cold" if cold_count else
        "unknown"
    )
    reduction_rate = (
        round(1 - transmitted_bytes / candidate_bytes, 4)
        if candidate_bytes else None
    )
    delivery_payloads = [
        json.loads(row["payload_json"] or "{}") for row in deliveries
    ]
    delivery_states: dict[str, int] = {}
    for row in deliveries:
        delivery_states[row["state"]] = (
            delivery_states.get(row["state"], 0) + 1
        )
    delivery_full_bytes = sum(
        int(payload.get("metrics", {}).get("full_bytes", 0))
        for payload in delivery_payloads
    )
    delivery_transmitted_bytes = sum(
        int(payload.get("metrics", {}).get("transmitted_bytes", 0))
        for payload in delivery_payloads
    )
    delivery_counts = {
        kind: sum(
            int(payload.get("metrics", {}).get(f"{kind}_fragment_count", 0))
            for payload in delivery_payloads
        )
        for kind in ("full", "patch", "reference")
    }
    return {
        "project": project,
        "snapshots_measured": len(snapshots),
        "context_packs_measured": len(packs),
        "context_pack_count": len(pack_events) if pack_events else len(packs),
        "actual_followup_retrieval_count": actual_followups,
        "cache_hit_count": cache_hit_count,
        "evidence_suppressed_count": session_suppressed,
        "candidate_bytes": candidate_bytes,
        "selected_bytes": selected_bytes,
        "transmitted_bytes": transmitted_bytes,
        "context_reduction_rate": reduction_rate,
        "cold_or_warm": cache_state,
        "cold_cache_count": cold_count if pack_events else None,
        "warm_cache_count": warm_count if pack_events else None,
        "selected_context_bytes": selected_bytes,
        "transmitted_context_bytes": transmitted_bytes,
        "estimated_transmitted_tokens": (transmitted_bytes + 3) // 4,
        "selection_savings_bytes": max(0, candidate_bytes - selected_bytes),
        "transmission_savings_bytes": max(0, candidate_bytes - transmitted_bytes),
        "cache_hit_rate": round(cache_hits / files_scanned, 4) if files_scanned else 0,
        "reused_files": cache_hits,
        "files_scanned": files_scanned,
        "additional_retrievals": actual_followups,
        "snapshot_reuse": {
            "count": avoided,
            "avoided_publications": avoided,
            "index_runs_measured": len(index_runs),
            "duration_ms": sum(int(row["duration_ms"]) for row in index_runs),
        },
        "session_context": {
            "sessions": int(session_count),
            "unique_evidence": int(session_evidence["evidence_count"]),
            "ledger_reuse_count": int(session_evidence["reuse_count"]),
            "suppressed_evidence": session_suppressed,
        },
        "task_states": task_states,
        "task_retries": retries,
        "hermes_delivery": {
            "delivery_count": len(deliveries),
            "states": delivery_states,
            "full_bytes": delivery_full_bytes,
            "transmitted_bytes": delivery_transmitted_bytes,
            "suppressed_bytes": max(
                0, delivery_full_bytes - delivery_transmitted_bytes
            ),
            "reduction_rate": (
                round(
                    1 - delivery_transmitted_bytes / delivery_full_bytes, 4
                )
                if delivery_full_bytes else None
            ),
            "fragment_counts": delivery_counts,
        },
        "snapshot_duration_ms": {
            "total": sum(durations),
            "average": round(sum(durations) / len(durations), 2) if durations else 0,
            "maximum": max(durations, default=0),
        },
    }
