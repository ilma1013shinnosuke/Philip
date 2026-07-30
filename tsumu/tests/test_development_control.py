from __future__ import annotations

import json
import os
import tempfile
import unittest
from unittest.mock import patch

from local_workbench.api import run_command
from local_workbench.development_control import (
    finalize_control,
    prepare_control,
)


class DevelopmentControlTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ, {"WORKBENCH_HOME": self.temp.name}
        )
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_ready_path_prepares_handoff_without_execution(self):
        result = prepare_control(
            "既存moduleの限定修正",
            criteria=["関連test成功"],
            alternatives=[],
            fact_ids=["fact-1"],
            files=["src/module.py"],
        )
        self.assertEqual(result["status"], "ready_for_codex")
        self.assertIsNotNone(result["handoff"])
        self.assertFalse(result["safety"]["execution_started"])
        self.assertEqual(
            result["pipeline"][3]["status"], "prepared"
        )

    def test_unknown_alternatives_and_high_risk_stop(self):
        result = prepare_control("DB schemaと認証境界を変更")
        self.assertEqual(result["status"], "blocked")
        self.assertIsNone(result["handoff"])
        self.assertIn(
            "alternative_research_required", result["blocked_reasons"]
        )
        self.assertIn(
            "high_risk_human_review_required", result["blocked_reasons"]
        )

    def test_cross_project_conflict_stops_before_handoff(self):
        result = prepare_control(
            "限定修正",
            alternatives=[],
            project_states=[
                {
                    "project": "philip",
                    "state": "running",
                    "priority": 2,
                    "targets": ["shared"],
                    "resource": "light",
                },
                {
                    "project": "hestia",
                    "state": "ready",
                    "priority": 1,
                    "targets": ["shared"],
                    "resource": "light",
                },
            ],
        )
        self.assertEqual(result["status"], "blocked")
        self.assertIsNone(result["handoff"])

    def test_read_only_api_exposes_integrated_control(self):
        status, payload = run_command([
            "control", "prepare",
            "--task", "限定修正",
            "--alternatives-json", "[]",
            "--project-states-json", json.dumps([]),
        ])
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["status"], "ready_for_codex")
        self.assertFalse(payload["data"]["safety"]["ai_started"])

    def test_finalize_requires_all_gates_and_measurement(self):
        control = prepare_control("限定修正", alternatives=[])
        result = finalize_control(
            control,
            verification={
                "tests_passed": True,
                "acceptance_criteria_passed": True,
                "diff_check_passed": True,
                "secret_scan_passed": True,
            },
            savings_measurement={"measurement_id": "sm-demo"},
        )
        self.assertEqual(result["control_status"], "done")
        self.assertEqual(result["failed_gates"], [])
        self.assertFalse(result["external_write_started"])

    def test_finalize_does_not_mark_failed_gate_done(self):
        control = prepare_control("限定修正", alternatives=[])
        result = finalize_control(
            control,
            verification={
                "tests_passed": False,
                "acceptance_criteria_passed": True,
                "diff_check_passed": True,
                "secret_scan_passed": True,
            },
            savings_measurement={"measurement_id": "sm-demo"},
        )
        self.assertEqual(result["control_status"], "verification_failed")
        self.assertEqual(result["failed_gates"], ["tests_passed"])


if __name__ == "__main__":
    unittest.main()
