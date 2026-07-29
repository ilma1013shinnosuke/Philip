"""Pure report shaping for the Philip savings ledger."""
from __future__ import annotations

from typing import Any

from .savings_measurement import TOKEN_ESTIMATOR


def measurement_breakdown(
    aggregate: dict[str, Any],
    counterfactual: dict[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    """Return mutually exclusive report labels without guessing values."""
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
            max(
                0.0,
                1 - min(int(transmitted), int(reread_bytes))
                / int(reread_bytes),
            ),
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
