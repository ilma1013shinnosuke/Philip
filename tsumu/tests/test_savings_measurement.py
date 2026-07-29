from __future__ import annotations

import unittest

from local_workbench.savings import (
    _delivery_hard as ledger_delivery_hard,
    _validated_external as ledger_validated_external,
)
from local_workbench.savings_measurement import (
    delivery_hard,
    estimated_from_hard,
    merge_prepare_attempt,
    validated_external,
)


class SavingsMeasurementTests(unittest.TestCase):
    def test_delivery_measurement_remains_content_free(self):
        payload = {
            "metrics": {
                "full_bytes": 1000,
                "transmitted_bytes": 200,
                "reference_fragment_count": 2,
            },
            "quality": {
                "evidence_coverage": "sufficient",
                "quality_gate": {"passed": True},
            },
            "cache": {"hit": True},
        }
        measured = delivery_hard(
            payload,
            proof=None,
            local_runtime_ms=25,
            index_result=None,
        )
        self.assertEqual(measured["suppressed_bytes"], 800)
        self.assertEqual(measured["delivery_cache_hit_count"], 1)
        nested_keys: set[str] = set()
        pending = [measured]
        while pending:
            value = pending.pop()
            if isinstance(value, dict):
                nested_keys.update(value)
                pending.extend(value.values())
            elif isinstance(value, list):
                pending.extend(value)
        self.assertTrue(
            {"text", "content", "snippet", "body"}.isdisjoint(nested_keys)
        )
        self.assertEqual(
            measured,
            ledger_delivery_hard(
                payload,
                proof=None,
                local_runtime_ms=25,
                index_result=None,
            ),
        )
        estimate = estimated_from_hard(
            measured, include_snapshot=False
        )
        self.assertEqual(estimate["estimated_saved_input_tokens"], 200)

    def test_prepare_attempt_merge_is_additive(self):
        merged = merge_prepare_attempt(
            {
                "prepare_attempt_count": 1,
                "delivery_cache_hit_count": 0,
                "local_runtime_ms": 10,
                "snapshot": {"cache_hits": 2, "reused": False},
            },
            {
                "delivery_cache_hit_count": 1,
                "local_runtime_ms": 5,
                "snapshot": {"cache_hits": 3, "reused": True},
            },
        )
        self.assertEqual(merged["prepare_attempt_count"], 2)
        self.assertEqual(merged["delivery_cache_hit_count"], 1)
        self.assertEqual(merged["local_runtime_ms"], 15)
        self.assertEqual(merged["snapshot"]["cache_hits"], 5)
        self.assertTrue(merged["snapshot"]["reused"])

    def test_external_validation_keeps_legacy_contract(self):
        values = validated_external({
            "total_input_tokens": 12,
            "tests_passed": True,
            "quality_score": 0.9,
            "model_class": "frontier_agent",
        })
        self.assertEqual(values, ledger_validated_external(values))
        with self.assertRaisesRegex(ValueError, "unknown fields"):
            validated_external({"unexpected": 1})
        with self.assertRaisesRegex(ValueError, "between 0 and 1"):
            validated_external({"quality_score": 2})
