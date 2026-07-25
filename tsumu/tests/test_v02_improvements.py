from __future__ import annotations

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from local_workbench.context import build_context_pack
from local_workbench.indexer import index
from local_workbench.plugins import homecore_health
from local_workbench.reports import search, security_scan
from local_workbench.store import add_project, connect


class V02ImprovementTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.env = patch.dict(os.environ, {"WORKBENCH_HOME": str(self.root / "state")})
        self.env.start()
        add_project("home", self.repo)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_unchanged_manifest_reuses_snapshot_and_pack(self):
        (self.repo / "adapter.py").write_text(
            "class ClimateAdapter:\n    def timeout(self):\n        return 5\n", encoding="utf-8"
        )
        first = index("home", self.repo)
        pack1 = build_context_pack("home", "adapter timeout", snapshot_id=first["snapshot"])
        second = index("home", self.repo)
        pack2 = build_context_pack("home", "adapter timeout", snapshot_id=second["snapshot"])
        self.assertEqual(first["snapshot"], second["snapshot"])
        self.assertTrue(second["reused"])
        self.assertTrue(pack2["cache"]["hit"])
        self.assertEqual(pack1["pack_id"], pack2["pack_id"])
        with connect() as db:
            published = db.execute(
                "SELECT COUNT(*) AS n FROM snapshots WHERE project='home' AND state='published'"
            ).fetchone()["n"]
            total = db.execute(
                "SELECT COUNT(*) AS n FROM snapshots WHERE project='home'"
            ).fetchone()["n"]
        self.assertEqual(published, 1)
        self.assertEqual(total, 1)

    def test_changed_repository_publishes_new_snapshot(self):
        path = self.repo / "adapter.py"
        path.write_text("TIMEOUT = 5\n", encoding="utf-8")
        first = index("home", self.repo)["snapshot"]
        path.write_text("TIMEOUT = 7\n", encoding="utf-8")
        second = index("home", self.repo)["snapshot"]
        self.assertNotEqual(first, second)

    def test_unchanged_concurrent_index_is_single_flight_equivalent(self):
        (self.repo / "adapter.py").write_text("TIMEOUT = 5\n", encoding="utf-8")
        current = index("home", self.repo)["snapshot"]
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: index("home", self.repo), range(2)))
        self.assertEqual({item["snapshot"] for item in results}, {current})
        with connect() as db:
            published = db.execute(
                "SELECT COUNT(*) AS n FROM snapshots WHERE project='home' AND state='published'"
            ).fetchone()["n"]
        self.assertEqual(published, 1)

    def test_ranker_prefers_contract_adapter_and_test_over_import(self):
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "ADAPTER_LIFECYCLE.md").write_text(
            "# Adapter timeout retry quality result confirmation\nExecution contract.\n",
            encoding="utf-8",
        )
        (self.repo / "adapters").mkdir()
        (self.repo / "adapters" / "climate_adapter.py").write_text(
            "class ClimateAdapter:\n"
            "    def timeout_retry_quality_result_confirmation(self):\n        pass\n",
            encoding="utf-8",
        )
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "test_adapter_safety.py").write_text(
            "def test_adapter_timeout_retry_quality_result_confirmation():\n    pass\n",
            encoding="utf-8",
        )
        (self.repo / "main.py").write_text(
            "from adapters.climate_adapter import ClimateAdapter\n", encoding="utf-8"
        )
        snapshot = index("home", self.repo)["snapshot"]
        hits = search(
            "home", "Adapter timeout retry quality result confirmation", 10, snapshot
        )
        paths = [item["path"] for item in hits]
        self.assertLess(paths.index("docs/ADAPTER_LIFECYCLE.md"), paths.index("main.py"))
        self.assertLess(paths.index("adapters/climate_adapter.py"), paths.index("main.py"))
        self.assertGreaterEqual(hits[0]["relevance"], hits[-1]["relevance"])

    def test_test_mentions_do_not_create_production_boundary_violation(self):
        rows = [
            {"path": "readers/sensor.py", "category": "source",
             "symbols_json": '[{"name":"SensorReader","line":1}]', "findings_json": "[]"},
            {"path": "executors/switch.py", "category": "source",
             "symbols_json": '[{"name":"SwitchExecutor","line":1}]', "findings_json": "[]"},
            {"path": "tests/test_boundaries.py", "category": "test",
             "symbols_json": '[{"name":"test_reader_executor_separation","line":1}]',
             "findings_json": "[]"},
        ]
        with patch("local_workbench.plugins.rows", return_value=rows):
            result = homecore_health("home")
        self.assertTrue(result["reader_executor_separated"])
        self.assertEqual(result["boundary_violations"], [])
        self.assertEqual(
            result["boundary_mentions"]["test"][0]["classification"],
            "test_boundary_evidence",
        )

    def test_security_severity_and_no_secret_values(self):
        (self.repo / "safe.py").write_text(
            "token = os.getenv('SERVICE_TOKEN')\n"
            "test_token = 'dummy-token'\n"
            "password = 'short-risk'\n"
            "api_key = 'AbCDef0123456789XYZ_value'\n",
            encoding="utf-8",
        )
        (self.repo / ".env.example").write_text("API_KEY=placeholder\n", encoding="utf-8")
        (self.repo / "tests").mkdir()
        (self.repo / "tests" / "test_auth.py").write_text(
            "token = 'fixture-value-that-looks-secret'\n", encoding="utf-8"
        )
        snapshot = index("home", self.repo)["snapshot"]
        report = security_scan("home", snapshot_id=snapshot)
        self.assertFalse(report["passed"])
        self.assertEqual(report["critical_count"], 1)
        self.assertGreaterEqual(report["warning_count"], 1)
        self.assertGreaterEqual(report["info_count"], 1)
        fixture = next(
            item for item in report["findings"]
            if item["path"] == "tests/test_auth.py"
        )
        self.assertEqual(fixture["severity"], "warning")
        self.assertNotIn("AbCDef0123456789XYZ_value", str(report))


if __name__ == "__main__":
    unittest.main()
