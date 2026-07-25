from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.consistency import review_consistency
from local_workbench.indexer import index
from local_workbench.store import add_project


class ConsistencyTests(unittest.TestCase):
    def test_document_drift_and_fixture_are_reported_without_deletion(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()
            (repo / "README.md").write_text(
                "Call `missing_api()` in `missing.py`.\n", encoding="utf-8"
            )
            (repo / "unused.py").write_text("def helper():\n    return 1\n", encoding="utf-8")
            fixtures = repo / "fixtures"
            fixtures.mkdir()
            (fixtures / "sensor.json").write_text("{}", encoding="utf-8")
            with patch.dict(os.environ, {"WORKBENCH_HOME": str(root / "state")}):
                add_project("demo", repo)
                snapshot = index("demo", repo)["snapshot"]
                report = review_consistency("demo", snapshot)
        kinds = {item["kind"] for item in report["documentation_findings"]}
        self.assertIn("documented_symbol_missing", kinds)
        self.assertIn("documented_path_missing", kinds)
        self.assertEqual(report["fixture_checks"][0]["status"], "unverified")
        self.assertIn("unused.py", {item["path"] for item in report["deletion_candidates"]})


if __name__ == "__main__":
    unittest.main()
