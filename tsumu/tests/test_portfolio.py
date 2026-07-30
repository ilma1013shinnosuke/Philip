from __future__ import annotations

import json
import unittest

from local_workbench.api import run_command
from local_workbench.portfolio import summarize_projects


class PortfolioTests(unittest.TestCase):
    def records(self):
        return [
            {
                "project": "philip",
                "state": "running",
                "priority": 2,
                "targets": ["shared-schema"],
                "resource": "heavy",
            },
            {
                "project": "hestia",
                "state": "ready",
                "priority": 1,
                "targets": ["shared-schema"],
                "resource": "light",
            },
        ]

    def test_conflicts_are_deterministic_and_do_not_execute(self):
        first = summarize_projects(self.records())
        second = summarize_projects(list(reversed(self.records())))
        self.assertEqual(first, second)
        self.assertTrue(first["human_decision_required"])
        self.assertFalse(first["execution_started"])
        self.assertFalse(first["safe_to_start_next_heavy_task"])

    def test_read_only_api_summarizes_supplied_states(self):
        status, payload = run_command([
            "portfolio", "summarize",
            "--states-json", json.dumps(self.records()),
        ])
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["counts"]["running"], 1)


if __name__ == "__main__":
    unittest.main()
