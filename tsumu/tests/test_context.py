from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.context import build_context_pack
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


if __name__ == "__main__":
    unittest.main()
