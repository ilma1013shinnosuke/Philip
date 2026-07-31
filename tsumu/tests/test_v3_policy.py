from __future__ import annotations

import copy
import math
import unittest

from local_workbench.v3_policy import (
    assess_v3_readiness,
    observe_task_outcomes,
    plan_limited_automation,
    recommend_route,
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


class V3PolicyTests(unittest.TestCase):
    def test_observation_is_deterministic_aggregate_without_raw_records(self):
        records = [_record(), _record(route="lightweight_agent")]
        first = observe_task_outcomes(records, data_origin="synthetic")
        second = observe_task_outcomes(
            list(reversed(records)),
            data_origin="synthetic",
        )

        self.assertEqual(first, second)
        self.assertEqual(first["task_count"], 2)
        self.assertEqual(
            first["measured_change"]["tokens"]["reduction_rate"],
            0.4,
        )
        self.assertFalse(first["privacy"]["raw_records_returned"])
        self.assertNotIn("records", first)
        self.assertFalse(first["execution_started"])

    def test_synthetic_evidence_never_unlocks_v3_or_automation(self):
        observation = observe_task_outcomes(
            [_record() for _ in range(20)],
            data_origin="synthetic",
        )
        readiness = assess_v3_readiness(
            observation,
            maintenance_hours_per_month=2,
            repeated_automation_occurrences=5,
            development_cost_recoverable=True,
        )
        recommendation = recommend_route(
            observation,
            task_class="testing",
            risk="low",
        )
        automation = plan_limited_automation(
            recommendation,
            observation=observation,
            feature_enabled=True,
            policy_enabled=True,
            reversible=True,
            repeated_occurrences=5,
            maintenance_hours_per_month=2,
            development_cost_recoverable=True,
        )

        self.assertEqual(readiness["status"], "advisory_only")
        self.assertFalse(
            readiness["automatic_route_selection_conditions_met"]
        )
        self.assertTrue(readiness["v3_advisory_scope_available"])
        self.assertEqual(recommendation["status"], "advisory_only")
        self.assertFalse(automation["automatic_route_selection_allowed"])
        self.assertFalse(automation["task_execution_allowed"])

    def test_twenty_observed_quality_preserving_tasks_reach_human_gate_only(self):
        observation = observe_task_outcomes(
            [_record() for _ in range(20)],
            data_origin="anonymous_observed",
        )
        readiness = assess_v3_readiness(
            observation,
            maintenance_hours_per_month=2.5,
            repeated_automation_occurrences=3,
            development_cost_recoverable=True,
        )

        self.assertTrue(
            readiness["automatic_route_selection_conditions_met"]
        )
        self.assertEqual(
            readiness["status"],
            "ready_for_human_automation_decision",
        )
        self.assertTrue(readiness["human_decision_required"])
        self.assertFalse(readiness["automatic_start"])
        self.assertFalse(readiness["automatic_route_selection_enabled"])

    def test_readiness_preserves_missing_burden_as_unknown(self):
        records = [
            _record(
                baseline_approval_count=None,
                actual_approval_count=None,
            )
            for _ in range(20)
        ]
        observation = observe_task_outcomes(
            records,
            data_origin="anonymous_observed",
        )
        readiness = assess_v3_readiness(
            observation,
            maintenance_hours_per_month=None,
            repeated_automation_occurrences=None,
            development_cost_recoverable=None,
        )
        statuses = {
            item["criterion"]: item["status"]
            for item in readiness["criteria"]
        }

        self.assertEqual(statuses["approval_not_worse"], "unknown")
        self.assertEqual(statuses["maintenance_burden"], "unknown")
        self.assertEqual(statuses["repeated_automation_demand"], "unknown")
        self.assertEqual(
            statuses["development_cost_recoverable"],
            "unknown",
        )

    def test_recommendation_rejects_cheaper_route_with_quality_failure(self):
        records = [
            *[_record(route="local") for _ in range(4)],
            _record(
                route="local",
                actual_tokens=100,
                tests_passed=False,
            ),
            *[
                _record(
                    route="lightweight_agent",
                    actual_tokens=700,
                )
                for _ in range(5)
            ],
        ]
        observation = observe_task_outcomes(
            records,
            data_origin="anonymous_observed",
        )
        recommendation = recommend_route(
            observation,
            task_class="testing",
            risk="low",
        )

        self.assertEqual(
            recommendation["recommended_route"],
            "lightweight_agent",
        )
        self.assertEqual(recommendation["confidence"], "medium")
        self.assertEqual(
            recommendation["counter_evidence"],
            [{
                "route": "local",
                "reason": "quality_failure_observed",
                "count": 1,
            }],
        )
        self.assertFalse(recommendation["automation_candidate"])

    def test_high_risk_always_uses_fixed_frontier_policy(self):
        observation = observe_task_outcomes(
            [
                _record(
                    task_class="security",
                    risk="critical",
                    route="local",
                )
                for _ in range(10)
            ],
            data_origin="anonymous_observed",
        )
        recommendation = recommend_route(
            observation,
            task_class="security",
            risk="critical",
        )

        self.assertEqual(recommendation["basis"], "fixed_safety_policy")
        self.assertEqual(
            recommendation["recommended_route"],
            "frontier_agent",
        )
        self.assertTrue(recommendation["frontier_review_required"])
        self.assertFalse(recommendation["automation_candidate"])

    def test_limited_automation_selects_route_but_cannot_execute(self):
        observation = observe_task_outcomes(
            [_record() for _ in range(20)],
            data_origin="anonymous_observed",
        )
        recommendation = recommend_route(
            observation,
            task_class="testing",
            risk="low",
        )
        allowed = plan_limited_automation(
            recommendation,
            observation=observation,
            feature_enabled=True,
            policy_enabled=True,
            reversible=True,
            repeated_occurrences=3,
            maintenance_hours_per_month=2,
            development_cost_recoverable=True,
        )
        disabled = plan_limited_automation(
            recommendation,
            observation=observation,
            policy_enabled=True,
            reversible=True,
            repeated_occurrences=3,
            maintenance_hours_per_month=2,
            development_cost_recoverable=True,
        )

        self.assertTrue(allowed["automatic_route_selection_allowed"])
        self.assertEqual(allowed["selected_route"], "local")
        self.assertFalse(allowed["task_execution_allowed"])
        self.assertFalse(allowed["approval_granted"])
        self.assertFalse(allowed["execution_started"])
        self.assertFalse(disabled["automatic_route_selection_allowed"])
        self.assertIn("feature_disabled", disabled["blocked_reasons"])

        insufficient_observation = observe_task_outcomes(
            [_record() for _ in range(5)],
            data_origin="anonymous_observed",
        )
        insufficient_recommendation = recommend_route(
            insufficient_observation,
            task_class="testing",
            risk="low",
        )
        insufficient = plan_limited_automation(
            insufficient_recommendation,
            observation=insufficient_observation,
            feature_enabled=True,
            policy_enabled=True,
            reversible=True,
            repeated_occurrences=3,
            maintenance_hours_per_month=2,
            development_cost_recoverable=True,
        )
        self.assertFalse(insufficient["automatic_route_selection_allowed"])
        self.assertIn(
            "automatic_route_selection_gate_not_met",
            insufficient["blocked_reasons"],
        )

    def test_invalid_or_nonfinite_input_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "exactly anonymous"):
            observe_task_outcomes(
                [{**_record(), "task_text": "private"}],
                data_origin="synthetic",
            )
        with self.assertRaisesRegex(ValueError, "non-negative"):
            observe_task_outcomes(
                [_record(actual_tokens=float("nan"))],
                data_origin="synthetic",
            )
        with self.assertRaisesRegex(ValueError, "finite"):
            observe_task_outcomes(
                [_record(actual_tokens=float("inf"))],
                data_origin="synthetic",
            )

    def test_forged_recommendation_cannot_unlock_automation(self):
        synthetic = observe_task_outcomes(
            [_record() for _ in range(5)],
            data_origin="synthetic",
        )
        recommendation = recommend_route(
            synthetic,
            task_class="testing",
            risk="low",
        )
        mutations = {
            "operational": {"status": "operational"},
            "candidate": {"automation_candidate": True},
            "route": {"recommended_route": "lightweight_agent"},
        }
        for label, changes in mutations.items():
            with self.subTest(label=label):
                forged = {**recommendation, **changes}
                with self.assertRaisesRegex(ValueError, "does not match"):
                    plan_limited_automation(
                        forged,
                        observation=synthetic,
                        feature_enabled=True,
                        policy_enabled=True,
                        reversible=True,
                        repeated_occurrences=3,
                        maintenance_hours_per_month=2,
                        development_cost_recoverable=True,
                    )

        observed = observe_task_outcomes(
            [_record(risk="medium") for _ in range(5)],
            data_origin="anonymous_observed",
        )
        medium = recommend_route(
            observed,
            task_class="testing",
            risk="medium",
        )
        forged_low_risk = {**medium, "risk": "low"}
        with self.assertRaisesRegex(ValueError, "does not match"):
            plan_limited_automation(
                forged_low_risk,
                observation=observed,
                feature_enabled=True,
                policy_enabled=True,
                reversible=True,
                repeated_occurrences=3,
                maintenance_hours_per_month=2,
                development_cost_recoverable=True,
            )

    def test_mutated_or_shallow_observation_fails_closed(self):
        observation = observe_task_outcomes(
            [_record() for _ in range(5)],
            data_origin="anonymous_observed",
        )
        recommendation = recommend_route(
            observation,
            task_class="testing",
            risk="low",
        )
        mutated = copy.deepcopy(observation)
        mutated["route_profiles"][0]["quality_verified_count"] = 999
        with self.assertRaisesRegex(ValueError, "profile counts|integrity"):
            plan_limited_automation(
                recommendation,
                observation=mutated,
                feature_enabled=True,
                policy_enabled=True,
                reversible=True,
                repeated_occurrences=3,
                maintenance_hours_per_month=2,
                development_cost_recoverable=True,
            )

        tampered = copy.deepcopy(observation)
        tampered["route_profiles"][0]["median_actual_tokens"] = 1
        with self.assertRaisesRegex(ValueError, "integrity"):
            plan_limited_automation(
                recommendation,
                observation=tampered,
                feature_enabled=True,
                policy_enabled=True,
                reversible=True,
                repeated_occurrences=3,
                maintenance_hours_per_month=2,
                development_cost_recoverable=True,
            )

        shallow = {
            "schema_version": "1.0",
            "observation_id": observation["observation_id"],
        }
        with self.assertRaisesRegex(ValueError, "complete v3 observation"):
            recommend_route(shallow, task_class="testing", risk="low")

    def test_measurement_limits_prevent_overflow_at_record_boundary(self):
        maximum = 1_000_000_000_000_000
        observation = observe_task_outcomes(
            [
                _record(
                    baseline_tokens=maximum,
                    actual_tokens=maximum,
                )
                for _ in range(1000)
            ],
            data_origin="synthetic",
        )
        total = observation["measured_change"]["tokens"][
            "baseline_total"
        ]
        self.assertEqual(observation["task_count"], 1000)
        self.assertTrue(math.isfinite(total))
        self.assertEqual(total, 1_000_000_000_000_000_000)

        with self.assertRaisesRegex(ValueError, "at most 1000"):
            observe_task_outcomes(
                [_record() for _ in range(1001)],
                data_origin="synthetic",
            )
        with self.assertRaisesRegex(ValueError, "within limit"):
            observe_task_outcomes(
                [_record(baseline_tokens=1e308)],
                data_origin="synthetic",
            )


if __name__ == "__main__":
    unittest.main()
