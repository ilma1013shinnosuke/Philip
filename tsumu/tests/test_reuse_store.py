from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from local_workbench.reuse_store import lookup, prune, report, store_success
from local_workbench.api import run_command


class ReuseStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.env = patch.dict(
            os.environ, {"WORKBENCH_HOME": self.temp.name}
        )
        self.env.start()
        self.conditions = {
            "kind": "related_tests",
            "commit": "a" * 40,
            "dependencies_hash": "b" * 64,
            "config_hash": "c" * 64,
            "input_hash": "d" * 64,
        }

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_success_summary_round_trip_requires_exact_conditions(self):
        now = datetime(2026, 7, 30, tzinfo=timezone.utc)
        stored = store_success(
            self.conditions, {"passed": 12}, created_at=now
        )
        result = lookup(self.conditions, now=now)
        self.assertTrue(result["reusable"])
        self.assertEqual(result["summary"], {"passed": 12})
        self.assertEqual(report()["entry_count"], 1)
        changed = {**self.conditions, "config_hash": "e" * 64}
        self.assertFalse(lookup(changed, now=now)["reusable"])
        self.assertEqual(stored["content_stored"], "summary_only")

    def test_sensitive_keys_and_large_summaries_are_rejected(self):
        with self.assertRaises(ValueError):
            store_success(self.conditions, {"api_token": "do-not-store"})
        with self.assertRaises(ValueError):
            store_success(self.conditions, {"result": "x" * 70_000})

    def test_prune_removes_expired_entry(self):
        store_success(
            self.conditions,
            {"passed": True},
            created_at=datetime(2026, 6, 1, tzinfo=timezone.utc),
        )
        result = prune(
            now=datetime(2026, 7, 30, tzinfo=timezone.utc)
        )
        self.assertEqual(result["deleted_count"], 1)
        self.assertTrue(result["rebuildable"])
        self.assertEqual(report()["entry_count"], 0)

    def test_read_only_api_checks_and_reports_reuse(self):
        store_success(self.conditions, {"passed": True})
        status, payload = run_command([
            "reuse", "check",
            "--conditions-json", __import__("json").dumps(self.conditions),
        ])
        self.assertEqual(status, 200)
        self.assertTrue(payload["data"]["reusable"])
        status, payload = run_command(["reuse", "report"])
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["entry_count"], 1)


if __name__ == "__main__":
    unittest.main()
