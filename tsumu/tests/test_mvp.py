from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.cli import main


def invoke(*args: str):
    output = io.StringIO()
    errors = io.StringIO()
    with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
        code = main([*args, "--json"])
    payload = json.loads(output.getvalue() or errors.getvalue())
    return code, payload


class TsumuMvpTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.env = patch.dict(os.environ, {"WORKBENCH_HOME": str(self.root / "state")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def register(self):
        code, _ = invoke("project", "add", str(self.repo), "--name", "demo")
        self.assertEqual(code, 0)

    def test_index_diff_cache_and_secret_redaction(self):
        (self.repo / "module.py").write_text(
            "def read_sensor():\n    # TODO retry\n    return 1\n", encoding="utf-8"
        )
        (self.repo / ".env").write_text("API_KEY=do-not-read-or-return\n", encoding="utf-8")
        self.register()

        _, first = invoke("context", "build", "--project", "demo", "--query", "read_sensor")
        self.assertEqual(first["data"]["snapshot"]["project"], "demo")
        self.assertEqual(first["data"]["evidence"][0]["path_ref"], "p1")
        self.assertEqual(first["data"]["paths"]["p1"]["path"], "module.py")

        _, second = invoke("context", "changed", "--project", "demo")
        self.assertEqual(second["data"]["change_counts"], {"added": 0, "modified": 0, "deleted": 0})
        self.assertEqual(second["data"]["metrics"]["cache_hit_rate"], 1.0)

        _, scan = invoke("security", "scan", "--project", "demo")
        encoded = json.dumps(scan)
        self.assertNotIn("do-not-read-or-return", encoded)
        self.assertEqual(scan["data"]["sensitive_files_not_read"], 1)
        from local_workbench.store import connect
        with connect() as db:
            secret = db.execute(
                "SELECT sf.sha256 FROM snapshot_files sf "
                "JOIN project_state ps ON ps.current_snapshot_id=sf.snapshot_id "
                "WHERE ps.project='demo' AND sf.path='.env'"
            ).fetchone()
        self.assertEqual(secret["sha256"], "CONTENT_NOT_READ")

    def test_modified_and_deleted(self):
        source = self.repo / "a.py"
        source.write_text("x = 1\n", encoding="utf-8")
        self.register()
        invoke("context", "changed", "--project", "demo")
        source.write_text("x = 200\n", encoding="utf-8")
        _, modified = invoke("context", "changed", "--project", "demo")
        self.assertEqual(modified["data"]["changes"]["modified"], ["a.py"])
        source.unlink()
        _, deleted = invoke("context", "changed", "--project", "demo")
        self.assertEqual(deleted["data"]["changes"]["deleted"], ["a.py"])

    def test_test_command_requires_approval(self):
        (self.repo / "pyproject.toml").write_text(
            "[project]\nname='demo'\nversion='0.0.1'\n", encoding="utf-8"
        )
        self.register()
        _, payload = invoke("test", "--project", "demo")
        self.assertFalse(payload["data"]["executed"])
        self.assertEqual(payload["data"]["approval_required"], "isolated_code_execution")
        _, approved = invoke("test", "--project", "demo", "--approve-local-generation")
        self.assertFalse(approved["data"]["executed"])
        self.assertEqual(approved["data"]["approval_required"], "isolated_code_execution")

    def test_inspect_redacts_assigned_secret(self):
        (self.repo / "settings.py").write_text(
            'SERVICE_API_KEY = "this-is-a-sensitive-value"\n', encoding="utf-8"
        )
        self.register()
        invoke("context", "changed", "--project", "demo")
        _, payload = invoke("inspect", "settings.py", "--project", "demo")
        encoded = json.dumps(payload)
        self.assertNotIn("this-is-a-sensitive-value", encoded)
        self.assertIn("REDACTED", encoded)

    def test_storage_growth_and_duplicates(self):
        (self.repo / "one.txt").write_text("same content\n", encoding="utf-8")
        (self.repo / "two.txt").write_text("same content\n", encoding="utf-8")
        self.register()
        invoke("context", "changed", "--project", "demo")
        (self.repo / "three.txt").write_text("more\n", encoding="utf-8")
        _, report = invoke("storage", "report", "--project", "demo")
        self.assertEqual(report["data"]["growth"]["status"], "compared")
        self.assertGreater(report["data"]["growth"]["total_bytes_delta"], 0)
        self.assertEqual(len(report["data"]["duplicate_groups"]), 1)


if __name__ == "__main__":
    unittest.main()
