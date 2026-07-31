from __future__ import annotations

import json
import subprocess
import sys
import unittest

from local_workbench.v3_shadow import (
    MAX_INPUT_BYTES,
    parse_shadow_request,
    run_shadow_validation,
)


def _record(**changes: object) -> dict[str, object]:
    record: dict[str, object] = {
        "task_class": "testing",
        "risk": "low",
        "route": "local",
        "baseline_tokens": 1000,
        "actual_tokens": 600,
        "baseline_elapsed_seconds": 100,
        "actual_elapsed_seconds": 80,
        "baseline_rework_count": 1,
        "actual_rework_count": 1,
        "baseline_defect_count": 0,
        "actual_defect_count": 0,
        "baseline_approval_count": 1,
        "actual_approval_count": 1,
        "tests_passed": True,
        "acceptance_criteria_passed": True,
    }
    record.update(changes)
    return record


def _request(**changes: object) -> dict[str, object]:
    request: dict[str, object] = {
        "schema_version": "1.0",
        "data_origin": "anonymous_observed",
        "records": [_record() for _ in range(20)],
        "readiness_inputs": {
            "maintenance_hours_per_month": 2,
            "repeated_automation_occurrences": 3,
            "development_cost_recoverable": True,
        },
        "recommendation_requests": [{
            "task_class": "testing",
            "risk": "low",
        }],
    }
    request.update(changes)
    return request


class V3ShadowTests(unittest.TestCase):
    def test_twenty_task_gate_is_aggregated_but_execution_stays_disabled(self):
        result = run_shadow_validation(_request())

        self.assertEqual(result["observation"]["task_count"], 20)
        self.assertEqual(
            result["observation"]["measured_change"]["tokens"][
                "reduction_rate"
            ],
            0.4,
        )
        self.assertTrue(
            result["readiness"][
                "automatic_route_selection_conditions_met"
            ]
        )
        self.assertTrue(
            result["readiness"]["v3_advisory_scope_available"]
        )
        self.assertFalse(result["feature_enabled"])
        plan = result["recommendations"][0]["automation_plan"]
        self.assertFalse(plan["automatic_route_selection_allowed"])
        self.assertIn("feature_disabled", plan["blocked_reasons"])
        self.assertFalse(result["task_execution_allowed"])
        self.assertFalse(result["execution_started"])
        self.assertNotIn("records", result)

    def test_task_content_identifiers_paths_and_secrets_are_rejected(self):
        forbidden = ("task_text", "task_id", "path", "secret")
        for field in forbidden:
            with self.subTest(field=field):
                payload = _request()
                payload["records"][0][field] = "not-accepted"
                with self.assertRaisesRegex(ValueError, "anonymous v3"):
                    run_shadow_validation(payload)

    def test_shadow_schema_and_json_are_strict(self):
        with self.assertRaisesRegex(ValueError, "exactly v3 shadow"):
            run_shadow_validation({**_request(), "task_id": "forbidden"})
        with self.assertRaisesRegex(ValueError, "duplicate JSON key"):
            parse_shadow_request(b'{"schema_version":"1.0","schema_version":"1.0"}')
        with self.assertRaisesRegex(ValueError, "non-finite"):
            parse_shadow_request(b'{"value":Infinity}')
        with self.assertRaisesRegex(ValueError, "size limit"):
            parse_shadow_request(b" " * (MAX_INPUT_BYTES + 1))

    def test_module_cli_reads_stdin_and_returns_aggregate_only(self):
        payload = _request(data_origin="synthetic")
        completed = subprocess.run(
            [sys.executable, "-m", "local_workbench.v3_shadow"],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            check=False,
        )

        self.assertEqual(completed.returncode, 0, completed.stderr)
        output = json.loads(completed.stdout)
        self.assertEqual(output["mode"], "v3_shadow_validation")
        self.assertEqual(output["observation"]["task_count"], 20)
        self.assertNotIn("records", output)
        self.assertTrue(output["advisory_only"])
        self.assertFalse(output["feature_enabled"])
        self.assertFalse(output["task_execution_allowed"])

        malformed = _request(data_origin=[])
        rejected = subprocess.run(
            [sys.executable, "-m", "local_workbench.v3_shadow"],
            input=json.dumps(malformed),
            text=True,
            capture_output=True,
            check=False,
        )
        self.assertEqual(rejected.returncode, 2)
        self.assertEqual(rejected.stdout, "")
        self.assertEqual(
            json.loads(rejected.stderr),
            {
                "schema_version": "1.0",
                "ok": False,
                "error": "invalid_shadow_request",
            },
        )


if __name__ == "__main__":
    unittest.main()
