from __future__ import annotations

import unittest
from datetime import datetime, timezone

from local_workbench.reuse import (
    fingerprint,
    retention_plan,
    reuse_decision,
)


class ReuseTests(unittest.TestCase):
    def conditions(self) -> dict[str, str]:
        return {
            "kind": "related_tests",
            "commit": "a" * 40,
            "dependencies_hash": "b" * 64,
            "config_hash": "c" * 64,
            "input_hash": "d" * 64,
        }

    def test_fingerprint_is_deterministic_and_condition_complete(self):
        first = fingerprint(self.conditions())
        second = fingerprint(dict(reversed(list(self.conditions().items()))))
        self.assertEqual(first, second)
        changed = self.conditions()
        changed["config_hash"] = "e" * 64
        self.assertNotEqual(first, fingerprint(changed))

    def test_reuse_requires_exact_success_safe_and_fresh(self):
        now = datetime(2026, 7, 30, tzinfo=timezone.utc)
        cached = {
            "fingerprint": fingerprint(self.conditions()),
            "status": "success",
            "contains_sensitive_data": False,
            "size_bytes": 100,
            "created_at": "2026-07-29T00:00:00Z",
        }
        self.assertTrue(
            reuse_decision(cached, self.conditions(), now=now)["reusable"]
        )
        cached["contains_sensitive_data"] = None
        self.assertFalse(
            reuse_decision(cached, self.conditions(), now=now)["reusable"]
        )

    def test_retention_deletes_expired_sensitive_then_oldest_for_capacity(self):
        now = datetime(2026, 7, 30, tzinfo=timezone.utc)
        entries = [
            {
                "fingerprint": "rf-old",
                "size_bytes": 80,
                "created_at": "2026-07-01T00:00:00Z",
                "contains_sensitive_data": False,
            },
            {
                "fingerprint": "rf-new",
                "size_bytes": 80,
                "created_at": "2026-07-29T00:00:00Z",
                "contains_sensitive_data": False,
            },
            {
                "fingerprint": "rf-secret",
                "size_bytes": 1,
                "created_at": "2026-07-29T00:00:00Z",
                "contains_sensitive_data": True,
            },
        ]
        plan = retention_plan(entries, now=now, max_bytes=80)
        self.assertEqual(plan["kept"], ["rf-new"])
        self.assertEqual(plan["kept_bytes"], 80)
        self.assertFalse(plan["content_included"])


if __name__ == "__main__":
    unittest.main()
