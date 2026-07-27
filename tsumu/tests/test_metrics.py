from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.context import build_context_pack
from local_workbench.indexer import index
from local_workbench.metrics import (
    experiment_report, metrics_report, record_experiment,
)
from local_workbench.store import add_project, record_run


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
                build_context_pack("demo", "sensor timeout", snapshot_id=first)
                build_context_pack(
                    "demo", "sensor timeout", snapshot_id=first, session_id="metrics-task"
                )
                build_context_pack(
                    "demo", "sensor timeout", snapshot_id=first, session_id="metrics-task"
                )
                record_run("demo", "context_followup", 2, {
                    "session_id": "metrics-task", "command": "inspect",
                })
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
        self.assertEqual(report["actual_followup_retrieval_count"], 1)
        self.assertEqual(report["additional_retrievals"], 1)
        self.assertGreaterEqual(report["cache_hit_count"], 1)

    def test_experiment_schema_preserves_unknown_as_null(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "repo"
            repo.mkdir()
            with patch.dict(os.environ, {"WORKBENCH_HOME": str(root / "state")}):
                add_project("demo", repo)
                saved = record_experiment("demo", {
                    "route": "philip_v1",
                    "task_class": "search",
                    "cold_or_warm": "cold",
                    "estimated_tokens": 42,
                })
                report = experiment_report("demo")
        self.assertEqual(saved["estimated_tokens"], 42)
        self.assertIsNone(saved["total_input_tokens"])
        self.assertEqual(report["count"], 1)


if __name__ == "__main__":
    unittest.main()
