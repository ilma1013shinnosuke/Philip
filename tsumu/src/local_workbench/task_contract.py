"""Deterministic Task Contract and pre-build alternative comparison."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .advisory import route_recommend
from .task_classification import classify_task

SCHEMA_VERSION = "1.0"
_MIGRATION_RISK = {"low": 0, "medium": 1, "high": 2}
_CANDIDATE_FIELDS = {
    "name",
    "kind",
    "applicable",
    "license_acceptable",
    "safety_acceptable",
    "maintained",
    "size_mb",
    "dependency_count",
    "migration_risk",
    "notes",
}


def _short_text(value: Any, field: str, limit: int = 500) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} must be a non-empty string")
    clean = " ".join(value.split())
    if len(clean) > limit:
        raise ValueError(f"{field} is too long")
    return clean


def compare_alternatives(
    candidates: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    if candidates is None:
        return {
            "status": "research_required",
            "candidates": [],
            "recommendation": None,
            "new_implementation_allowed": False,
            "reason": "alternative_facts_not_supplied",
        }
    if len(candidates) > 20:
        raise ValueError("at most 20 alternatives may be compared")
    normalized = []
    for candidate in candidates:
        if not isinstance(candidate, dict) or not set(candidate) <= (
            _CANDIDATE_FIELDS
        ):
            raise ValueError("alternative contains unknown fields")
        migration_risk = candidate.get("migration_risk")
        if migration_risk not in _MIGRATION_RISK:
            raise ValueError("migration_risk must be low, medium, or high")
        size = candidate.get("size_mb")
        dependencies = candidate.get("dependency_count")
        if (
            isinstance(size, bool)
            or not isinstance(size, (int, float))
            or size < 0
        ):
            raise ValueError("size_mb must be non-negative")
        if (
            isinstance(dependencies, bool)
            or not isinstance(dependencies, int)
            or dependencies < 0
        ):
            raise ValueError("dependency_count must be non-negative")
        normalized.append({
            "name": _short_text(candidate.get("name"), "alternative name", 100),
            "kind": _short_text(candidate.get("kind"), "alternative kind", 50),
            "applicable": candidate.get("applicable") is True,
            "license_acceptable":
                candidate.get("license_acceptable") is True,
            "safety_acceptable": candidate.get("safety_acceptable") is True,
            "maintained": candidate.get("maintained") is True,
            "size_mb": float(size),
            "dependency_count": dependencies,
            "migration_risk": migration_risk,
            "notes": (
                _short_text(candidate["notes"], "alternative notes")
                if candidate.get("notes") else None
            ),
        })
    normalized.sort(key=lambda item: item["name"].casefold())
    suitable = [
        item for item in normalized
        if item["applicable"]
        and item["license_acceptable"]
        and item["safety_acceptable"]
        and item["maintained"]
    ]
    selected = min(
        suitable,
        key=lambda item: (
            _MIGRATION_RISK[item["migration_risk"]],
            item["dependency_count"],
            item["size_mb"],
            item["name"].casefold(),
        ),
        default=None,
    )
    return {
        "status": "reuse_recommended" if selected else "build_permitted",
        "candidates": normalized,
        "recommendation": selected["name"] if selected else None,
        "new_implementation_allowed": selected is None,
        "reason": (
            "suitable_existing_alternative"
            if selected else "no_suitable_existing_alternative"
        ),
    }


def build_task_contract(
    task: str,
    *,
    criteria: list[str] | None = None,
    alternatives: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    goal = _short_text(task, "task", 4000)
    done_when = [
        _short_text(value, "acceptance criterion")
        for value in (criteria or [])
    ]
    if len(done_when) > 20:
        raise ValueError("at most 20 acceptance criteria are allowed")
    routing = route_recommend(" ".join([goal, *done_when]))
    alternative_review = compare_alternatives(alternatives)
    high_risk = routing["final_frontier_review_required"]
    blocked_reasons = []
    if high_risk:
        blocked_reasons.append("high_risk_human_review_required")
    if alternative_review["status"] == "research_required":
        blocked_reasons.append("alternative_research_required")
    if alternative_review["status"] == "reuse_recommended":
        blocked_reasons.append("existing_alternative_decision_required")
    material = {
        "goal": goal,
        "done_when": done_when,
        "task_class": classify_task(goal),
        "risk": routing["risk"],
        "alternative_review": alternative_review,
    }
    digest = hashlib.sha256(json.dumps(
        material, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    return {
        "schema_version": SCHEMA_VERSION,
        "contract_id": f"tc-{digest[:24]}",
        "goal": goal,
        "done_when": done_when,
        "scope": {"exact_targets": [], "target_discovery_required": True},
        "constraints": [
            "preserve_existing_compatibility",
            "no_unapproved_external_or_destructive_action",
        ],
        "task_class": material["task_class"],
        "risk": routing["risk"],
        "risk_reasons": routing["reasons"],
        "route": {
            "capability": routing["recommended_capability"],
            "reasoning": routing["recommended_reasoning"],
            "parallelism": routing["parallelism"],
        },
        "required_evidence": (
            ["original_sources", "impact_scope", "counter_evidence"]
            if high_risk else ["affected_files", "related_tests"]
        ),
        "verification": {
            "test_scope": "full" if high_risk else "related",
            "frontier_review_required": high_risk,
            "diff_check_required": True,
            "secret_scan_required": True,
        },
        "rollback": "Restore the reviewed file diff and preserve existing data.",
        "alternative_review": alternative_review,
        "readiness": {
            "status": "blocked" if blocked_reasons else "ready_for_planning",
            "blocked_reasons": blocked_reasons,
            "human_decision_required": bool(blocked_reasons),
        },
        "execution_started": False,
    }
