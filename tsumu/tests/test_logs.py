from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.logs import summarize_log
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


if __name__ == "__main__":
    unittest.main()
