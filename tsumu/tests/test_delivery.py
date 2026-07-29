from __future__ import annotations

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from local_workbench.api import run_command
from local_workbench.delivery import (
    _delivery_content,
    _digest,
    acknowledge_delivery,
    apply_exact_patch,
    delivery_status,
    make_exact_patch,
    prepare_delivery,
    prepare_task,
)
from local_workbench.evidence import build_proof_bundle
from local_workbench.indexer import index
from local_workbench.metrics import metrics_report
from local_workbench.store import add_project, connect
from local_workbench.tasks import TaskCoordinator


class HermesDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.repo = root / "repo"
        (self.repo / "docs").mkdir(parents=True)
        (self.repo / "src").mkdir()
        (self.repo / "tests").mkdir()
        (self.repo / "docs" / "CONTRACT.md").write_text(
            "# Adapter timeout contract\n"
            "The adapter timeout must return a confirmed result.\n",
            encoding="utf-8",
        )
        self.source = self.repo / "src" / "adapter.py"
        self.source.write_text(
            "def execute_with_timeout():\n"
            "    timeout = 5\n"
            "    retry = 2\n"
            "    quality = 'confirmed'\n"
            "    result = {'timeout': timeout, 'retry': retry}\n"
            "    result['quality'] = quality\n"
            "    result['check01'] = 'confirmed'\n"
            "    result['check02'] = 'confirmed'\n"
            "    result['check03'] = 'confirmed'\n"
            "    result['check04'] = 'confirmed'\n"
            "    result['check05'] = 'confirmed'\n"
            "    result['check06'] = 'confirmed'\n"
            "    result['check07'] = 'confirmed'\n"
            "    result['check08'] = 'confirmed'\n"
            "    result['check09'] = 'confirmed'\n"
            "    result['check10'] = 'confirmed'\n"
            "    result['check11'] = 'confirmed'\n"
            "    result['check12'] = 'confirmed'\n"
            "    return result\n"
            "\n\n\n\n"
            "def unrelated_helper():\n"
            "    return 1\n",
            encoding="utf-8",
        )
        (self.repo / "tests" / "test_adapter.py").write_text(
            "def test_execute_with_timeout():\n"
            "    assert True\n",
            encoding="utf-8",
        )
        (self.repo / ".env").write_text(
            "API_TOKEN=should-never-appear-in-delivery\n",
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

    def prepare(self, receiver: str = "codex-task-1"):
        return prepare_task(
            "demo",
            "Adapter timeout implementation test verification",
            receiver,
            profile="standard",
        )

    def test_exact_patch_round_trip(self):
        before = "one\ntwo\nthree"
        after = "one\nTWO\nthree\nfour"
        operations = make_exact_patch(before, after)
        self.assertEqual(apply_exact_patch(before, operations), after)

    def test_delivery_uses_patch_only_when_exact_and_smaller(self):
        before = "\n".join(
            f"line {number}: confirmed adapter timeout result"
            for number in range(120)
        )
        after = before.replace(
            "line 20: confirmed", "line 20: changed and confirmed"
        )
        make_hash = _digest("redacted-body", after)
        known = [{
            "fragment_id": "ef-base",
            "body_hash": "old-body",
            "path_id": "path-1",
            "evidence_class": "implementation",
            "line_start": 1,
            "line_end": 120,
            "redacted_text": before,
            "content_hash": "old-content",
            "acknowledged_delivery_id": "ed-base",
        }]
        fragments = [{
            "fragment_id": "ef-current",
            "body_hash": make_hash,
            "fact_id": "f-current",
            "path_id": "path-1",
            "path": "src/example.py",
            "class": "implementation",
            "relevance": 1.0,
            "line_start": 1,
            "line_end": 120,
            "content_hash": "new-content",
            "envelope_hash": "new-envelope",
            "text": after,
        }]
        content, _ = _delivery_content(
            fragments, known, allow_patch=True
        )
        self.assertEqual(content["mode"], "patch")
        item = content["patches"][0]
        self.assertEqual(item["result_body_hash"], make_hash)
        self.assertEqual(
            apply_exact_patch(before, item["operations"]), after
        )

    def test_unacknowledged_delivery_is_reused_but_not_suppressed(self):
        first = self.prepare()
        second = self.prepare()
        self.assertEqual(first["delivery_id"], second["delivery_id"])
        self.assertTrue(second["cache"]["hit"])
        self.assertTrue(first["delivery"]["full_fragments"])
        self.assertFalse(first["delivery"]["references"])

    def test_acknowledged_evidence_becomes_reference(self):
        first = self.prepare()
        acknowledged = acknowledge_delivery(
            "demo", first["delivery_id"], "codex-task-1"
        )
        self.assertGreater(acknowledged["known_fragment_count"], 0)
        second = self.prepare()
        self.assertEqual(second["delivery"]["mode"], "reference")
        self.assertFalse(second["delivery"]["full_fragments"])
        self.assertIn("quality_ref", second)
        self.assertNotIn("quality", second)
        self.assertGreater(second["metrics"]["reduction_rate"], 0.4)
        self.assertEqual(
            len(second["delivery"]["references"]),
            acknowledged["known_fragment_count"],
        )
        self.assertNotIn(
            "should-never-appear",
            str(second),
        )
        metrics = metrics_report("demo")["hermes_delivery"]
        self.assertGreaterEqual(metrics["fragment_counts"]["reference"], 1)
        self.assertGreater(metrics["suppressed_bytes"], 0)

        recovered = prepare_task(
            "demo",
            "Adapter timeout implementation test verification",
            "codex-task-1",
            profile="standard",
            force_full=True,
        )
        self.assertEqual(recovered["delivery"]["mode"], "full")
        self.assertFalse(recovered["delivery"]["base_required"])
        self.assertIn("quality", recovered)

    def test_small_change_uses_verified_patch_or_safe_full(self):
        first = self.prepare()
        acknowledge_delivery("demo", first["delivery_id"], "codex-task-1")
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "timeout = 5", "timeout = 10"
            ),
            encoding="utf-8",
        )
        index("demo", self.repo)
        changed = self.prepare()
        self.assertIn(
            changed["delivery"]["mode"], {"mixed", "patch", "full"}
        )
        self.assertNotEqual(changed["delivery"]["mode"], "full")
        self.assertTrue(
            changed["delivery"]["patches"]
            or changed["delivery"]["references"]
        )
        with connect() as db:
            known = {
                row["fragment_id"]: row["redacted_text"]
                for row in db.execute(
                    """SELECT fragment_id,redacted_text FROM receiver_evidence
                       WHERE project='demo' AND receiver_id='codex-task-1'"""
                )
            }
        for item in changed["delivery"]["patches"]:
            self.assertTrue(item["locally_verified"])
            rebuilt = apply_exact_patch(
                known[item["base_fragment_id"]], item["operations"]
            )
            self.assertIn("timeout = 10", rebuilt)
            self.assertEqual(item["result_body_hash"], item["body_hash"])
        if not changed["delivery"]["patches"]:
            delivered = " ".join(
                item.get("text", "")
                for item in changed["delivery"]["full_fragments"]
            )
            self.assertIn("timeout = 10", delivered)

    def test_receivers_are_isolated_and_ack_is_bound(self):
        first = self.prepare("codex-a")
        with self.assertRaisesRegex(ValueError, "different receiver"):
            acknowledge_delivery("demo", first["delivery_id"], "codex-b")
        acknowledge_delivery("demo", first["delivery_id"], "codex-a")
        other = self.prepare("codex-b")
        self.assertEqual(other["delivery"]["mode"], "full")
        status = delivery_status("demo", "codex-a")
        self.assertGreater(status["known_fragment_count"], 0)
        self.assertFalse(status["content_included"])

    def test_existing_state_survives_additive_hermes_schema_upgrade(self):
        with connect() as db:
            before = db.execute(
                "SELECT current_snapshot_id FROM project_state WHERE project='demo'"
            ).fetchone()["current_snapshot_id"]
            db.execute("DROP TABLE receiver_evidence")
            db.execute("DROP TABLE evidence_deliveries")
        with connect() as db:
            after = db.execute(
                "SELECT current_snapshot_id FROM project_state WHERE project='demo'"
            ).fetchone()["current_snapshot_id"]
            tables = {
                row["name"]
                for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        self.assertEqual(after, before)
        self.assertIn("evidence_deliveries", tables)
        self.assertIn("receiver_evidence", tables)

    def test_changed_file_envelope_is_not_referenced_as_unchanged(self):
        first = self.prepare()
        acknowledge_delivery("demo", first["delivery_id"], "codex-task-1")
        self.source.write_text(
            self.source.read_text(encoding="utf-8").replace(
                "def unrelated_helper():\n    return 1",
                "def unrelated_helper():\n    return 2",
            ),
            encoding="utf-8",
        )
        index("demo", self.repo)
        changed = self.prepare()
        source_ref = next(
            ref
            for ref, value in changed["delivery"]["paths"].items()
            if value["path"] == "src/adapter.py"
        )
        self.assertFalse(any(
            item["path_ref"] == source_ref
            for item in changed["delivery"]["references"]
        ))
        self.assertTrue(any(
            item["path_ref"] == source_ref
            for item in changed["delivery"]["full_fragments"]
        ))

    def test_concurrent_prepare_is_single_flight(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: self.prepare(), range(2)))
        self.assertEqual(results[0]["delivery_id"], results[1]["delivery_id"])

    def test_expired_delivery_cannot_seed_receiver_ledger(self):
        prepared = self.prepare()
        with connect() as db:
            db.execute(
                """UPDATE evidence_deliveries
                   SET expires_at='2000-01-01T00:00:00Z'
                   WHERE delivery_id=?""",
                (prepared["delivery_id"],),
            )
        with self.assertRaisesRegex(ValueError, "expired"):
            acknowledge_delivery(
                "demo", prepared["delivery_id"], "codex-task-1"
            )
        self.assertEqual(
            delivery_status("demo", "codex-task-1")["known_fragment_count"],
            0,
        )

    def test_cli_and_api_use_the_same_safe_schema(self):
        status, prepared = run_command([
            "prepare",
            "--project",
            "demo",
            "--task",
            "Adapter timeout implementation test verification",
            "--receiver",
            "api-client",
            "--profile",
            "compact",
        ])
        self.assertEqual(status, 200)
        data = prepared["data"]
        self.assertEqual(data["schema_version"], "2.2")
        status, acknowledged = run_command([
            "delivery",
            "acknowledge",
            data["delivery_id"],
            "--project",
            "demo",
            "--receiver",
            "api-client",
        ])
        self.assertEqual(status, 200)
        self.assertEqual(acknowledged["data"]["state"], "acknowledged")

    def test_task_coordinator_runs_prepare_on_fixed_snapshot(self):
        with TaskCoordinator(max_workers=2) as coordinator:
            submitted = coordinator.submit(
                [
                    "prepare",
                    "--project",
                    "demo",
                    "--task",
                    "Adapter timeout implementation test verification",
                    "--receiver",
                    "task-api-client",
                ],
                "demo",
            )
            completed = coordinator.wait(submitted["id"], timeout=10)
        self.assertEqual(completed["state"], "succeeded")
        data = completed["result"]["data"]
        self.assertEqual(data["schema_version"], "2.2")
        self.assertEqual(data["quality"]["snapshot"]["id"], self.snapshot)

    def test_high_risk_and_stale_prepare_relax_compression(self):
        high_risk = prepare_task(
            "demo",
            "security architecture design review",
            "review-client",
            profile="compact",
        )
        self.assertEqual(high_risk["effective_profile"], "review")
        self.assertTrue(
            high_risk["quality"]["frontier_review_required"]
        )
        self.assertFalse(high_risk["quality"]["quality_gate"]["passed"])

        proof = build_proof_bundle(
            "demo",
            "Adapter timeout implementation test verification",
        )
        self.source.write_text(
            "def changed_after_proof():\n    return True\n",
            encoding="utf-8",
        )
        stale = prepare_delivery(
            "demo", proof, "stale-client", profile="compact"
        )
        self.assertTrue(stale["quality"]["stale_snapshot"])
        self.assertEqual(stale["effective_profile"], "review")
        self.assertFalse(stale["quality"]["quality_gate"]["passed"])


if __name__ == "__main__":
    unittest.main()
