"""Evidence-free savings ledger for Philip's measured development efficiency."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .macos_notifications import install_schedule, send_notification
from .savings_backfill import (
    backfill_all_savings,
    backfill_savings,
)
from .savings_measurement import (
    EXTERNAL_FIELDS,
    TIME_ESTIMATOR,
    TOKEN_ESTIMATOR,
    delivery_hard as _delivery_hard,
    estimated_from_hard as _estimated_from_hard,
    merge_prepare_attempt as _merge_prepare_attempt,
    validated_external as _validated_external,
)
from .savings_primitives import (
    _digest,
    _iso,
    _json,
    _nonnegative_float,
    _nonnegative_int,
    _normalized_time,
    _parse_time,
    _utcnow,
)
from .savings_policy import release_gate as _release_gate
from .savings_reporting import (
    CONFIRMED_STATES,
    aggregate as _aggregate,
    counterfactual as _counterfactual_report,
    measurement_breakdown as _measurement_breakdown,
    sum_known as _sum_known,
)
from . import savings_storage
from .task_classification import classify_task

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
CURRENT_CYCLE = {
    "cycle_id": "philip-1.5-themis",
    "version": "1.5.0",
    "codename": "Themis",
}
INVESTMENT_FIELDS = {
    "development_hours", "development_cost", "currency",
    "labor_value_per_hour", "source",
}


def _measurement_id(project: str, source_kind: str, source_id: str) -> str:
    return "sm-" + _digest(project, source_kind, source_id)[:24]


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
    with savings_storage.transaction(immediate=True) as db:
        savings_storage.expire_open(db, project, now)
        existing = savings_storage.delivery_measurement(
            db, project, delivery_id
        )
        if existing is not None:
            hard = _merge_prepare_attempt(
                _json(existing["hard_measured_json"]), hard
            )
            estimated = _estimated_from_hard(hard, include_snapshot=False)
            savings_storage.update_prepare(
                db,
                existing["measurement_id"],
                json.dumps(hard, separators=(",", ":")),
                json.dumps(estimated, separators=(",", ":")),
            )
            measurement_id = existing["measurement_id"]
            state = existing["state"]
        else:
            state = "open"
            estimated = _estimated_from_hard(hard, include_snapshot=False)
            savings_storage.insert_prepare(
                db,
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
    savings_storage.update_finished(
        db,
        row["measurement_id"],
        state,
        closed_at,
        json.dumps(hard, separators=(",", ":")),
        json.dumps(provenance, separators=(",", ":")),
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
    with savings_storage.transaction(immediate=True) as db:
        row = savings_storage.measurement_for_finish(
            db, project, identifier
        )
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
    savings_storage.upsert_investment((
        project, development_hours, development_cost, currency,
        labor_value, source, updated_at,
    ))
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
    return _counterfactual_report(
        savings_storage.experiment_runs(project), since=since
    )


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
    savings_storage.configure_cycle((
        cycle_id, version, codename, tokens, seconds,
        token_factor, time_factor, started_at, now,
    ))
    return cycle_status(version=version)


def _ensure_current_cycle() -> None:
    with savings_storage.transaction() as db:
        current_exists = savings_storage.current_cycle_exists(
            db, CURRENT_CYCLE["version"]
        )
        active_exists = savings_storage.active_cycle_exists(db)
    if not current_exists and not active_exists:
        configure_cycle(
            version=CURRENT_CYCLE["version"],
            codename=CURRENT_CYCLE["codename"],
        )


def _provisional_savings_since(started_at: str) -> dict[str, Any]:
    """Return labelled estimates without weakening the verified gate."""
    measurement_rows, index_rows = savings_storage.provisional_rows(
        started_at
    )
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
    row = savings_storage.cycle(version)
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
        sent, error = send_notification(
            message,
            f"Philip {cycle['codename']}",
            platform=sys.platform,
            runner=subprocess.run,
        )
    savings_storage.update_cycle_check(
        cycle["cycle_id"], now, eligible is True, sent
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
    row = savings_storage.cycle(version)
    if row is None:
        raise ValueError("improvement cycle is not configured")
    savings_storage.acknowledge_cycle_notification(row["cycle_id"], now)
    return {
        "schema_version": SCHEMA_VERSION,
        "cycle_id": row["cycle_id"],
        "notification_acknowledged": True,
        "acknowledged_at": now,
    }


def install_notification_schedule(
    *, interval_hours: int = 3
) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        **install_schedule(
            interval_hours=interval_hours,
            platform=sys.platform,
            executable=shutil.which("philip"),
            user_home=Path.home(),
            uid=os.getuid(),
            runner=subprocess.run,
            replace=os.replace,
        ),
    }


def _roi(
    project: str,
    aggregate: dict[str, Any],
    counterfactual: dict[str, Any] | None,
) -> dict[str, Any]:
    investment = savings_storage.investment(project)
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
    rows = [
        _row_data(row) for row in savings_storage.measurements(project)
    ]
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
