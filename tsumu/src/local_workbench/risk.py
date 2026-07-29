"""Shared deterministic task-risk classification."""
from __future__ import annotations

import re
from typing import Any

RISK_RULES = (
    (
        "architecture_or_boundary",
        r"(?i)\b(architecture|architectural|design|layer boundary|decision criteria|policy change)\b|"
        r"設計|層境界|判断基準|評価基準|方針(?:変更|追加|見直し)|アーキテクチャ",
    ),
    (
        "secret_or_security",
        r"(?i)\b(secret|credential|security|authentication|authorization)\b|"
        r"秘密|認証|認可|セキュリティ",
    ),
    (
        "git_history",
        r"(?i)\b(rebase|rewrite history|git history|force push)\b|Git履歴|履歴変更",
    ),
    (
        "database_change",
        r"(?i)\b(database change|database migration|schema migration|db change|"
        r"indexeddb|migration)\b|DB変更|データベース変更|"
        r"スキーマ(?:変更|移行)|マイグレーション",
    ),
    ("deletion", r"(?i)\b(delete|remove permanently)\b|削除"),
    (
        "external_service",
        r"(?i)\b(external api|external service|webhook)\b|外部API|外部サービス",
    ),
    (
        "device_operation",
        r"(?i)\b(device operation|iot operation|actuator)\b|実機操作|機器操作",
    ),
    (
        "high_impact_device_review",
        r"(?i)\b(high[- ]impact|critical|safety[- ]critical)\s+"
        r"(device|equipment)\b|"
        r"(?:高影響|重要|安全重要)(?:機器|設備)|"
        r"(?:機器|設備).{0,12}(?:横断検証|横断確認)",
    ),
    (
        "production",
        r"(?i)\b(production|deploy|release)\b|本番|デプロイ|リリース",
    ),
    (
        "insufficient_evidence",
        r"(?i)\b(insufficient evidence|unknown evidence)\b|根拠不足|判定不能",
    ),
    (
        "multi_agent_integration",
        r"(?i)\b(multi[- ]agent|merge agent results)\b|複数Agent|Agent成果",
    ),
)


def classify_task_risk(task: str) -> dict[str, Any]:
    reasons = [
        name for name, pattern in RISK_RULES if re.search(pattern, task)
    ]
    critical = {
        "secret_or_security", "deletion", "device_operation",
        "database_change", "high_impact_device_review",
    }
    high_risk = bool(reasons)
    return {
        "reasons": reasons,
        "high_risk": high_risk,
        "risk": (
            "critical" if critical.intersection(reasons)
            else "high" if reasons
            else "low"
        ),
        "architectural": "architecture_or_boundary" in reasons,
        "frontier_review_required": high_risk,
        "compression_relaxed": high_risk,
        "recommended_max_facts": 14 if high_risk else 7,
    }
