from __future__ import annotations

import unittest

from local_workbench.savings import (
    _measurement_breakdown as ledger_measurement_breakdown,
)
from local_workbench.savings_reporting import measurement_breakdown


class SavingsReportingTests(unittest.TestCase):
    def test_measurement_breakdown_keeps_legacy_contract(self):
        aggregate = {
            "hard_measured": {
                "candidate_bytes": 1000,
                "full_bytes": 1000,
                "transmitted_bytes": 200,
                "suppressed_bytes": 800,
                "reduction_rate": 0.8,
                "local_runtime_ms": 10,
                "total_input_tokens": None,
                "total_output_tokens": None,
                "external_task_elapsed_seconds": None,
                "snapshot_reuse": {
                    "repository_reread_bytes_avoided": 2000,
                },
            },
            "estimated": {
                "estimated_saved_input_tokens": 200,
                "estimated_time_saved_seconds_range": [1.0, 2.0],
                "token_estimator": {"name": "test"},
                "time_estimator": {"name": "test"},
            },
        }
        counterfactual = {
            "comparison_count": 1,
            "quality_verified_comparison_count": 1,
            "verified_actual_tokens_saved": 50,
            "verified_actual_elapsed_seconds_saved": 5,
        }
        result = measurement_breakdown(aggregate, counterfactual)
        self.assertEqual(
            result,
            ledger_measurement_breakdown(aggregate, counterfactual),
        )
        self.assertEqual(
            result["potential"][
                "potential_repository_reread_tokens_avoided"
            ],
            500,
        )
        self.assertTrue(result["verified"]["gate_eligible"])

    def test_unverified_data_never_becomes_gate_eligible(self):
        aggregate = {
            "hard_measured": {
                "snapshot_reuse": {
                    "repository_reread_bytes_avoided": None,
                },
            },
            "estimated": {},
        }
        result = measurement_breakdown(aggregate, None)
        self.assertEqual(
            result["verified"]["actual_reduction_status"], "unverified"
        )
        self.assertFalse(result["verified"]["gate_eligible"])
