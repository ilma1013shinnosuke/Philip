from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.analysis import affected, build_graph
from local_workbench.indexer import index
from local_workbench.store import add_project


class AnalysisGraphTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.env = patch.dict(os.environ, {"WORKBENCH_HOME": str(self.root / "state")})
        self.env.start()
        add_project("demo", self.repo)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def write(self, path: str, text: str) -> None:
        target = self.repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")

    def test_reverse_impact_and_test_association(self):
        self.write("core.py", "def decide():\n    return 1\n")
        self.write("service.py", "import core\n\ndef run():\n    return core.decide()\n")
        self.write("tests/test_core.py", "import core\n\ndef test_decide():\n    assert core.decide()\n")
        snapshot = index("demo", self.repo)["snapshot"]

        graph = build_graph("demo", snapshot)
        pairs = {(edge["from"], edge["to"], edge["kind"]) for edge in graph["edges"]}
        self.assertIn(("service.py", "core.py", "import"), pairs)
        self.assertIn(("tests/test_core.py", "core.py", "import"), pairs)
        impacted = {item["path"] for item in affected("demo", ["core.py"], snapshot)["impacted"]}
        self.assertEqual(impacted, {"core.py", "service.py", "tests/test_core.py"})

    def test_cycle_is_reported(self):
        self.write("a.py", "import b\n")
        self.write("b.py", "import a\n")
        snapshot = index("demo", self.repo)["snapshot"]
        self.assertIn(["a.py", "b.py"], build_graph("demo", snapshot)["cycles"])

    def test_explicit_snapshot_never_reads_live_repository(self):
        self.write("old.py", "def old_symbol():\n    pass\n")
        old_snapshot = index("demo", self.repo)["snapshot"]
        (self.repo / "old.py").unlink()
        self.write("new.py", "def new_symbol():\n    pass\n")
        index("demo", self.repo)

        graph = build_graph("demo", old_snapshot)
        self.assertEqual([item["path"] for item in graph["files"]], ["old.py"])
        self.assertEqual(graph["files"][0]["symbols"], ["old_symbol"])


if __name__ == "__main__":
    unittest.main()
