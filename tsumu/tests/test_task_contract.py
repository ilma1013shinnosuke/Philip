from __future__ import annotations

import unittest

from local_workbench.cli import execute, parser
from local_workbench.api import run_command
from local_workbench.task_contract import (
    build_task_contract,
    compare_alternatives,
)


class TaskContractTests(unittest.TestCase):
    def test_cli_builds_contract_without_starting_execution(self):
        payload = execute(parser().parse_args([
            "task", "contract",
            "--task", "既存parserで代替できるか確認",
            "--criterion", "決定的な結果",
            "--alternatives-json", "[]",
        ]))
        self.assertFalse(payload["data"]["execution_started"])
        self.assertEqual(
            payload["data"]["alternative_review"]["status"],
            "build_permitted",
        )

    def test_same_input_returns_same_contract(self):
        first = build_task_contract(
            "ログを検索して要約",
            criteria=["秘密情報を出さない"],
            alternatives=[],
        )
        second = build_task_contract(
            "ログを検索して要約",
            criteria=["秘密情報を出さない"],
            alternatives=[],
        )
        self.assertEqual(first, second)
        self.assertFalse(first["execution_started"])

    def test_unknown_alternatives_stop_new_implementation(self):
        contract = build_task_contract("新しいparserを実装")
        review = contract["alternative_review"]
        self.assertEqual(review["status"], "research_required")
        self.assertFalse(review["new_implementation_allowed"])
        self.assertEqual(contract["readiness"]["status"], "blocked")
        self.assertIn(
            "alternative_research_required",
            contract["readiness"]["blocked_reasons"],
        )

    def test_suitable_low_burden_alternative_is_recommended(self):
        candidates = [
            {
                "name": "large-framework",
                "kind": "library",
                "applicable": True,
                "license_acceptable": True,
                "safety_acceptable": True,
                "maintained": True,
                "size_mb": 30,
                "dependency_count": 10,
                "migration_risk": "medium",
            },
            {
                "name": "existing-component",
                "kind": "internal",
                "applicable": True,
                "license_acceptable": True,
                "safety_acceptable": True,
                "maintained": True,
                "size_mb": 0,
                "dependency_count": 0,
                "migration_risk": "low",
            },
        ]
        result = compare_alternatives(candidates)
        self.assertEqual(result["status"], "reuse_recommended")
        self.assertEqual(result["recommendation"], "existing-component")
        self.assertFalse(result["new_implementation_allowed"])

    def test_high_risk_contract_requires_full_verification(self):
        contract = build_task_contract(
            "DB schemaと認証境界を変更",
            alternatives=[],
        )
        self.assertEqual(contract["verification"]["test_scope"], "full")
        self.assertTrue(
            contract["verification"]["frontier_review_required"]
        )
        self.assertEqual(contract["readiness"]["status"], "blocked")

    def test_read_only_api_exposes_task_contract(self):
        status, payload = run_command([
            "task", "contract",
            "--task", "既存設定を確認",
            "--alternatives-json", "[]",
        ])
        self.assertEqual(status, 200)
        self.assertFalse(payload["data"]["execution_started"])


if __name__ == "__main__":
    unittest.main()
