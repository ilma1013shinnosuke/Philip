from __future__ import annotations

import json
import unittest

from local_workbench.savings import (
    _aggregate as ledger_aggregate,
    _measurement_breakdown as ledger_measurement_breakdown,
    _sum_known as ledger_sum_known,
)
from local_workbench.savings_reporting import (
    aggregate,
    counterfactual,
    measurement_breakdown,
    sum_known,
)


class SavingsReportingTests(unittest.TestCase):
    def test_counterfactual_requires_quality_preserving_pair(self):
        digest = "a" * 32
        rows = [
            {
                "project": "demo",
                "started_at": "2026-07-01T00:00:00Z",
                "summary_json": json.dumps({
                    "task_contract_digest": digest,
                    "route": "without_tsumu",
                    "total_input_tokens": 1000,
                    "total_output_tokens": 200,
                    "elapsed_seconds": 100,
                    "quality_score": .9,
                }),
            },
            {
                "project": "demo",
                "started_at": "2026-07-01T00:00:01Z",
                "summary_json": json.dumps({
                    "task_contract_digest": digest,
                    "route": "philip_v14",
                    "total_input_tokens": 400,
                    "total_output_tokens": 100,
                    "elapsed_seconds": 40,
                    "tests_passed": True,
                    "acceptance_criteria_passed": True,
                    "quality_score": .9,
                }),
            },
        ]
        result = counterfactual(rows)
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result["verified_actual_tokens_saved"], 700)
        self.assertEqual(result["verified_actual_elapsed_seconds_saved"], 60)
        self.assertEqual(result["quality_verified_comparison_count"], 1)

    def test_aggregate_keeps_counts_and_unknowns_separate(self):
        rows = [
            {
                "source_kind": "delivery",
                "state": "acknowledged",
                "hard": {
                    "candidate_bytes": 100,
                    "full_bytes": 100,
                    "transmitted_bytes": 25,
                    "reference_fragment_count": 2,
                    "external": {"total_input_tokens": None},
                    "workflow": {"request_count": 1},
                    "quality": {"evidence_coverage": "sufficient"},
                },
                "estimated": {
                    "estimated_saved_input_tokens": 19,
                    "estimated_total_avoidance_seconds_range": [1.0, 2.0],
                    "basis": ["suppressed_delivery_bytes"],
                },
            },
            {
                "source_kind": "delivery",
                "state": "recorded",
                "hard": {
                    "candidate_bytes": 500,
                    "full_bytes": 500,
                    "transmitted_bytes": 500,
                },
                "estimated": {},
            },
            {
                "source_kind": "run:index",
                "state": "finished",
                "hard": {
                    "repository_reread_bytes_avoided": 400,
                    "snapshot": {
                        "reused": True,
                        "cache_hits": 4,
                        "publication_avoided": 1,
                    },
                },
                "estimated": {
                    "estimated_total_avoidance_seconds_range": [3.0, 4.0],
                    "basis": ["avoided_file_rescan"],
                },
            },
            {
                "source_kind": "context_pack",
                "state": "historical",
                "hard": {
                    "candidate_bytes": 90,
                    "transmitted_bytes": 30,
                },
                "estimated": {},
            },
        ]
        result = aggregate(rows)
        self.assertIs(ledger_aggregate, aggregate)
        self.assertIs(ledger_sum_known, sum_known)
        self.assertEqual(result["confirmed_delivery_count"], 1)
        self.assertEqual(result["hard_measured"]["suppressed_bytes"], 75)
        self.assertEqual(
            result["hard_measured"]["snapshot_reuse"]["cache_hits"], 4
        )
        self.assertEqual(
            result["estimated"]["estimated_time_saved_seconds_range"],
            [4.0, 6.0],
        )
        self.assertIsNone(sum_known([None, None]))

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
