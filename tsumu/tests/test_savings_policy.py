from __future__ import annotations

import unittest

from local_workbench.savings import _release_gate as ledger_release_gate
from local_workbench.savings_policy import release_gate


class SavingsPolicyTests(unittest.TestCase):
    def cycle(self) -> dict[str, object]:
        return {
            "cycle_id": "philip-1.5-themis",
            "version": "1.5.0",
            "codename": "Themis",
            "development_tokens": 500,
            "development_seconds": 50,
            "token_multiplier": 2.0,
            "time_multiplier": 2.0,
        }

    def test_savings_uses_policy_module(self):
        self.assertIs(ledger_release_gate, release_gate)

    def test_verified_savings_unlock_only_after_both_targets(self):
        counterfactual = {
            "verified_actual_tokens_saved": 1_400,
            "verified_actual_elapsed_seconds_saved": 120,
            "quality_verified_comparison_count": 2,
        }
        gate = release_gate(self.cycle(), counterfactual)
        self.assertTrue(gate["next_minor_update_recommended"])
        self.assertEqual(gate["recovery_status"], "verified_reached")
        self.assertEqual(gate["safe_reinvestment_budget"]["tokens"], 500)

    def test_provisional_savings_never_unlock(self):
        provisional = {
            "estimated_input_tokens_saved": 2_000,
            "estimated_time_saved_seconds_range": [120, 180],
            "measurement_count": 2,
            "basis": ["versioned_delivery_estimates"],
            "informational_basis": [],
        }
        gate = release_gate(self.cycle(), None, provisional)
        self.assertTrue(gate["provisional_twofold_recovery_reached"])
        self.assertEqual(gate["recovery_status"], "forecast_reached")
        self.assertIsNone(gate["next_minor_update_recommended"])
        self.assertFalse(gate["provisional_savings"]["can_unlock"])


if __name__ == "__main__":
    unittest.main()
