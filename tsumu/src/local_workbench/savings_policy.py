"""Pure release policy for the Philip savings cycle."""

from __future__ import annotations

from typing import Any

from .savings_primitives import _nonnegative_float, _nonnegative_int


def release_gate(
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
