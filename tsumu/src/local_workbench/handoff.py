"""One-way, content-minimized AI handoff planning for Philip v1.9."""

from __future__ import annotations

import hashlib
import json
from typing import Any

SCHEMA_VERSION = "1.0"


def _strings(
    values: list[Any] | None,
    field: str,
    *,
    limit: int = 50,
    item_limit: int = 500,
) -> list[str]:
    clean = []
    for value in values or []:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{field} must contain non-empty strings")
        normalized = " ".join(value.split())
        if len(normalized) > item_limit:
            raise ValueError(f"{field} item is too long")
        clean.append(normalized)
    if len(clean) > limit:
        raise ValueError(f"{field} contains too many items")
    return sorted(set(clean))


def build_handoff(
    contract: dict[str, Any],
    *,
    fact_ids: list[str] | None = None,
    counter_evidence: list[str] | None = None,
    unresolved: list[str] | None = None,
    files: list[str] | None = None,
    forbidden_actions: list[str] | None = None,
    verification_commands: list[str] | None = None,
    next_action: str,
    done_when: list[str] | None = None,
    input_characters: int | None = None,
    gemini_available: bool = False,
) -> dict[str, Any]:
    if not isinstance(contract, dict) or not contract.get("contract_id"):
        raise ValueError("a Task Contract is required")
    if not isinstance(next_action, str) or not next_action.strip():
        raise ValueError("next_action is required")
    if input_characters is not None and (
        isinstance(input_characters, bool)
        or not isinstance(input_characters, int)
        or input_characters < 0
    ):
        raise ValueError("input_characters must be non-negative or null")
    facts = _strings(fact_ids, "fact_ids", item_limit=128)
    unresolved_values = _strings(unresolved, "unresolved")
    use_gemini = bool(
        gemini_available
        and input_characters is not None
        and input_characters >= 20_000
    )
    route = "gemini_then_codex" if use_gemini else "codex_only"
    payload = {
        "task_contract": {
            "contract_id": contract["contract_id"],
            "goal": contract.get("goal"),
            "done_when": contract.get("done_when") or [],
            "risk": contract.get("risk"),
            "readiness": contract.get("readiness"),
        },
        "confirmed_fact_ids": facts,
        "counter_evidence": _strings(
            counter_evidence, "counter_evidence"
        ),
        "unresolved": unresolved_values,
        "files": _strings(files, "files"),
        "forbidden_actions": _strings(
            forbidden_actions, "forbidden_actions"
        ),
        "verification_commands": _strings(
            verification_commands, "verification_commands"
        ),
        "next_action": " ".join(next_action.split()),
        "done_when": _strings(done_when, "done_when"),
    }
    digest = hashlib.sha256(json.dumps(
        payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    return {
        "schema_version": SCHEMA_VERSION,
        "handoff_id": f"ho-{digest[:24]}",
        "route": route,
        "stages": (
            [
                {
                    "provider": "gemini",
                    "role": "single_pass_long_input_structuring",
                },
                {
                    "provider": "codex",
                    "role": "source_verification_implementation_testing",
                },
            ]
            if use_gemini else [
                {
                    "provider": "codex",
                    "role": "source_verification_implementation_testing",
                }
            ]
        ),
        "fallback": "codex_only",
        "quality_gate_owner": "philip",
        "payload": payload,
        "content_policy": {
            "conversation_history_stored": False,
            "secret_values_allowed": False,
            "raw_log_duplication_allowed": False,
            "fact_references_preferred": True,
        },
        "execution_started": False,
    }
