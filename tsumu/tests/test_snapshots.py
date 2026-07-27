from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from local_workbench.indexer import index
import local_workbench.indexer as indexer_module
from local_workbench.reports import inspect, search
from local_workbench.store import add_project, connect, current_snapshot_id


class ImmutableSnapshotTests(unittest.TestCase):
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

    def test_old_snapshot_survives_modify_and_delete(self):
        source = self.repo / "module.py"
        source.write_text("def old_name():\n    return 'old'\n", encoding="utf-8")
        first = index("demo", self.repo)["snapshot"]
        source.write_text("def new_name():\n    return 'new'\n", encoding="utf-8")
        second = index("demo", self.repo)["snapshot"]
        source.unlink()
        third = index("demo", self.repo)["snapshot"]

        self.assertIn("old", inspect("demo", "module.py", first)["preview"]["text"])
        self.assertIn("new", inspect("demo", "module.py", second)["preview"]["text"])
        self.assertEqual(search("demo", "old_name", snapshot_id=first)[0]["snapshot"], first)
        self.assertEqual(search("demo", "new_name", snapshot_id=second)[0]["snapshot"], second)
        self.assertEqual(search("demo", "new_name", snapshot_id=third), [])

    def test_failed_staging_never_becomes_current(self):
        (self.repo / "a.py").write_text("x = 1\n", encoding="utf-8")
        published = index("demo", self.repo)["snapshot"]

        def broken(_root):
            yield "a.py", self.repo / "a.py"
            raise RuntimeError("injected scan failure")

        with patch("local_workbench.indexer._iter_files", broken):
            with self.assertRaisesRegex(RuntimeError, "injected"):
                index("demo", self.repo)
        self.assertEqual(current_snapshot_id("demo"), published)
        with connect() as db:
            failed = db.execute(
                "SELECT state,error_json FROM snapshots ORDER BY id DESC LIMIT 1"
            ).fetchone()
        self.assertEqual(failed["state"], "failed")
        self.assertNotIn(str(self.repo), failed["error_json"])

    def test_protected_content_is_never_stored(self):
        (self.repo / ".env").write_text("API_KEY=never-store-this\n", encoding="utf-8")
        (self.repo / "data.db").write_bytes(b"private database bytes")
        snapshot = index("demo", self.repo)["snapshot"]
        with connect() as db:
            protected = db.execute(
                "SELECT path,sha256,content_read,blob_sha256 FROM snapshot_files "
                "WHERE snapshot_id=? ORDER BY path",
                (snapshot,),
            ).fetchall()
            blobs = db.execute("SELECT content FROM content_blobs").fetchall()
        self.assertEqual([row["sha256"] for row in protected], ["CONTENT_NOT_READ"] * 2)
        self.assertTrue(all(not row["content_read"] and row["blob_sha256"] is None for row in protected))
        self.assertNotIn(b"never-store-this", b"".join(bytes(row["content"]) for row in blobs))

    def test_gitignore_and_custom_ignore(self):
        (self.repo / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
        (self.repo / ".tsumuignore").write_text("custom.txt\n", encoding="utf-8")
        (self.repo / "ignored.txt").write_text("ignored\n", encoding="utf-8")
        (self.repo / "custom.txt").write_text("custom\n", encoding="utf-8")
        (self.repo / "kept.txt").write_text("kept\n", encoding="utf-8")
        os.system(f"git -C {self.repo} init -q")
        snapshot = index("demo", self.repo)["snapshot"]
        with connect() as db:
            paths = {
                row["path"] for row in db.execute(
                    "SELECT path FROM snapshot_files WHERE snapshot_id=?", (snapshot,)
                )
            }
        self.assertIn("kept.txt", paths)
        self.assertNotIn("ignored.txt", paths)
        self.assertNotIn("custom.txt", paths)

    def test_concurrent_builders_publish_exactly_one(self):
        (self.repo / "a.py").write_text("value = 1\n", encoding="utf-8")
        first = index("demo", self.repo)["snapshot"]
        (self.repo / "a.py").write_text("value = 2\n", encoding="utf-8")
        original = indexer_module._iter_files
        barrier = threading.Barrier(2)

        def synchronized(root):
            barrier.wait(timeout=5)
            yield from original(root)

        with patch("local_workbench.indexer._iter_files", synchronized):
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda _: index("demo", self.repo), range(2)))
        self.assertEqual(sum(result["published"] for result in results), 1)
        self.assertEqual(
            {result["state"] for result in results}, {"published", "superseded"}
        )
        current = current_snapshot_id("demo")
        self.assertNotEqual(current, first)
        self.assertIn("value = 2", inspect("demo", "a.py", current)["preview"]["text"])

    def test_parallel_index_is_deterministic_and_uses_multiple_workers(self):
        for number in range(40):
            (self.repo / f"module_{number:02d}.py").write_text(
                f"def value_{number}():\n    return {number}\n",
                encoding="utf-8",
            )
        threads: set[str] = set()
        lock = threading.Lock()
        original = indexer_module._process_candidate

        def observed(root, project_name, candidate):
            with lock:
                threads.add(threading.current_thread().name)
            time.sleep(0.002)
            return original(root, project_name, candidate)

        serial_plan = {
            "workers": 1, "mode": "serial", "reason": "test",
        }
        parallel_plan = {
            "workers": 4, "mode": "parallel", "reason": "test",
        }
        with patch(
            "local_workbench.indexer.index_worker_plan",
            return_value=serial_plan,
        ):
            serial = index("demo", self.repo)
        for path in self.repo.glob("module_*.py"):
            stat = path.stat()
            os.utime(
                path,
                ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000),
            )
        with patch(
            "local_workbench.indexer.index_worker_plan",
            return_value=parallel_plan,
        ), patch(
            "local_workbench.indexer._process_candidate",
            side_effect=observed,
        ):
            parallel = index("demo", self.repo)

        self.assertEqual(serial["manifest_hash"], parallel["manifest_hash"])
        self.assertEqual(parallel["metrics"]["index_workers"], 4)
        self.assertEqual(parallel["metrics"]["parallelized_files"], 40)
        self.assertGreater(len(threads), 1)

    def test_small_warm_index_stays_serial(self):
        (self.repo / "small.py").write_text("value = 1\n", encoding="utf-8")
        first = index("demo", self.repo)
        second = index("demo", self.repo)
        self.assertEqual(first["metrics"]["index_mode"], "serial")
        self.assertEqual(second["metrics"]["index_mode"], "serial")
        self.assertEqual(second["metrics"]["parallelized_files"], 0)


if __name__ == "__main__":
    unittest.main()
