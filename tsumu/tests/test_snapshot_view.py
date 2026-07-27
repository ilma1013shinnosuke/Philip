from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.indexer import index
from local_workbench.reports import search, search_many
from local_workbench.snapshot_view import SnapshotView
from local_workbench.store import add_project


class SnapshotViewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.repo = root / "repo"
        (self.repo / "src").mkdir(parents=True)
        (self.repo / "docs").mkdir()
        (self.repo / "src" / "adapter.py").write_text(
            "def adapter_timeout():\n"
            "    retry = 2\n"
            "    return retry\n",
            encoding="utf-8",
        )
        (self.repo / "docs" / "DESIGN.md").write_text(
            "# Adapter timeout contract\nRetry is required.\n",
            encoding="utf-8",
        )
        self.env = patch.dict(
            os.environ, {"WORKBENCH_HOME": str(root / "state")}
        )
        self.env.start()
        add_project("demo", self.repo)
        self.snapshot = index("demo", self.repo)["snapshot"]

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_multi_query_matches_individual_search(self):
        view = SnapshotView.load("demo", self.snapshot)
        many = search_many(
            "demo",
            {
                "normal": "adapter timeout",
                "counter": "retry violation mismatch",
            },
            {"normal": 10, "counter": 10},
            self.snapshot,
            view=view,
        )
        individual = search(
            "demo", "adapter timeout", 10, self.snapshot, view=view
        )
        self.assertEqual(many["normal"], individual)
        self.assertLessEqual(len(view._text_cache), len(view.rows))

    def test_view_remains_bound_to_immutable_snapshot(self):
        view = SnapshotView.load("demo", self.snapshot)
        before = search(
            "demo", "adapter timeout", 10, self.snapshot, view=view
        )
        (self.repo / "src" / "adapter.py").write_text(
            "def unrelated():\n    pass\n",
            encoding="utf-8",
        )
        after = search(
            "demo", "adapter timeout", 10, self.snapshot, view=view
        )
        self.assertEqual(before, after)
        self.assertTrue(after)


if __name__ == "__main__":
    unittest.main()
