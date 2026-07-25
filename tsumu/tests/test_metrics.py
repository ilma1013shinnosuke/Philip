from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.context import build_context_pack
from local_workbench.indexer import index
from local_workbench.metrics import metrics_report
from local_workbench.store import add_project


class MetricsTests(unittest.TestCase):
    def test_reports_candidate_selected_transmitted_and_reuse(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()
            (repo / "code.py").write_text(
                "def sensor_timeout():\n    return 'quality'\n", encoding="utf-8"
            )
            with patch.dict(os.environ, {"WORKBENCH_HOME": str(root / "state")}):
                add_project("demo", repo)
                first = index("demo", repo)["snapshot"]
                build_context_pack("demo", "sensor timeout", snapshot_id=first)
                build_context_pack(
                    "demo", "sensor timeout", snapshot_id=first, session_id="metrics-task"
                )
                build_context_pack(
                    "demo", "sensor timeout", snapshot_id=first, session_id="metrics-task"
                )
                index("demo", repo)
                report = metrics_report("demo")
        self.assertGreater(report["candidate_bytes"], 0)
        self.assertGreater(report["transmitted_context_bytes"], 0)
        self.assertGreater(report["reused_files"], 0)
        self.assertGreaterEqual(
            report["candidate_bytes"], report["selected_context_bytes"]
        )
        self.assertEqual(report["session_context"]["sessions"], 1)
        self.assertGreater(report["session_context"]["suppressed_evidence"], 0)


if __name__ == "__main__":
    unittest.main()
