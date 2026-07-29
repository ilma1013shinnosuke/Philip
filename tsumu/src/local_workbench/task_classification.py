"""Deterministic task-class labels used by measurements and future routing."""
from __future__ import annotations

TASK_CLASS_RULES = (
    ("security", ("security", "secret", "credential", "認証", "秘密", "脆弱")),
    ("architecture", ("architecture", "design", "boundary", "設計", "境界", "構造")),
    ("database", ("database", "schema", "migration", " db ", "データベース", "移行")),
    ("git", ("git", "commit", "push", "merge", "履歴")),
    ("external_or_device", ("api", "network", "device", "実機", "外部", "lan")),
    ("testing", ("test", "pytest", "lint", "build", "テスト", "試験", "検証")),
    ("implementation", ("implement", "code", "fix", "実装", "改修", "修正")),
    ("investigation", ("search", "inspect", "review", "調査", "確認", "分析")),
)


def classify_task(task: str) -> str:
    padded = f" {task.lower()} "
    for task_class, terms in TASK_CLASS_RULES:
        if any(term in padded for term in terms):
            return task_class
    return "routine"
