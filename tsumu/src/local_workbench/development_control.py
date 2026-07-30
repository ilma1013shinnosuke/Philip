"""Integrated, read-only development control path for Philip v2."""

from __future__ import annotations

from typing import Any

from .handoff import build_handoff
from .portfolio import summarize_projects
from .reuse_store import lookup as reuse_lookup
from .task_contract import build_task_contract

SCHEMA_VERSION = "2.0"


def prepare_control(
    task: str,
    *,
    criteria: list[str] | None = None,
    alternatives: list[dict[str, Any]] | None = None,
    reuse_conditions: dict[str, Any] | None = None,
    fact_ids: list[str] | None = None,
    counter_evidence: list[str] | None = None,
    unresolved: list[str] | None = None,
    files: list[str] | None = None,
    forbidden_actions: list[str] | None = None,
    verification_commands: list[str] | None = None,
    project_states: list[dict[str, Any]] | None = None,
    input_characters: int | None = None,
    gemini_available: bool = False,
) -> dict[str, Any]:
    contract = build_task_contract(
        task,
        criteria=criteria,
        alternatives=alternatives,
    )
    reuse = (
        reuse_lookup(reuse_conditions)
        if reuse_conditions is not None else {
            "reusable": False,
            "fingerprint": None,
            "reasons": ["reuse_conditions_not_supplied"],
            "summary": None,
        }
    )
    portfolio = (
        summarize_projects(project_states)
        if project_states is not None else {
            "projects": [],
            "counts": {},
            "conflicts": [],
            "safe_to_start_next_heavy_task": True,
            "human_decision_required": False,
            "execution_started": False,
        }
    )
    blocked_reasons = list(contract["readiness"]["blocked_reasons"])
    if portfolio["human_decision_required"]:
        blocked_reasons.append("cross_project_conflict_requires_decision")
    if blocked_reasons:
        status = "blocked"
    elif reuse["reusable"]:
        status = "reusable_result_available"
    else:
        status = "ready_for_codex"
    handoff = None
    if status == "ready_for_codex":
        handoff = build_handoff(
            contract,
            fact_ids=fact_ids,
            counter_evidence=counter_evidence,
            unresolved=unresolved,
            files=files,
            forbidden_actions=forbidden_actions,
            verification_commands=verification_commands,
            next_action=contract["goal"],
            done_when=contract["done_when"],
            input_characters=input_characters,
            gemini_available=gemini_available,
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "blocked_reasons": blocked_reasons,
        "task_contract": contract,
        "reuse": reuse,
        "portfolio": portfolio,
        "handoff": handoff,
        "pipeline": [
            {
                "stage": "task_contract",
                "status": (
                    "blocked" if contract["readiness"]["status"] == "blocked"
                    else "complete"
                ),
            },
            {
                "stage": "evidence_reuse",
                "status": "reused" if reuse["reusable"] else "not_reused",
            },
            {
                "stage": "project_conflict_gate",
                "status": (
                    "blocked" if portfolio["human_decision_required"]
                    else "complete"
                ),
            },
            {
                "stage": "ai_handoff",
                "status": "prepared" if handoff is not None else "not_started",
            },
            {
                "stage": "implementation",
                "status": "not_started",
            },
            {
                "stage": "verification",
                "status": "not_started",
            },
            {
                "stage": "savings_measurement",
                "status": "not_started",
            },
        ],
        "safety": {
            "execution_started": False,
            "ai_started": False,
            "external_write_started": False,
            "human_decision_preserved": True,
        },
    }


def finalize_control(
    control: dict[str, Any],
    *,
    verification: dict[str, Any],
    savings_measurement: dict[str, Any],
) -> dict[str, Any]:
    if not isinstance(control, dict) or control.get("schema_version") != "2.0":
        raise ValueError("a v2 control payload is required")
    if control.get("status") not in {
        "ready_for_codex", "reusable_result_available"
    }:
        raise ValueError("blocked control payload cannot be finalized")
    required = {
        "tests_passed",
        "acceptance_criteria_passed",
        "diff_check_passed",
        "secret_scan_passed",
    }
    if not isinstance(verification, dict) or set(verification) != required:
        raise ValueError("verification must contain exactly required gates")
    failed = sorted(
        field for field in required if verification[field] is not True
    )
    measurement_id = (
        savings_measurement.get("measurement_id")
        if isinstance(savings_measurement, dict) else None
    )
    if not isinstance(measurement_id, str) or not measurement_id:
        raise ValueError("savings measurement_id is required")
    status = "done" if not failed else "verification_failed"
    return {
        "schema_version": SCHEMA_VERSION,
        "control_status": status,
        "verification": verification,
        "failed_gates": failed,
        "savings_measurement": {
            "measurement_id": measurement_id,
            "evidence_content_stored": False,
        },
        "pipeline": [
            {"stage": "task_contract", "status": "complete"},
            {
                "stage": "evidence_reuse",
                "status": (
                    "reused"
                    if control.get("reuse", {}).get("reusable")
                    else "complete"
                ),
            },
            {"stage": "project_conflict_gate", "status": "complete"},
            {"stage": "ai_handoff", "status": "complete"},
            {"stage": "implementation", "status": "complete"},
            {
                "stage": "verification",
                "status": "complete" if not failed else "failed",
            },
            {"stage": "savings_measurement", "status": "complete"},
        ],
        "external_write_started": False,
    }
