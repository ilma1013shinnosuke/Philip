from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.logs import compare_failure_summaries, failure_fingerprint, summarize_log
from local_workbench.store import add_project


class LogSummaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.env = patch.dict(os.environ, {"WORKBENCH_HOME": str(self.root / "state")})
        self.env.start()
        add_project("demo", self.repo)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_deduplicates_classifies_and_redacts(self):
        secret = "never-return-this"
        lines = [
            f"2026-01-01T10:00:01Z ERROR request 123 timed out api_key={secret}",
            f"2026-01-01T10:00:02Z ERROR request 456 timed out api_key={secret}",
            "WARN database connection refused",
        ]
        (self.repo / "app.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = summarize_log("demo", "app.log")
        self.assertEqual(result["unique_signatures"], 2)
        self.assertEqual(result["category_counts"], {"database": 1, "timeout": 2})
        self.assertEqual(result["groups"][0]["count"], 2)
        self.assertEqual(result["groups"][0]["first_line"], 1)
        self.assertEqual(result["groups"][0]["last_line"], 2)
        self.assertTrue(result["groups"][0]["fingerprint"].startswith("ff-"))
        self.assertEqual(result["failure_group_count"], 2)
        self.assertEqual(result["failure_line_count"], 3)
        self.assertNotIn(secret, repr(result))
        self.assertIn("<REDACTED>", repr(result))

    def test_limits_and_truncation(self):
        (self.repo / "many.log").write_text(
            "".join(f"INFO item {number}\n" for number in range(100)), encoding="utf-8"
        )
        result = summarize_log("demo", "many.log", max_lines=3)
        self.assertEqual(result["lines_read"], 3)
        self.assertTrue(result["truncated"])
        self.assertEqual(result["groups"][0]["count"], 3)

    def test_rejects_escape_symlink_and_secret_file(self):
        outside = self.root / "outside.log"
        outside.write_text("secret", encoding="utf-8")
        (self.repo / "linked.log").symlink_to(outside)
        (self.repo / ".env").write_text("TOKEN=secret", encoding="utf-8")
        for path in ("../outside.log", "linked.log", ".env"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                summarize_log("demo", path)

    def test_failure_fingerprint_is_stable_and_redacts_values(self):
        first = "2026-01-01T10:00:01Z ERROR request 101 api_key=never-return-this"
        second = "2026-01-01T10:00:02Z ERROR request 202 api_key=other-secret"
        self.assertEqual(failure_fingerprint(first), failure_fingerprint(second))
        self.assertNotIn("never-return-this", failure_fingerprint(first))

    def test_failure_delta_reports_new_resolved_and_persistent(self):
        previous_path = self.repo / "previous.log"
        current_path = self.repo / "current.log"
        previous_path.write_text(
            "ERROR worker 1 timed out\nERROR legacy database constraint\n", encoding="utf-8"
        )
        current_path.write_text(
            "ERROR worker 2 timed out\nERROR network connection refused\n", encoding="utf-8"
        )
        previous = summarize_log("demo", "previous.log")
        current = summarize_log("demo", "current.log", previous_summary=previous)
        delta = current["failure_delta"]
        self.assertTrue(delta["previous_available"])
        self.assertEqual(delta["new_count"], 1)
        self.assertEqual(delta["resolved_count"], 1)
        self.assertEqual(delta["persistent_count"], 1)
        self.assertEqual(delta["new"][0]["category"], "network")
        self.assertEqual(delta["resolved"][0]["category"], "database")
        self.assertEqual(delta["persistent"][0]["category"], "timeout")
        self.assertNotIn("sample", repr(delta))
        self.assertNotIn("signature", repr(delta))

    def test_previous_success_reports_all_current_failures_as_new(self):
        (self.repo / "success.log").write_text("INFO complete\n", encoding="utf-8")
        (self.repo / "failed.log").write_text("ERROR failed job 42\n", encoding="utf-8")
        previous = summarize_log("demo", "success.log")
        current = summarize_log("demo", "failed.log", previous_summary=previous)
        self.assertEqual(current["failure_delta"]["new_count"], 1)
        self.assertEqual(current["failure_delta"]["resolved_count"], 0)

    def test_comparison_ignores_untrusted_or_non_failure_previous_groups(self):
        current = {
            "groups": [
                {
                    "fingerprint": "ff-0123456789abcdef",
                    "category": "warning",
                    "count": 1,
                    "first_line": 1,
                    "last_line": 1,
                }
            ]
        }
        result = compare_failure_summaries(current, {"groups": "not-a-list"})
        self.assertEqual(result["new_count"], 0)
        self.assertTrue(result["previous_available"])


if __name__ == "__main__":
    unittest.main()
