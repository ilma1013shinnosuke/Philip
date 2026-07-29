"""Pure measurement shaping for the Philip savings ledger."""
from __future__ import annotations

from typing import Any

from .savings_primitives import _nonnegative_float, _nonnegative_int

TOKEN_ESTIMATOR = {
    "name": "utf8_bytes_divisor",
    "version": "1",
    "bytes_per_token": 4,
}
TIME_ESTIMATOR = {
    "name": "avoided_local_and_delivery_work",
    "version": "1",
}
EXTERNAL_FIELDS = {
    "total_input_tokens", "total_output_tokens", "task_elapsed_seconds",
    "request_count", "followup_count", "rework_count", "tests_passed",
    "acceptance_criteria_passed", "quality_score", "model_class",
    "reasoning_level", "final_review_findings",
}


def delivery_hard(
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


def estimated_from_hard(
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


def merge_prepare_attempt(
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


def validated_external(
    values: dict[str, Any] | None,
) -> dict[str, Any]:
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
