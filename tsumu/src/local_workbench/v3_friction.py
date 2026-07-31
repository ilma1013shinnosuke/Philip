"""Low-cost, content-free observation of Philip workflow friction."""

from __future__ import annotations

import re
from typing import Any


SCHEMA_VERSION = "1.0"
STAGES = {
    "task_contract",
    "evidence",
    "reuse",
    "handoff",
    "implementation",
    "verification",
    "approval",
}
IMPROVEMENTS = {
    "evidence_wait": "reuse_existing_evidence",
    "duplicate_retrieval": "strengthen_fingerprint_or_receiver_ack",
    "stale_evidence": "prefer_delta_and_freshness_gate",
    "insufficient_scope": "refine_task_contract_targets",
    "handoff_rework": "shorten_handoff_to_required_fields",
    "verification_queue": "serialize_heavy_checks_and_run_related_first",
    "tool_unavailable": "preserve_independent_local_fallback",
    "manual_approval_wait": (
        "bundle_target_impact_rollback_and_validation"
    ),
    "unknown": "human_review_required",
}
_FIELDS = {"stage", "reason", "delay_ms", "retry_count", "followup_count"}
_SAFE_PROJECT = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")


def summarize_workflow_friction(
    project: str,
    events: list[dict[str, Any]],
) -> dict[str, Any]:
    """Return aggregate bottlenecks without storing task or Evidence content."""

    if not isinstance(project, str) or not _SAFE_PROJECT.fullmatch(project):
        raise ValueError("project must be a short safe identifier")
    if not isinstance(events, list) or len(events) > 1000:
        raise ValueError("events must be a list of at most 1000 items")
    normalized = [_validate_event(event) for event in events]
    stages: dict[str, dict[str, int]] = {}
    reasons: dict[str, dict[str, int]] = {}
    for event in normalized:
        _add(stages, event["stage"], event)
        _add(reasons, event["reason"], event)
    stage_summary = [
        {"stage": stage, **values} for stage, values in sorted(stages.items())
    ]
    reason_summary = [
        {
            "reason": reason,
            **values,
            "improvement": IMPROVEMENTS[reason],
        }
        for reason, values in sorted(
            reasons.items(),
            key=lambda item: (
                -item[1]["delay_ms"],
                -(item[1]["retry_count"] + item[1]["followup_count"]),
                -item[1]["event_count"],
                item[0],
            ),
        )
    ]
    totals = {
        "event_count": len(normalized),
        "delay_ms": sum(item["delay_ms"] for item in normalized),
        "retry_count": sum(item["retry_count"] for item in normalized),
        "followup_count": sum(item["followup_count"] for item in normalized),
    }
    top = reason_summary[0] if reason_summary else None
    status = (
        "no_observations" if not normalized
        else "healthy" if not any(
            totals[field]
            for field in ("delay_ms", "retry_count", "followup_count")
        )
        else "improvement_candidate"
    )
    unresolved = [
        item["reason"] for item in reason_summary
        if item["reason"] == "unknown"
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "project": project,
        "status": status,
        "totals": totals,
        "stages": stage_summary,
        "reasons": reason_summary,
        "top_bottleneck": (
            {
                "reason": top["reason"],
                "delay_ms": top["delay_ms"],
                "improvement": top["improvement"],
            }
            if top and status == "improvement_candidate" else None
        ),
        "development_office_update": {
            "project": project,
            "changed": "measurement_only",
            "request": (
                top["improvement"]
                if top and status == "improvement_candidate" else None
            ),
            "evidence": totals,
            "unresolved": unresolved,
        },
        "measurement_policy": {
            "maximum_events": 1000,
            "complexity": "linear",
            "database_access": False,
            "repository_scan": False,
            "network_access": False,
            "task_or_evidence_content": False,
            "raw_events_returned": False,
        },
        "execution_started": False,
    }


def _validate_event(event: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(event, dict) or set(event) != _FIELDS:
        raise ValueError("event must contain exactly friction scalar fields")
    if event["stage"] not in STAGES:
        raise ValueError("unknown friction stage")
    if event["reason"] not in IMPROVEMENTS:
        raise ValueError("unknown friction reason")
    output = {"stage": event["stage"], "reason": event["reason"]}
    for field in ("delay_ms", "retry_count", "followup_count"):
        value = event[field]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{field} must be a non-negative integer")
        output[field] = value
    return output


def _add(
    aggregate: dict[str, dict[str, int]],
    key: str,
    event: dict[str, Any],
) -> None:
    values = aggregate.setdefault(key, {
        "event_count": 0,
        "delay_ms": 0,
        "retry_count": 0,
        "followup_count": 0,
    })
    values["event_count"] += 1
    for field in ("delay_ms", "retry_count", "followup_count"):
        values[field] += event[field]
