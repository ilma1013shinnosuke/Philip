from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.reports import git_review


class GitReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init")
        self.git("config", "user.name", "Philip Test")
        self.git("config", "user.email", "philip@example.invalid")
        (self.repo / "README.md").write_text("initial\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("commit", "-m", "initial")

    def tearDown(self):
        self.temp.cleanup()

    def git(self, *args: str, cwd: Path | None = None) -> str:
        return subprocess.run(
            ["git", "-C", str(cwd or self.repo), *args],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def test_missing_upstream_blocks_push_readiness(self):
        report = git_review(self.repo)

        self.assertFalse(report["push_ready"])
        self.assertIsNone(report["upstream"])
        self.assertIsNone(report["ahead"])
        self.assertIsNone(report["behind"])
        self.assertIn("upstream_missing", report["push_blockers"])

    def test_only_clean_ahead_branch_is_push_ready(self):
        remote = self.root / "remote.git"
        self.git("init", "--bare", str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.git("push", "--set-upstream", "origin", "HEAD")

        synchronized = git_review(self.repo)
        self.assertFalse(synchronized["push_ready"])
        self.assertEqual(synchronized["ahead"], 0)
        self.assertEqual(synchronized["behind"], 0)
        self.assertIn("no_unpushed_commits", synchronized["push_blockers"])

        (self.repo / "README.md").write_text("updated\n", encoding="utf-8")
        self.git("add", "README.md")
        self.git("commit", "-m", "update")

        ahead = git_review(self.repo)
        self.assertTrue(ahead["push_ready"])
        self.assertEqual(ahead["ahead"], 1)
        self.assertEqual(ahead["behind"], 0)
        self.assertEqual(ahead["push_blockers"], [])
        self.assertFalse(ahead["remote_refresh_performed"])
        self.assertEqual(ahead["push_readiness_scope"], "local_tracking_ref_only")

        (self.repo / "README.md").write_text("dirty\n", encoding="utf-8")
        dirty = git_review(self.repo)
        self.assertFalse(dirty["push_ready"])
        self.assertIn("working_tree_dirty", dirty["push_blockers"])

    def test_secret_in_unpushed_commit_blocks_push_readiness(self):
        remote = self.root / "remote.git"
        self.git("init", "--bare", str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.git("push", "--set-upstream", "origin", "HEAD")
        (self.repo / "settings.py").write_text(
            'api_key = "abcdefghijklmnop"\n', encoding="utf-8"
        )
        self.git("add", "settings.py")
        self.git("commit", "-m", "add settings")

        report = git_review(self.repo)

        self.assertFalse(report["push_ready"])
        self.assertIn("secret_findings", report["push_blockers"])
        self.assertEqual(report["secret_findings"][0]["scope"], "unpushed")
        self.assertFalse(report["secret_findings"][0]["value_exposed"])

    def test_git_timeout_is_reported_and_blocks_push_readiness(self):
        with patch(
            "local_workbench.reports.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["git"], timeout=10),
        ):
            report = git_review(self.repo)

        self.assertFalse(report["push_ready"])
        self.assertIn("git_inspection_failed", report["push_blockers"])
        self.assertTrue(report["inspection_failures"])
        self.assertEqual(report["inspection_failures"][0]["reason"], "timeout")

    def test_git_execution_failure_is_reported_and_blocks_push_readiness(self):
        with patch(
            "local_workbench.reports.subprocess.run",
            side_effect=OSError("git unavailable"),
        ):
            report = git_review(self.repo)

        self.assertFalse(report["push_ready"])
        self.assertIn("git_inspection_failed", report["push_blockers"])
        self.assertTrue(report["inspection_failures"])
        self.assertEqual(
            report["inspection_failures"][0]["reason"], "execution_failed"
        )

    def test_non_repository_is_blocked_instead_of_appearing_clean(self):
        report = git_review(self.root)

        self.assertFalse(report["push_ready"])
        self.assertIn("git_inspection_failed", report["push_blockers"])
        self.assertIn("upstream_missing", report["push_blockers"])

    def test_large_file_in_unpushed_commit_blocks_push_readiness(self):
        remote = self.root / "remote.git"
        self.git("init", "--bare", str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.git("push", "--set-upstream", "origin", "HEAD")
        (self.repo / "large.bin").write_bytes(b"x" * (10 * 1024 * 1024))
        self.git("add", "large.bin")
        self.git("commit", "-m", "add large file")

        report = git_review(self.repo)

        self.assertFalse(report["push_ready"])
        self.assertIn("large_unpushed_files", report["push_blockers"])
        self.assertEqual(report["large_unpushed"][0]["path"], "large.bin")


if __name__ == "__main__":
    unittest.main()
