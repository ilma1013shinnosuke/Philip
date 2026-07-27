from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.runner import quality, select_tests


class TestSelectionTests(unittest.TestCase):
    def _repo(self, temporary: str) -> Path:
        repo = Path(temporary) / "repo"
        (repo / "tests").mkdir(parents=True)
        (repo / "tests" / "payments_test.py").write_text("def test_payment(): pass\n")
        (repo / "tests" / "accounts_test.py").write_text("def test_account(): pass\n")
        (repo / "tests" / "life-plan.test.mjs").write_text("test('life plan', () => {})\n")
        return repo

    def test_explicit_test_path_is_selected_without_reading_contents(self):
        with tempfile.TemporaryDirectory() as temporary:
            plan = select_tests(
                self._repo(temporary),
                "Verify tests/life-plan.test.mjs before release",
            )
        self.assertEqual(plan["strategy"], "related")
        self.assertEqual(plan["selected_tests"], ["tests/life-plan.test.mjs"])
        self.assertEqual(plan["reasons"], ["explicit_test_path"])

    def test_related_path_terms_select_only_matching_tests(self):
        with tempfile.TemporaryDirectory() as temporary:
            plan = select_tests(self._repo(temporary), "payment calculation change")
        self.assertEqual(plan["strategy"], "related")
        self.assertEqual(plan["selected_tests"], ["tests/payments_test.py"])
        self.assertEqual(plan["confidence"], "medium")

    def test_unknown_relevance_escalates_to_full_suite(self):
        with tempfile.TemporaryDirectory() as temporary:
            plan = select_tests(self._repo(temporary), "render a calendar")
        self.assertEqual(plan["strategy"], "all")
        self.assertEqual(plan["selected_tests"], plan["available_tests"])
        self.assertIn("related_tests_unknown", plan["reasons"])

    def test_high_risk_task_escalates_to_full_suite_and_frontier_review(self):
        with tempfile.TemporaryDirectory() as temporary:
            plan = select_tests(self._repo(temporary), "security design for external API")
        self.assertEqual(plan["strategy"], "all")
        self.assertTrue(plan["frontier_review_required"])
        self.assertIn("high_risk_task_requires_full_suite", plan["reasons"])

    def test_quality_keeps_backward_compatible_plan_and_narrows_pytest_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = self._repo(temporary)
            with patch("local_workbench.runner.detect", return_value=[["pytest", "-q"]]):
                plan = quality(repo, False, "payment calculation")
        self.assertFalse(plan["executed"])
        self.assertEqual(plan["selection"]["execution_scope"], "selected_python_tests")
        self.assertEqual(plan["commands"], [["pytest", "-q", "tests/payments_test.py"]])


@unittest.skipUnless(
    sys.platform == "darwin" and shutil.which("sandbox-exec") and shutil.which("npm"),
    "macOS sandbox and npm required",
)
class IsolatedRunnerTests(unittest.TestCase):
    def test_runs_in_disposable_copy_without_touching_original(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            (repo / "package.json").write_text(
                json.dumps({
                    "name": "isolated-test",
                    "version": "1.0.0",
                    "scripts": {
                        "test": "node -e \"require('fs').writeFileSync('generated.txt','ok')\""
                    },
                }),
                encoding="utf-8",
            )
            planned = quality(repo, False)
            self.assertFalse(planned["executed"])
            result = quality(repo, True)
            self.assertTrue(result["executed"])
            self.assertTrue(result["passed"], result)
            self.assertFalse((repo / "generated.txt").exists())
            self.assertTrue(result["isolation"]["disposable_copy_deleted"])

    def test_network_is_denied(self):
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary) / "repo"
            repo.mkdir()
            script = (
                "const s=require('net').connect(80,'1.1.1.1');"
                "s.on('error',e=>process.exit(e.code==='EPERM'?0:1));"
                "setTimeout(()=>process.exit(2),1000)"
            )
            (repo / "package.json").write_text(
                json.dumps({
                    "name": "network-denial-test", "version": "1.0.0",
                    "scripts": {"test": f'node -e "{script}"'},
                }),
                encoding="utf-8",
            )
            result = quality(repo, True)
            self.assertTrue(result["passed"], result)


if __name__ == "__main__":
    unittest.main()
