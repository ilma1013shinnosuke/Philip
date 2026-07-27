"""Deterministic, read-only routing and safety advice.

This module never starts a model, changes a repository, or grants approval.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .store import project as project_row
from .risk import classify_task_risk

SCHEMA_VERSION = "1.1"

_CROSS_RULE = re.compile(
    r"(?i)\b(across|cross[-_ ]cutting|multiple files|multiple repositories|migration|refactor)\b|"
    r"横断|複数ファイル|複数リポジトリ|移行|リファクタ"
)
_ROUTINE_RULE = re.compile(
    r"(?i)\b(search|locate|format|rename|summarize log|run tests|lint|report)\b|"
    r"検索|場所|整形|名前変更|ログ要約|テスト実行|レポート"
)


def route_recommend(task: str) -> dict[str, Any]:
    if not task.strip() or len(task) > 4000:
        raise ValueError("task must be 1-4000 characters")
    risk_classification = classify_task_risk(task)
    frontier_reasons = risk_classification["reasons"]
    architectural = "architecture_or_boundary" in frontier_reasons
    cross_cutting = bool(_CROSS_RULE.search(task))
    routine = bool(_ROUTINE_RULE.search(task))
    if architectural:
        complexity = "architectural"
    elif cross_cutting or len(task.split()) > 30:
        complexity = "cross_cutting"
    elif routine:
        complexity = "routine"
    else:
        complexity = "bounded"
    risk = (
        "medium"
        if not frontier_reasons and cross_cutting
        else risk_classification["risk"]
    )
    capability = (
        "frontier_agent" if frontier_reasons
        else "local" if routine
        else "lightweight_agent"
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "schema_compatibility": ["1.0"],
        "risk": risk,
        "complexity": complexity,
        "recommended_capability": capability,
        "recommended_reasoning": (
            "high" if frontier_reasons or architectural
            else "medium" if cross_cutting or complexity == "bounded"
            else "low"
        ),
        "parallelism": 1 if frontier_reasons or architectural else 2 if cross_cutting else 1,
        "final_frontier_review_required": bool(frontier_reasons),
        "reasons": frontier_reasons or [
            "deterministic_local_rule" if routine else "bounded_task_rule"
        ],
        "confidence": "high" if frontier_reasons or routine else "medium",
        "execution_started": False,
    }


_ACTION_POLICY = {
    "write": ("high", "Existing project files may change.", "Restore from the reviewed diff or backup."),
    "delete": ("critical", "Selected project data may be removed.", "Restore from backup or version control."),
    "git": ("high", "Git refs, index, or working tree may change.", "Use the recorded ref and inverse Git operation."),
    "db": ("critical", "Stored records or schema may change.", "Restore the verified database backup."),
    "external_api": ("critical", "An external system may receive a request.", "Use the provider-specific compensating action."),
    "device": ("critical", "A registered physical device may change state.", "Apply the verified safe-state procedure."),
}


def _safe_targets(project: str, action: str, targets: list[str]) -> list[str]:
    if not targets or len(targets) > 50:
        raise ValueError("one to fifty exact targets are required")
    root = Path(project_row(project)["root"]).resolve()
    output = []
    for raw in targets:
        if not raw or len(raw) > 500 or "\x00" in raw:
            raise ValueError("targets must be short non-empty identifiers")
        if action in {"external_api", "device"}:
            if raw not in {"registered_external_service", "registered_device"}:
                raise ValueError("external and device plans accept registered capability labels only")
            output.append(raw)
            continue
        path = Path(raw)
        if path.is_absolute():
            resolved = path.resolve(strict=False)
            if not resolved.is_relative_to(root):
                raise ValueError("target must be inside the registered project")
            output.append(resolved.relative_to(root).as_posix())
        else:
            if ".." in path.parts:
                raise ValueError("target must not escape the registered project")
            output.append(path.as_posix())
    return sorted(set(output))


def action_plan(project: str, action: str, targets: list[str]) -> dict[str, Any]:
    if action not in _ACTION_POLICY:
        raise ValueError(f"unsupported planned action: {action}")
    safe_targets = _safe_targets(project, action, targets)
    risk, impact, rollback = _ACTION_POLICY[action]
    created = datetime.now(timezone.utc)
    material = {
        "project": project, "action": action, "targets": safe_targets,
        "policy": "advisory-v1",
    }
    digest = hashlib.sha256(json.dumps(
        material, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    return {
        "schema_version": SCHEMA_VERSION,
        "schema_compatibility": ["1.0"],
        "action_id": f"plan-{digest[:16]}",
        "risk": risk,
        "exact_targets": safe_targets,
        "expected_impact": impact,
        "rollback": rollback,
        "verification": "Re-run index, relevant tests, security scan, and inspect the exact diff.",
        "approval_required": True,
        "expires_at": (created + timedelta(minutes=15)).isoformat(),
        "input_digest": digest,
        "execution_started": False,
    }
