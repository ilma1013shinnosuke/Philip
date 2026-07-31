from __future__ import annotations

from contextlib import closing
import fcntl
import os
import plistlib
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import Mock, patch

from local_workbench.api import run_command
from local_workbench.indexer import index
from local_workbench.macos_storage import install_schedule, schedule_status
from local_workbench.storage_maintenance import (
    inventory,
    maintenance_plan,
    run_maintenance,
)
from local_workbench.store import add_project, connect


NOW = datetime(2026, 7, 31, 12, 0, tzinfo=timezone.utc)


class StorageMaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.state = self.root / "state"
        self.env = patch.dict(
            os.environ, {"WORKBENCH_HOME": str(self.state)}
        )
        self.env.start()
        repo = self.root / "repo"
        repo.mkdir()
        (repo / "code.py").write_text("answer = 42\n", encoding="utf-8")
        add_project("demo", repo)
        self.current = index("demo", repo)["snapshot"]

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def _seed_candidates(self):
        with connect() as db:
            db.execute(
                """INSERT INTO reuse_results(
                   fingerprint,kind,conditions_json,summary_json,status,
                   size_bytes,contains_sensitive_data,created_at)
                   VALUES('old','test','{}','{}','success',2,0,
                          '2026-01-01T00:00:00Z')"""
            )
            snapshot_ids = []
            for suffix in ("candidate", "referenced", "rollback"):
                cursor = db.execute(
                    """INSERT INTO snapshots(
                       project,build_id,state,completed_at,total_bytes)
                       VALUES('demo',?,'superseded',
                              '2026-01-01T00:00:00Z',100)""",
                    (suffix,),
                )
                snapshot_ids.append(int(cursor.lastrowid))
            candidate, referenced, rollback = snapshot_ids
            db.execute(
                """INSERT INTO tasks(
                   id,project,argv_json,state,snapshot_id,created_at)
                   VALUES('task-ref','demo','[]','succeeded',?,
                          '2026-01-01T00:00:00Z')""",
                (referenced,),
            )
            db.execute(
                "INSERT INTO content_blobs(sha256,content,byte_count) "
                "VALUES('candidate-blob',X'61',1)"
            )
            db.execute(
                """INSERT INTO snapshot_files(
                   snapshot_id,path_id,path,size,mtime_ns,sha256,category,
                   is_text,content_read,blob_sha256)
                   VALUES(?,'path','code.py',1,1,'candidate-blob','source',
                          1,1,'candidate-blob')""",
                (candidate,),
            )
            db.execute(
                "INSERT INTO content_blobs(sha256,content,byte_count) "
                "VALUES('orphan-blob',X'6263',2)"
            )
            db.execute(
                """INSERT INTO proof_bundles(
                   proof_bundle_id,project,snapshot_id,task_digest,payload_json)
                   VALUES('proof','demo',?,'digest','{}')""",
                (self.current,),
            )
            for delivery_id in ("expired-free", "expired-referenced"):
                db.execute(
                    """INSERT INTO evidence_deliveries(
                       delivery_id,project,receiver_id,proof_bundle_id,
                       snapshot_id,profile,state,input_digest,payload_json,
                       private_fragments_json,expires_at)
                       VALUES(?,'demo','receiver','proof',?,'compact','expired',
                              ?,'{}','[]','2026-01-01T00:00:00Z')""",
                    (delivery_id, self.current, delivery_id),
                )
            db.execute(
                """INSERT INTO savings_measurements(
                   measurement_id,project,source_kind,source_id,delivery_id,
                   route,task_class,state,started_at)
                   VALUES('measurement','demo','delivery','source',
                          'expired-referenced','standard','test','closed',
                          '2026-01-01T00:00:00Z')"""
            )
        return candidate, referenced, rollback

    def test_inventory_and_dry_run_are_read_only(self):
        self._seed_candidates()
        before = self.state.joinpath("workbench.sqlite3").stat()
        report = inventory(now=NOW)
        plan = maintenance_plan(now=NOW)
        after = self.state.joinpath("workbench.sqlite3").stat()
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["integrity"], "ok")
        self.assertFalse(report["write_performed"])
        self.assertEqual(plan["mode"], "dry_run")
        self.assertEqual(before.st_size, after.st_size)
        self.assertEqual(before.st_mtime_ns, after.st_mtime_ns)
        self.assertEqual(report["candidates"]["reuse_cache"]["count"], 1)
        self.assertEqual(
            report["candidates"]["expired_deliveries"]["count"], 1
        )
        self.assertEqual(
            report["candidates"]["superseded_snapshots"]["count"], 1
        )

    def test_apply_deletes_only_unreferenced_candidates(self):
        candidate, referenced, rollback = self._seed_candidates()
        result = run_maintenance(now=NOW)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["mode"], "apply")
        self.assertFalse(result["vacuum_performed"])
        with connect() as db:
            snapshot_ids = {
                int(row["id"]) for row in db.execute("SELECT id FROM snapshots")
            }
            deliveries = {
                row["delivery_id"]
                for row in db.execute(
                    "SELECT delivery_id FROM evidence_deliveries"
                )
            }
            blobs = {
                row["sha256"]
                for row in db.execute("SELECT sha256 FROM content_blobs")
            }
            reuse_count = db.execute(
                "SELECT COUNT(*) FROM reuse_results"
            ).fetchone()[0]
        self.assertNotIn(candidate, snapshot_ids)
        self.assertIn(self.current, snapshot_ids)
        self.assertIn(referenced, snapshot_ids)
        self.assertIn(rollback, snapshot_ids)
        self.assertEqual(deliveries, {"expired-referenced"})
        self.assertNotIn("candidate-blob", blobs)
        self.assertNotIn("orphan-blob", blobs)
        self.assertEqual(reuse_count, 0)

    def test_failure_rolls_back_the_transaction(self):
        self._seed_candidates()
        with connect() as db:
            before = db.execute(
                "SELECT COUNT(*) FROM reuse_results"
            ).fetchone()[0]
            db.execute(
                """CREATE TRIGGER reject_reuse_delete
                   BEFORE DELETE ON reuse_results
                   BEGIN SELECT RAISE(ABORT, 'injected failure'); END"""
            )
        result = run_maintenance(now=NOW)
        self.assertEqual(result["status"], "rolled_back")
        self.assertFalse(result["write_performed"])
        with connect() as db:
            after = db.execute(
                "SELECT COUNT(*) FROM reuse_results"
            ).fetchone()[0]
        self.assertEqual(before, after)

    def test_scheduled_mode_stops_when_busy(self):
        self._seed_candidates()
        result = run_maintenance(
            scheduled=True, now=NOW, load_average=8.0, cpu_count=2
        )
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "system_busy")
        with connect() as db:
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM reuse_results").fetchone()[0],
                1,
            )

    def test_single_flight_lock_stops_a_second_run(self):
        lock_path = self.state / "maintenance.lock"
        descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = run_maintenance(now=NOW)
        finally:
            os.close(descriptor)
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["reason"], "maintenance_already_running")

    def test_old_database_without_history_is_supported(self):
        with connect() as db:
            db.execute("DROP TABLE storage_maintenance_runs")
        report = inventory(now=NOW)
        self.assertEqual(report["status"], "ready")
        self.assertEqual(report["growth"]["status"], "baseline_unavailable")
        with connect() as db:
            # connect() performs migrations; the read-only inventory did not.
            self.assertIn(
                "storage_maintenance_runs",
                {
                    row["name"] for row in db.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                },
            )

    def test_apply_adds_history_to_v2_database_transactionally(self):
        with connect() as db:
            db.execute("DROP TABLE storage_maintenance_runs")
        result = run_maintenance(now=NOW)
        self.assertEqual(result["status"], "completed")
        with connect() as db:
            self.assertEqual(
                db.execute(
                    "SELECT COUNT(*) FROM storage_maintenance_runs"
                ).fetchone()[0],
                1,
            )

    def test_incompatible_old_database_stops_without_migration(self):
        with connect() as db:
            db.execute("DROP TABLE reuse_results")
        report = inventory(now=NOW)
        self.assertEqual(report["status"], "blocked")
        self.assertIn("missing_table:reuse_results", report["schema_issues"])
        result = run_maintenance(now=NOW)
        self.assertEqual(result["status"], "blocked")
        database = self.state / "workbench.sqlite3"
        with closing(sqlite3.connect(
            f"{database.as_uri()}?mode=ro", uri=True
        )) as db:
            tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        self.assertNotIn("reuse_results", tables)

    def test_inventory_is_available_while_wal_writer_is_active(self):
        writer = connect()
        try:
            writer.execute("BEGIN IMMEDIATE")
            writer.execute(
                "UPDATE project_state SET last_metrics_json='{}' "
                "WHERE project='demo'"
            )
            report = inventory(now=NOW)
        finally:
            writer.rollback()
            writer.close()
        self.assertEqual(report["status"], "ready")
        self.assertFalse(report["write_performed"])

    def test_max_delete_reports_remaining_candidates(self):
        self._seed_candidates()
        result = run_maintenance(now=NOW, max_delete=1)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["deleted_count"], 1)
        self.assertTrue(result["remaining_candidates"])
        self.assertEqual(result["unprocessed_reason"], "max_delete_limit")

    def test_read_only_api_allows_inventory_but_not_maintenance(self):
        status, payload = run_command(["storage", "inventory"])
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["status"], "ready")
        status, payload = run_command(["storage", "maintain", "--apply"])
        self.assertEqual(status, 403)
        self.assertEqual(payload["error"]["type"], "command_not_allowed")

    def test_physical_inventory_stops_on_symlink(self):
        target = self.root / "outside"
        target.write_text("outside", encoding="utf-8")
        (self.state / "unexpected-link").symlink_to(target)
        report = inventory(now=NOW)
        self.assertEqual(report["status"], "blocked")
        self.assertEqual(report["reason"], "physical_inventory_incomplete")

    def test_schedule_install_uses_low_priority_bounded_command(self):
        executable = self.root / "philip"
        executable.write_text("#!/bin/sh\n", encoding="utf-8")
        runner = Mock(return_value=Mock(returncode=0))
        result = install_schedule(
            interval_hours=24,
            platform="darwin",
            executable=str(executable),
            user_home=self.root,
            uid=501,
            runner=runner,
        )
        self.assertTrue(result["installed"])
        destination = (
            self.root / "Library" / "LaunchAgents"
            / "com.philip.storage-maintenance.plist"
        )
        payload = plistlib.loads(destination.read_bytes())
        self.assertEqual(
            payload["ProgramArguments"][1:],
            ["storage", "maintain", "--scheduled", "--json"],
        )
        self.assertTrue(payload["LowPriorityIO"])
        self.assertFalse(payload["RunAtLoad"])
        self.assertEqual(payload["StandardOutPath"], "/dev/null")
        self.assertTrue(schedule_status(user_home=self.root)["installed"])

    def test_schedule_install_failure_removes_new_unloaded_plist(self):
        executable = self.root / "philip"
        executable.write_text("#!/bin/sh\n", encoding="utf-8")
        runner = Mock(side_effect=[
            Mock(returncode=0), Mock(returncode=1),
        ])
        with self.assertRaises(OSError):
            install_schedule(
                platform="darwin",
                executable=str(executable),
                user_home=self.root,
                uid=501,
                runner=runner,
            )
        self.assertFalse(
            (self.root / "Library" / "LaunchAgents"
             / "com.philip.storage-maintenance.plist").exists()
        )

    def test_read_only_api_allows_schedule_status_not_install(self):
        with patch("local_workbench.cli.storage_schedule_status") as status_fn:
            status_fn.return_value = {"installed": False}
            status, payload = run_command([
                "storage", "schedule", "status"
            ])
        self.assertEqual(status, 200)
        self.assertFalse(payload["data"]["installed"])
        status, payload = run_command([
            "storage", "schedule", "install"
        ])
        self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
