from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.store import add_project, connect
from local_workbench.tasks import TaskCoordinator
from local_workbench.indexer import index


class TaskCoordinatorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.env = patch.dict(os.environ, {"WORKBENCH_HOME": str(self.root / "state")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_submit_wait_and_persist(self):
        repo = self.root / "repo"
        repo.mkdir()
        (repo / "main.py").write_text("def hello():\n    return 1\n")
        add_project("demo", repo)
        with TaskCoordinator(max_workers=2) as tasks:
            submitted = tasks.submit(["context", "changed"], "demo")
            completed = tasks.wait(submitted["id"], timeout=5)
            self.assertEqual(completed["state"], "succeeded")
            self.assertTrue(completed["result"]["ok"])
            self.assertEqual(tasks.list("succeeded")[0]["id"], submitted["id"])

    def test_rejects_mutating_and_executing_commands(self):
        repo = self.root / "repo"
        repo.mkdir()
        add_project("demo", repo)
        with TaskCoordinator() as tasks:
            with self.assertRaisesRegex(ValueError, "allowlist"):
                tasks.submit(["project", "add", "/tmp/x"], "demo")
            planned = tasks.submit(["test"], "demo")
            result = tasks.wait(planned["id"], timeout=5)
            self.assertFalse(result["result"]["data"]["executed"])
            with self.assertRaisesRegex(ValueError, "forbidden"):
                tasks.submit(
                    ["test", "--approve-isolated-execution"], "demo"
                )

    def test_running_tasks_become_interrupted(self):
        with connect() as db:
            db.execute(
                "INSERT INTO tasks(id,project,argv_json,state,created_at) VALUES(?,?,?,?,?)",
                ("old", "demo", json.dumps(["context", "changed"]), "running", "2020-01-01"),
            )
        coordinator = TaskCoordinator()
        try:
            self.assertEqual(coordinator.status("old")["state"], "interrupted")
        finally:
            coordinator.close()

    def test_fixed_snapshot_reads_run_in_parallel(self):
        repo = self.root / "parallel-repo"
        repo.mkdir()
        (repo / "main.py").write_text("def hello():\n    return 1\n")
        add_project("parallel", repo)
        snapshot = index("parallel", repo)["snapshot"]
        active = 0
        maximum = 0
        lock = threading.Lock()

        def slow_execute(_argv):
            nonlocal active, maximum
            with lock:
                active += 1
                maximum = max(maximum, active)
            time.sleep(0.08)
            with lock:
                active -= 1
            return {"ok": True}

        with patch(
            "local_workbench.tasks.resource_snapshot",
            return_value={"recommended_workers": 2},
        ), patch.object(TaskCoordinator, "_execute", side_effect=slow_execute):
            with TaskCoordinator(max_workers=2) as tasks:
                first = tasks.submit(
                    ["search", "hello"], "parallel", snapshot_id=snapshot
                )
                second = tasks.submit(
                    ["search", "main"], "parallel", snapshot_id=snapshot
                )
                tasks.wait(first["id"], 2)
                tasks.wait(second["id"], 2)
        self.assertEqual(maximum, 2)

    def test_partial_task_can_be_resumed(self):
        repo = self.root / "partial-repo"
        repo.mkdir()
        (repo / "main.py").write_text("value = 1\n")
        add_project("partial", repo)
        snapshot = index("partial", repo)["snapshot"]
        with TaskCoordinator(output_limit=1024) as tasks:
            with patch.object(
                TaskCoordinator, "_execute",
                return_value={"ok": True, "data": "x" * 5000},
            ):
                submitted = tasks.submit(
                    ["search", "value"], "partial", snapshot_id=snapshot
                )
                partial = tasks.wait(submitted["id"], 2)
                self.assertEqual(partial["state"], "partial")
                resumed = tasks.resume(submitted["id"])
                self.assertIn(resumed["state"], {"queued", "running", "partial", "succeeded"})

    def test_cache_key_is_single_flight(self):
        repo = self.root / "repo"
        repo.mkdir()
        add_project("demo", repo)
        with TaskCoordinator(max_workers=1) as tasks:
            first = tasks.submit(["context", "changed"], "demo", cache_key="same")
            second = tasks.submit(["context", "changed"], "demo", cache_key="same")
            self.assertEqual(first["id"], second["id"])

    def test_failed_dependency_blocks_dependent(self):
        repo = self.root / "repo"
        repo.mkdir()
        add_project("demo", repo)
        with patch.object(TaskCoordinator, "_execute", side_effect=RuntimeError("boom")):
            with TaskCoordinator(max_workers=2) as tasks:
                parent = tasks.submit(["context", "changed"], "demo")
                child = tasks.submit(
                    ["context", "changed"], "demo", dependencies=[parent["id"]]
                )
                self.assertEqual(tasks.wait(parent["id"], timeout=5)["state"], "failed")
                self.assertEqual(tasks.wait(child["id"], timeout=5)["state"], "blocked")


if __name__ == "__main__":
    unittest.main()
