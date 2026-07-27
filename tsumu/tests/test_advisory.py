from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.advisory import action_plan, route_recommend
from local_workbench.api import run_command
from local_workbench.store import add_project


class AdvisoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        self.env = patch.dict(os.environ, {"WORKBENCH_HOME": str(root / "state")})
        self.env.start()
        add_project("demo", self.repo)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_router_is_deterministic_and_never_executes(self):
        routine = route_recommend("ログを検索して要約")
        critical = route_recommend("層境界とセキュリティ設計を変更")
        self.assertEqual(routine["recommended_capability"], "local")
        self.assertEqual(critical["recommended_capability"], "frontier_agent")
        self.assertTrue(critical["final_frontier_review_required"])
        self.assertFalse(critical["execution_started"])
        self.assertEqual(
            critical, route_recommend("層境界とセキュリティ設計を変更")
        )
        japanese_design = route_recommend(
            "判断基準へ分解して設計する"
        )
        self.assertEqual(
            japanese_design["recommended_capability"], "frontier_agent"
        )
        self.assertTrue(japanese_design["final_frontier_review_required"])

    def test_action_plan_is_exact_bounded_and_plan_only(self):
        plan = action_plan("demo", "delete", ["old.txt"])
        self.assertEqual(plan["exact_targets"], ["old.txt"])
        self.assertTrue(plan["approval_required"])
        self.assertFalse(plan["execution_started"])
        with self.assertRaises(ValueError):
            action_plan("demo", "delete", ["../outside"])

    def test_local_api_exposes_advice_read_only(self):
        status, payload = run_command([
            "route", "recommend", "--project", "demo",
            "--task", "Adapter設計レビュー",
        ])
        self.assertEqual(status, 200)
        self.assertFalse(payload["data"]["execution_started"])
        status, payload = run_command([
            "plan", "action", "--project", "demo", "--kind", "write",
            "--target", "src/example.py",
        ])
        self.assertEqual(status, 200)
        self.assertTrue(payload["data"]["approval_required"])


if __name__ == "__main__":
    unittest.main()
