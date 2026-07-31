"""Deterministic recommendation and safety gates for Philip v3 validation."""

from __future__ import annotations

import math
from typing import Any

from .v3_observation import (
    BURDENS,
    RISKS,
    SCHEMA_VERSION,
    TASK_CLASSES,
    observe_task_outcomes,
    optional_count,
    optional_number,
    required_count,
    require_observation,
)

__all__ = [
    "assess_v3_readiness",
    "observe_task_outcomes",
    "plan_limited_automation",
    "recommend_route",
]


def assess_v3_readiness(
    observation: dict[str, Any],
    *,
    maintenance_hours_per_month: float | int | None,
    repeated_automation_occurrences: int | None,
    development_cost_recoverable: bool | None,
) -> dict[str, Any]:
    """Evaluate roadmap conditions without declaring a release complete."""

    require_observation(observation)
    maintenance = optional_number(
        maintenance_hours_per_month,
        "maintenance_hours_per_month",
    )
    occurrences = optional_count(
        repeated_automation_occurrences,
        "repeated_automation_occurrences",
    )
    if development_cost_recoverable is not None and not isinstance(
        development_cost_recoverable, bool
    ):
        raise ValueError("development_cost_recoverable must be boolean or null")
    quality = observation["quality"]
    change = observation["measured_change"]
    tokens = change["tokens"]
    elapsed = change["elapsed_seconds"]
    criteria = [
        _criterion(
            "observed_origin",
            observation["data_origin"] == "anonymous_observed",
            observation["data_origin"],
            "anonymous_observed",
        ),
        _criterion(
            "normal_tasks", observation["task_count"] >= 20,
            observation["task_count"], 20,
        ),
        _criterion(
            "quality_maintained",
            quality["verified_count"] >= 20
            and quality["failed_count"] == 0
            and quality["unknown_count"] == 0,
            quality,
            "at_least_20_all_verified",
        ),
        _criterion(
            "verified_token_reduction",
            _at_least(tokens["reduction_rate"], 0.30),
            tokens["reduction_rate"],
            0.30,
            unknown=tokens["paired_count"] < 20,
        ),
        _criterion(
            "elapsed_not_worse",
            _at_least(elapsed["reduction_rate"], 0.0),
            elapsed["reduction_rate"],
            0.0,
            unknown=elapsed["paired_count"] < 20,
        ),
    ]
    for burden in BURDENS:
        item = change["burden"][burden]
        criteria.append(_criterion(
            f"{burden}_not_worse",
            item["paired_count"] >= 20
            and item["actual_total"] <= item["baseline_total"],
            item["actual_total"],
            f"not_above_{item['baseline_total']}",
            unknown=item["paired_count"] < 20,
        ))
    criteria.extend([
        _criterion(
            "maintenance_burden",
            maintenance is not None and maintenance <= 3.0,
            maintenance,
            "at_most_3_hours_per_month",
            unknown=maintenance is None,
        ),
        _criterion(
            "repeated_automation_demand",
            occurrences is not None and occurrences >= 3,
            occurrences,
            "at_least_3_occurrences",
            unknown=occurrences is None,
        ),
        _criterion(
            "development_cost_recoverable",
            development_cost_recoverable is True,
            development_cost_recoverable,
            True,
            unknown=development_cost_recoverable is None,
        ),
    ])
    conditions_met = all(item["status"] == "pass" for item in criteria)
    return {
        "schema_version": SCHEMA_VERSION,
        "observation_id": observation["observation_id"],
        "status": (
            "ready_for_human_automation_decision"
            if conditions_met else "advisory_only"
        ),
        "release_scope": "anonymous_advisory",
        "v3_advisory_scope_available": True,
        "automatic_route_selection_conditions_met": conditions_met,
        "automatic_route_selection_enabled": False,
        "criteria": criteria,
        "next_phase": (
            "human_decision_for_automatic_route_selection"
            if conditions_met else "collect_observed_evidence"
        ),
        "human_decision_required": True,
        "automatic_start": False,
        "execution_started": False,
    }


def recommend_route(
    observation: dict[str, Any],
    *,
    task_class: str,
    risk: str,
) -> dict[str, Any]:
    """Recommend a route with counter-evidence and explicit uncertainty."""

    require_observation(observation)
    if not isinstance(task_class, str) or task_class not in TASK_CLASSES:
        raise ValueError("unknown task_class")
    if not isinstance(risk, str) or risk not in RISKS:
        raise ValueError("unknown risk")
    matching = [
        item for item in observation["route_profiles"]
        if item["task_class"] == task_class and item["risk"] == risk
    ]
    counter_evidence = [
        {
            "route": item["route"],
            "reason": "quality_failure_observed",
            "count": item["quality_failed_count"],
        }
        for item in matching if item["quality_failed_count"]
    ]
    safety_class = task_class in {
        "architecture", "security", "database", "git",
        "external_or_device",
    }
    selected = None
    if risk in {"high", "critical"} or safety_class:
        route, basis, confidence = (
            "frontier_agent", "fixed_safety_policy", "high"
        )
        unconfirmed = []
    else:
        eligible = [
            item for item in matching
            if item["quality_verified_count"] >= 3
            and item["quality_failed_count"] == 0
            and item["quality_unknown_count"] == 0
            and item["median_actual_tokens"] is not None
        ]
        selected = min(
            eligible,
            key=lambda item: (
                item["median_actual_tokens"],
                item["median_actual_elapsed_seconds"]
                if item["median_actual_elapsed_seconds"] is not None
                else math.inf,
                _route_order(item["route"]),
            ),
            default=None,
        )
        if selected is None:
            route, basis, confidence = (
                _fallback_route(task_class, risk),
                "fixed_fallback_policy",
                "low",
            )
            unconfirmed = ["minimum_quality_verified_sample_not_available"]
        else:
            route = selected["route"]
            basis = (
                "anonymous_observed_outcomes"
                if observation["data_origin"] == "anonymous_observed"
                else "synthetic_validation_outcomes"
            )
            samples = selected["quality_verified_count"]
            confidence = (
                "high" if samples >= 10
                else "medium" if samples >= 5
                else "low"
            )
            unconfirmed = [] if confidence != "low" else [
                "sample_support_below_automation_threshold"
            ]
    observed = observation["data_origin"] == "anonymous_observed"
    automation_candidate = bool(
        observed
        and basis == "anonymous_observed_outcomes"
        and risk == "low"
        and route in {"local", "lightweight_agent"}
        and confidence in {"medium", "high"}
        and not counter_evidence
        and not unconfirmed
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "observation_id": observation["observation_id"],
        "status": "advisory_only",
        "task_class": task_class,
        "risk": risk,
        "recommended_route": route,
        "basis": basis,
        "confidence": confidence,
        "supporting_sample_count": (
            selected["quality_verified_count"] if selected else 0
        ),
        "counter_evidence": counter_evidence,
        "unconfirmed": unconfirmed,
        "frontier_review_required": route == "frontier_agent",
        "automation_candidate": automation_candidate,
        "human_decision_preserved": True,
        "execution_started": False,
    }


def plan_limited_automation(
    recommendation: dict[str, Any],
    *,
    observation: dict[str, Any],
    policy_enabled: bool,
    reversible: bool,
    repeated_occurrences: int,
    maintenance_hours_per_month: float | int | None,
    development_cost_recoverable: bool | None,
    feature_enabled: bool = False,
) -> dict[str, Any]:
    """Gate route selection only; never execute the selected route."""

    for field, value in {
        "feature_enabled": feature_enabled,
        "policy_enabled": policy_enabled,
        "reversible": reversible,
    }.items():
        if not isinstance(value, bool):
            raise ValueError(f"{field} must be boolean")
    occurrences = required_count(repeated_occurrences, "repeated_occurrences")
    recommendation = _validated_recommendation(
        recommendation, observation
    )
    readiness = assess_v3_readiness(
        observation,
        maintenance_hours_per_month=maintenance_hours_per_month,
        repeated_automation_occurrences=occurrences,
        development_cost_recoverable=development_cost_recoverable,
    )
    blocked = []
    checks = {
        "observed_evidence_not_available": (
            recommendation.get("basis") != "anonymous_observed_outcomes"
        ),
        "automatic_route_selection_gate_not_met": (
            not readiness["automatic_route_selection_conditions_met"]
        ),
        "recommendation_not_automation_candidate": (
            not recommendation.get("automation_candidate")
        ),
        "feature_disabled": not feature_enabled,
        "human_policy_not_enabled": not policy_enabled,
        "route_not_reversible": not reversible,
        "insufficient_repetition": occurrences < 3,
        "risk_not_low": recommendation.get("risk") != "low",
        "frontier_route_not_automatable": (
            recommendation.get("recommended_route") == "frontier_agent"
        ),
    }
    blocked.extend(reason for reason, failed in checks.items() if failed)
    allowed = not blocked
    return {
        "schema_version": SCHEMA_VERSION,
        "observation_id": recommendation.get("observation_id"),
        "status": (
            "route_selection_allowed" if allowed else "manual_route_required"
        ),
        "automatic_route_selection_allowed": allowed,
        "selected_route": (
            recommendation.get("recommended_route") if allowed else None
        ),
        "blocked_reasons": blocked,
        "feature_enabled": feature_enabled,
        "automatic_route_selection_conditions_met": (
            readiness["automatic_route_selection_conditions_met"]
        ),
        "rollback": "Disable the feature flag and use the fixed routing rule.",
        "approval_granted": False,
        "task_execution_allowed": False,
        "execution_started": False,
    }


def _criterion(
    criterion_id: str,
    passed: bool,
    observed: Any,
    required: Any,
    *,
    unknown: bool = False,
) -> dict[str, Any]:
    return {
        "criterion": criterion_id,
        "status": "unknown" if unknown else "pass" if passed else "fail",
        "observed": observed,
        "required": required,
    }


def _validated_recommendation(
    recommendation: dict[str, Any],
    observation: dict[str, Any],
) -> dict[str, Any]:
    """Recompute recommendation from a validated observation before use."""

    required = {
        "schema_version", "observation_id", "status", "task_class",
        "risk", "recommended_route", "basis", "confidence",
        "supporting_sample_count", "counter_evidence", "unconfirmed",
        "frontier_review_required", "automation_candidate",
        "human_decision_preserved", "execution_started",
    }
    if not isinstance(recommendation, dict) or set(recommendation) != required:
        raise ValueError("a complete v3 recommendation is required")
    if recommendation["schema_version"] != SCHEMA_VERSION:
        raise ValueError("unsupported v3 recommendation schema")
    task_class = recommendation["task_class"]
    risk = recommendation["risk"]
    if (
        not isinstance(task_class, str)
        or not isinstance(risk, str)
        or task_class not in TASK_CLASSES
        or risk not in RISKS
    ):
        raise ValueError("invalid v3 recommendation classification")
    expected = recommend_route(
        observation,
        task_class=task_class,
        risk=risk,
    )
    if recommendation != expected:
        raise ValueError(
            "v3 recommendation does not match validated observation"
        )
    return expected


def _at_least(value: Any, minimum: float) -> bool:
    return value is not None and float(value) >= minimum


def _route_order(route: str) -> int:
    return {
        "local": 0,
        "lightweight_agent": 1,
        "frontier_agent": 2,
    }[route]


def _fallback_route(task_class: str, risk: str) -> str:
    if risk == "medium":
        return "lightweight_agent"
    if task_class in {"routine", "testing", "investigation"}:
        return "local"
    return "lightweight_agent"
