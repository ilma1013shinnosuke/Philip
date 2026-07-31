"""Strict stdin-only shadow validation runner for the Philip v3 core."""

from __future__ import annotations

import json
import sys
from typing import Any

from .v3_policy import (
    assess_v3_readiness,
    observe_task_outcomes,
    plan_limited_automation,
    recommend_route,
)


SCHEMA_VERSION = "1.0"
MAX_INPUT_BYTES = 2_000_000
MAX_RECOMMENDATIONS = 50
FEATURE_ENABLED = False
_REQUEST_FIELDS = {
    "schema_version",
    "data_origin",
    "records",
    "readiness_inputs",
    "recommendation_requests",
}
_READINESS_FIELDS = {
    "maintenance_hours_per_month",
    "repeated_automation_occurrences",
    "development_cost_recoverable",
}
_RECOMMENDATION_FIELDS = {"task_class", "risk"}


def run_shadow_validation(payload: dict[str, Any]) -> dict[str, Any]:
    """Evaluate anonymous scalars without persistence or task execution."""

    if not isinstance(payload, dict) or set(payload) != _REQUEST_FIELDS:
        raise ValueError("request must contain exactly v3 shadow fields")
    if payload["schema_version"] != SCHEMA_VERSION:
        raise ValueError("unsupported v3 shadow schema")
    readiness_inputs = payload["readiness_inputs"]
    if (
        not isinstance(readiness_inputs, dict)
        or set(readiness_inputs) != _READINESS_FIELDS
    ):
        raise ValueError("readiness_inputs must contain exactly required fields")
    requests = _validated_recommendation_requests(
        payload["recommendation_requests"]
    )
    observation = observe_task_outcomes(
        payload["records"],
        data_origin=payload["data_origin"],
    )
    readiness = assess_v3_readiness(
        observation,
        maintenance_hours_per_month=(
            readiness_inputs["maintenance_hours_per_month"]
        ),
        repeated_automation_occurrences=(
            readiness_inputs["repeated_automation_occurrences"]
        ),
        development_cost_recoverable=(
            readiness_inputs["development_cost_recoverable"]
        ),
    )
    repeated = readiness_inputs["repeated_automation_occurrences"]
    recommendations = []
    for request in requests:
        recommendation = recommend_route(
            observation,
            task_class=request["task_class"],
            risk=request["risk"],
        )
        automation = plan_limited_automation(
            recommendation,
            observation=observation,
            feature_enabled=FEATURE_ENABLED,
            policy_enabled=False,
            reversible=True,
            repeated_occurrences=repeated if repeated is not None else 0,
            maintenance_hours_per_month=(
                readiness_inputs["maintenance_hours_per_month"]
            ),
            development_cost_recoverable=(
                readiness_inputs["development_cost_recoverable"]
            ),
        )
        recommendations.append({
            "recommendation": recommendation,
            "automation_plan": automation,
        })
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "v3_shadow_validation",
        "feature_enabled": FEATURE_ENABLED,
        "advisory_only": True,
        "observation": observation,
        "readiness": readiness,
        "recommendations": recommendations,
        "privacy": {
            "stdin_only": True,
            "anonymous_scalar_fields_only": True,
            "raw_records_returned": False,
            "persistence": False,
            "network_access": False,
        },
        "task_execution_allowed": False,
        "execution_started": False,
    }


def parse_shadow_request(raw: bytes) -> dict[str, Any]:
    """Parse bounded UTF-8 JSON, rejecting duplicate keys and constants."""

    if not isinstance(raw, bytes) or len(raw) > MAX_INPUT_BYTES:
        raise ValueError("shadow input must be bytes within size limit")
    try:
        parsed = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object,
            parse_constant=_reject_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("shadow input must be strict UTF-8 JSON") from exc
    if not isinstance(parsed, dict):
        raise ValueError("shadow input must be a JSON object")
    return parsed


def main() -> int:
    raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
    try:
        result = run_shadow_validation(parse_shadow_request(raw))
    except ValueError:
        error = {
            "schema_version": SCHEMA_VERSION,
            "ok": False,
            "error": "invalid_shadow_request",
        }
        print(json.dumps(error, sort_keys=True), file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True, separators=(",", ":")))
    return 0


def _validated_recommendation_requests(
    requests: Any,
) -> list[dict[str, str]]:
    if not isinstance(requests, list) or len(requests) > MAX_RECOMMENDATIONS:
        raise ValueError("recommendation_requests must be a bounded list")
    normalized = []
    for request in requests:
        if not isinstance(request, dict) or set(request) != _RECOMMENDATION_FIELDS:
            raise ValueError("recommendation request has invalid fields")
        task_class = request["task_class"]
        risk = request["risk"]
        if not isinstance(task_class, str) or not isinstance(risk, str):
            raise ValueError("recommendation values must be strings")
        normalized.append({"task_class": task_class, "risk": risk})
    keys = [(item["task_class"], item["risk"]) for item in normalized]
    if len(set(keys)) != len(keys):
        raise ValueError("recommendation requests must be unique")
    return sorted(
        normalized,
        key=lambda item: (item["task_class"], item["risk"]),
    )


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    output = {}
    for key, value in pairs:
        if key in output:
            raise ValueError("duplicate JSON key")
        output[key] = value
    return output


def _reject_constant(_: str) -> None:
    raise ValueError("non-finite JSON constant")


if __name__ == "__main__":
    raise SystemExit(main())
