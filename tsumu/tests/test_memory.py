from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.memory import (
    get_memory, list_memories, replay_plan, save_memory, save_recipe,
    search_memories, supersede_memory,
)
from local_workbench.store import add_project


class MemoryTests(unittest.TestCase):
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

    def test_memory_redaction_search_and_supersede(self):
        old = save_memory("demo", "decision", "Use SQLite", "api_key=abcdefghijklmnop",
                          scope="storage", evidence=[{"path": "src/db.py", "line": 4}])
        self.assertNotIn("abcdefghijklmnop", repr(old))
        self.assertEqual(search_memories("demo", "sqlite storage")[0]["id"], old["id"])
        new = save_memory("demo", "decision", "Use SQLite WAL", "Concurrent reads")
        self.assertTrue(supersede_memory("demo", old["id"], new["id"])["stale"])
        self.assertEqual([item["id"] for item in list_memories("demo")], [new["id"]])
        self.assertEqual(get_memory("demo", old["id"])["superseded_by"], new["id"])

    def test_memory_bounds_and_evidence_paths(self):
        with self.assertRaises(ValueError):
            save_memory("demo", "idea", "x", "y")
        with self.assertRaises(ValueError):
            save_memory("demo", "incident", "x", "y", evidence={"path": "../secret"})
        with self.assertRaises(ValueError):
            save_memory("demo", "incident", "x" * 201, "y")

    def test_recipe_is_plan_only_and_rejects_writes(self):
        recipe = save_recipe("demo", "Find errors", [
            {"argv": ["rg", "ERROR", "src"], "note": "Locate errors"},
            "git log --oneline",
        ], policy_version="read-only-v1", tool_version="tsumu-1")
        plan = replay_plan("demo", recipe["id"])
        self.assertEqual(plan["execution"], "not_started")
        self.assertEqual(plan["steps"][0]["argv"][0], "rg")
        with self.assertRaises(ValueError):
            save_recipe("demo", "bad", ["rm -rf build"])
        with self.assertRaises(ValueError):
            save_recipe("demo", "bad shell", ["rg TODO | xargs rm"])


if __name__ == "__main__":
    unittest.main()
