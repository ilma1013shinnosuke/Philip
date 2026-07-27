from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.context import build_context_pack, session_status
from local_workbench.indexer import index
from local_workbench.store import add_project


class ContextPackTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.env = patch.dict(os.environ, {"WORKBENCH_HOME": str(self.root / "state")})
        self.env.start()
        add_project("demo", self.repo)
        (self.repo / "sensor.py").write_text(
            "def read_sensor():\n"
            "    # timeout handling for sensor adapter\n"
            "    return {'quality': 'good'}\n",
            encoding="utf-8",
        )
        self.snapshot = index("demo", self.repo)["snapshot"]

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_pack_has_evidence_budget_and_exact_measurement(self):
        pack = build_context_pack(
            "demo", "sensor timeout", snapshot_id=self.snapshot, max_bytes=2400
        )
        encoded = json.dumps(
            pack, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        self.assertLessEqual(len(encoded), 2400)
        self.assertEqual(pack["budget"]["transmitted_bytes"], len(encoded))
        self.assertGreaterEqual(pack["budget"]["candidate_bytes"], pack["budget"]["selected_bytes"])
        self.assertEqual(pack["snapshot"]["id"], self.snapshot)
        self.assertEqual(pack["paths"]["p1"]["path"], "sensor.py")
        self.assertIn("line_start", pack["evidence"][0])
        self.assertIn("reason", pack["evidence"][0])

    def test_pack_is_reproducible_and_cache_key_changes_with_budget(self):
        first = build_context_pack("demo", "sensor timeout", snapshot_id=self.snapshot)
        second = build_context_pack("demo", "sensor timeout", snapshot_id=self.snapshot)
        smaller = build_context_pack(
            "demo", "sensor timeout", snapshot_id=self.snapshot, max_bytes=3000
        )
        self.assertEqual(first["pack_id"], second["pack_id"])
        self.assertEqual(first["cache_key"], second["cache_key"])
        self.assertTrue(second["cache"]["hit"])
        second_encoded = json.dumps(
            second, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode()
        self.assertEqual(second["budget"]["transmitted_bytes"], len(second_encoded))
        self.assertNotEqual(first["cache_key"], smaller["cache_key"])

    def test_snapshot_content_not_live_file_is_used(self):
        (self.repo / "sensor.py").write_text("def unrelated():\n    pass\n", encoding="utf-8")
        pack = build_context_pack(
            "demo", "sensor timeout", snapshot_id=self.snapshot, max_bytes=3000
        )
        self.assertIn("timeout handling", pack["evidence"][0]["excerpt"])

    def test_delta_pack_contains_only_changed_evidence(self):
        (self.repo / "other.py").write_text(
            "# sensor timeout documentation\nvalue = 1\n", encoding="utf-8"
        )
        first_snapshot = index("demo", self.repo)["snapshot"]
        base = build_context_pack(
            "demo", "sensor timeout", snapshot_id=first_snapshot, max_bytes=5000
        )
        (self.repo / "other.py").write_text(
            "# sensor timeout documentation changed\nvalue = 2\n", encoding="utf-8"
        )
        second_snapshot = index("demo", self.repo)["snapshot"]
        delta = build_context_pack(
            "demo", "sensor timeout", snapshot_id=second_snapshot,
            max_bytes=5000, base_pack_id=base["pack_id"],
        )
        self.assertTrue(delta["delta"]["included"])
        self.assertEqual(delta["base_pack_id"], base["pack_id"])
        self.assertEqual(delta["delta"]["changed_count"], 1)
        self.assertEqual(len(delta["evidence"]), 1)
        changed_path = delta["paths"][delta["evidence"][0]["path_ref"]]["path"]
        self.assertEqual(changed_path, "other.py")

    def test_session_ledger_suppresses_evidence_already_transmitted(self):
        first = build_context_pack(
            "demo", "sensor timeout", snapshot_id=self.snapshot,
            session_id="task-123", max_bytes=5000,
        )
        second = build_context_pack(
            "demo", "sensor timeout", snapshot_id=self.snapshot,
            session_id="task-123", max_bytes=5000,
        )
        third = build_context_pack(
            "demo", "sensor timeout", snapshot_id=self.snapshot,
            session_id="task-123", max_bytes=5000,
        )
        self.assertTrue(first["evidence"])
        self.assertEqual(second["evidence"], [])
        self.assertGreater(second["session"]["already_sent_count"], 0)
        self.assertTrue(second["session"]["auto_base"])
        self.assertLess(
            second["budget"]["transmitted_bytes"],
            first["budget"]["transmitted_bytes"],
        )
        self.assertTrue(third["cache"]["hit"])
        status = session_status("demo", "task-123")
        self.assertEqual(status["last_pack_id"], first["pack_id"])
        self.assertGreater(status["evidence_count"], 0)

    def test_adaptive_budget_uses_query_complexity_and_hard_ceiling(self):
        focused = build_context_pack(
            "demo", "sensor timeout", snapshot_id=self.snapshot,
            max_bytes=6000, adaptive_budget=True,
        )
        broad = build_context_pack(
            "demo", "architecture security migration impact across modules",
            snapshot_id=self.snapshot, max_bytes=6000, adaptive_budget=True,
        )
        self.assertEqual(focused["budget"]["max_bytes"], 2400)
        self.assertEqual(focused["budget"]["reason"], "focused_query")
        self.assertEqual(broad["budget"]["max_bytes"], 6000)
        self.assertEqual(broad["budget"]["reason"], "cross_cutting_query")
        self.assertLessEqual(
            focused["budget"]["transmitted_bytes"], focused["budget"]["max_bytes"]
        )

    def test_session_auto_delta_sends_changed_evidence(self):
        first = build_context_pack(
            "demo", "sensor timeout", snapshot_id=self.snapshot,
            session_id="changing-task", max_bytes=5000,
        )
        (self.repo / "sensor.py").write_text(
            "def read_sensor():\n"
            "    # timeout and retry handling changed\n"
            "    return {'quality': 'checked'}\n",
            encoding="utf-8",
        )
        changed_snapshot = index("demo", self.repo)["snapshot"]
        delta = build_context_pack(
            "demo", "sensor timeout", snapshot_id=changed_snapshot,
            session_id="changing-task", max_bytes=5000,
        )
        self.assertEqual(delta["base_pack_id"], first["pack_id"])
        self.assertTrue(delta["session"]["auto_base"])
        self.assertEqual(len(delta["evidence"]), 1)
        self.assertNotEqual(
            delta["evidence"][0]["content_hash"],
            first["evidence"][0]["content_hash"],
        )

    def test_quality_fields_and_cached_pack_freshness(self):
        first = build_context_pack(
            "demo", "sensor timeout", snapshot_id=self.snapshot, max_bytes=5000
        )
        self.assertIn(first["evidence_coverage"], {
            "sufficient", "partial", "insufficient", "unknown",
        })
        self.assertIn(first["contradiction_detected"], {True, False, "unknown"})
        self.assertFalse(first["stale_snapshot"])
        self.assertIn("omitted_relevant_candidates", first)
        self.assertIn("recommended_next_query", first)
        (self.repo / "sensor.py").write_text(
            "def read_sensor():\n    return {'quality': 'changed'}\n",
            encoding="utf-8",
        )
        cached = build_context_pack(
            "demo", "sensor timeout", snapshot_id=self.snapshot, max_bytes=5000
        )
        self.assertTrue(cached["cache"]["hit"])
        self.assertTrue(cached["stale_snapshot"])
        self.assertIn("related_files_changed", cached["escalation_reasons"])
        self.assertEqual(first["pack_id"], cached["pack_id"])

    def test_budget_extension_is_reasoned_not_automatic(self):
        routine = build_context_pack(
            "demo", "sensor timeout", snapshot_id=self.snapshot, max_bytes=5000
        )
        security = build_context_pack(
            "demo", "security credential review",
            snapshot_id=self.snapshot, max_bytes=5000,
        )
        self.assertEqual(
            routine["budget_extension"]["recommended"],
            routine["evidence_coverage"] != "sufficient",
        )
        self.assertTrue(security["budget_extension"]["recommended"])
        self.assertIn("security", security["budget_extension"]["reasons"])


if __name__ == "__main__":
    unittest.main()
