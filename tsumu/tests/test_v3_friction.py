from __future__ import annotations

import unittest

from local_workbench.v3_friction import summarize_workflow_friction


def _event(**changes: object) -> dict[str, object]:
    event: dict[str, object] = {
        "stage": "handoff",
        "reason": "handoff_rework",
        "delay_ms": 100,
        "retry_count": 1,
        "followup_count": 1,
    }
    event.update(changes)
    return event


class V3FrictionTests(unittest.TestCase):
    def test_aggregate_is_deterministic_and_content_free(self):
        events = [
            _event(),
            _event(
                stage="evidence",
                reason="duplicate_retrieval",
                delay_ms=20,
                retry_count=0,
            ),
        ]
        first = summarize_workflow_friction("Philip", events)
        second = summarize_workflow_friction("Philip", list(reversed(events)))

        self.assertEqual(first, second)
        self.assertEqual(first["totals"], {
            "event_count": 2,
            "delay_ms": 120,
            "retry_count": 1,
            "followup_count": 2,
        })
        self.assertEqual(
            first["top_bottleneck"]["improvement"],
            "shorten_handoff_to_required_fields",
        )
        self.assertFalse(
            first["measurement_policy"]["task_or_evidence_content"]
        )
        self.assertFalse(first["measurement_policy"]["raw_events_returned"])
        self.assertFalse(first["execution_started"])

    def test_development_office_update_uses_five_safe_fields(self):
        report = summarize_workflow_friction(
            "HESTIA",
            [_event(reason="manual_approval_wait", stage="approval")],
        )
        update = report["development_office_update"]

        self.assertEqual(set(update), {
            "project", "changed", "request", "evidence", "unresolved",
        })
        self.assertEqual(update["project"], "HESTIA")
        self.assertEqual(
            update["request"],
            "bundle_target_impact_rollback_and_validation",
        )

    def test_empty_report_is_valid_and_does_not_invent_a_problem(self):
        report = summarize_workflow_friction("Philip", [])

        self.assertEqual(report["status"], "no_observations")
        self.assertIsNone(report["top_bottleneck"])
        self.assertIsNone(report["development_office_update"]["request"])

    def test_zero_cost_observation_does_not_invent_a_bottleneck(self):
        report = summarize_workflow_friction(
            "Philip",
            [_event(delay_ms=0, retry_count=0, followup_count=0)],
        )

        self.assertEqual(report["status"], "healthy")
        self.assertIsNone(report["top_bottleneck"])
        self.assertIsNone(report["development_office_update"]["request"])

    def test_unknown_reason_remains_unresolved(self):
        report = summarize_workflow_friction(
            "Philip",
            [_event(reason="unknown")],
        )

        self.assertEqual(
            report["development_office_update"]["unresolved"],
            ["unknown"],
        )

    def test_text_or_invalid_scalar_input_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "exactly friction"):
            summarize_workflow_friction(
                "Philip",
                [{**_event(), "task_text": "must-not-be-stored"}],
            )
        with self.assertRaisesRegex(ValueError, "non-negative"):
            summarize_workflow_friction(
                "Philip",
                [_event(delay_ms=-1)],
            )
        with self.assertRaisesRegex(ValueError, "safe identifier"):
            summarize_workflow_friction("../../secret", [])


if __name__ == "__main__":
    unittest.main()
