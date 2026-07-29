from __future__ import annotations

import json
import os
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.api import run_command
from local_workbench.context import build_context_pack
from local_workbench.delivery import (
    acknowledge_delivery,
    delivery_status,
    prepare_task,
)
from local_workbench.indexer import index
from local_workbench.metrics import record_experiment
from local_workbench.savings import (
    acknowledge_notification,
    backfill_savings,
    configure_cycle,
    cycle_status,
    finish_measurement,
    install_notification_schedule,
    notification_check,
    record_investment,
    savings_report,
)
from local_workbench.store import add_project, connect, record_run


class SavingsLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.repo = root / "repo"
        (self.repo / "docs").mkdir(parents=True)
        (self.repo / "src").mkdir()
        (self.repo / "tests").mkdir()
        (self.repo / "docs" / "CONTRACT.md").write_text(
            "# Adapter contract\n"
            "Adapter timeout retry quality requires result confirmation.\n",
            encoding="utf-8",
        )
        self.source = self.repo / "src" / "adapter.py"
        self.source.write_text(
            "def execute_with_timeout():\n"
            "    timeout = 5\n"
            "    retry = 2\n"
            "    quality = 'confirmed'\n"
            "    return {'timeout': timeout, 'retry': retry, 'quality': quality}\n",
            encoding="utf-8",
        )
        (self.repo / "tests" / "test_adapter.py").write_text(
            "def test_adapter_contract():\n"
            "    assert True\n",
            encoding="utf-8",
        )
        (self.repo / ".env").write_text(
            "API_TOKEN=ledger-secret-must-not-appear\n", encoding="utf-8"
        )
        self.env = patch.dict(
            os.environ, {"WORKBENCH_HOME": str(root / "state")}
        )
        self.env.start()
        add_project("demo", self.repo)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def prepare(self, receiver: str = "savings-client", **options):
        return prepare_task(
            "demo",
            "Adapter timeout implementation test verification",
            receiver,
            profile="standard",
            **options,
        )

    def add_provisional_measurement(
        self, *, tokens: int = 2_000, low_seconds: float = 0.2
    ):
        with connect() as db:
            db.execute(
                """INSERT INTO savings_measurements(
                   measurement_id,project,source_kind,source_id,receiver_id,
                   route,task_class,state,started_at,closed_at,
                   hard_measured_json,estimated_json,provenance_json)
                   VALUES(
                     'sm-provisional','demo','delivery','ed-provisional',
                     'test','philip_v14','testing','finished',
                     CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,'{}',?,'{}'
                   )""",
                (json.dumps({
                    "estimated_saved_input_tokens": tokens,
                    "estimated_total_avoidance_seconds_range": [
                        low_seconds, low_seconds * 2
                    ],
                }),),
            )

    def test_prepare_ack_and_external_finish_keep_categories_separate(self):
        prepared = self.prepare()
        measurement = prepared["savings"]
        self.assertTrue(measurement["auto_started"])
        before = savings_report("demo")
        self.assertEqual(
            before["selected_period"]["confirmed_delivery_count"], 0
        )
        self.assertEqual(
            before["selected_period"]["hard_measured"]["suppressed_bytes"], 0
        )

        acknowledge_delivery(
            "demo", prepared["delivery_id"], "savings-client"
        )
        finish_measurement("demo", measurement["measurement_id"], {
            "total_input_tokens": 1200,
            "total_output_tokens": 300,
            "task_elapsed_seconds": 42.5,
            "request_count": 2,
            "followup_count": 1,
            "rework_count": 0,
            "tests_passed": True,
            "acceptance_criteria_passed": True,
            "quality_score": 0.95,
            "final_review_findings": 2,
        })
        report = savings_report("demo")
        selected = report["selected_period"]
        self.assertEqual(selected["confirmed_delivery_count"], 1)
        self.assertEqual(
            selected["hard_measured"]["total_input_tokens"], 1200
        )
        self.assertEqual(
            selected["hard_measured"]["total_output_tokens"], 300
        )
        self.assertEqual(selected["hard_measured"]["followup_count"], 1)
        self.assertEqual(selected["hard_measured"]["tests_passed_count"], 1)
        self.assertEqual(
            selected["hard_measured"]["quality_score_average"], 0.95
        )
        self.assertEqual(
            selected["hard_measured"]["final_review_findings"], 2
        )
        self.assertEqual(
            selected["estimated"]["token_estimator"]["version"], "1"
        )
        self.assertFalse(
            selected["estimated"]["actual_ab_time_comparison_used"]
        )
        self.assertIsNone(report["counterfactual"])
        self.assertNotIn("ledger-secret-must-not-appear", str(report))
        with connect() as db:
            ledger = db.execute(
                """SELECT hard_measured_json,estimated_json,provenance_json
                   FROM savings_measurements"""
            ).fetchall()
        encoded_ledger = str([tuple(row) for row in ledger])
        self.assertNotIn("ledger-secret-must-not-appear", encoded_ledger)
        self.assertNotIn(
            "Adapter timeout implementation test verification",
            encoded_ledger,
        )

    def test_single_flight_prepare_is_one_delivery_without_double_count(self):
        first = self.prepare()
        second = self.prepare()
        self.assertEqual(first["delivery_id"], second["delivery_id"])
        self.assertEqual(
            first["savings"]["measurement_id"],
            second["savings"]["measurement_id"],
        )
        acknowledge_delivery("demo", first["delivery_id"], "savings-client")
        hard = savings_report("demo")["selected_period"]["hard_measured"]
        self.assertEqual(
            hard["delivery_reuse"]["prepare_attempt_count"], 2
        )
        self.assertEqual(
            hard["delivery_reuse"]["delivery_cache_hit_count"], 1
        )
        self.assertEqual(
            savings_report("demo")["selected_period"][
                "confirmed_delivery_count"
            ],
            1,
        )

    def test_full_and_reference_are_counted_once_without_negative_savings(self):
        first = self.prepare(force_full=True)
        acknowledge_delivery("demo", first["delivery_id"], "savings-client")
        second = self.prepare()
        acknowledge_delivery("demo", second["delivery_id"], "savings-client")
        hard = savings_report("demo")["selected_period"]["hard_measured"]
        self.assertEqual(
            hard["delivery_reuse"]["full_fragment_count"] > 0, True
        )
        self.assertGreater(
            hard["delivery_reuse"]["reference_fragment_count"], 0
        )
        self.assertGreaterEqual(hard["suppressed_bytes"], 0)
        self.assertGreaterEqual(hard["reduction_rate"], 0)
        self.assertLessEqual(hard["reduction_rate"], 1)

    def test_unacknowledged_and_expired_deliveries_are_not_confirmed(self):
        prepared = self.prepare()
        with connect() as db:
            db.execute(
                """UPDATE evidence_deliveries
                   SET expires_at='2000-01-01T00:00:00Z'
                   WHERE delivery_id=?""",
                (prepared["delivery_id"],),
            )
            db.execute(
                """UPDATE savings_measurements
                   SET expires_at='2000-01-01T00:00:00Z'
                   WHERE delivery_id=?""",
                (prepared["delivery_id"],),
            )
        delivery_status("demo", "savings-client")
        selected = savings_report("demo")["selected_period"]
        self.assertEqual(selected["confirmed_delivery_count"], 0)
        self.assertEqual(selected["states"]["expired"], 1)
        self.assertEqual(
            selected["hard_measured"]["transmitted_bytes"], 0
        )

    def test_receiver_and_task_filters_are_isolated(self):
        for receiver in ("receiver-a", "receiver-b"):
            prepared = self.prepare(receiver)
            acknowledge_delivery("demo", prepared["delivery_id"], receiver)
        filtered = savings_report(
            "demo", receiver_id="receiver-a", task_class="testing"
        )
        self.assertEqual(
            filtered["selected_period"]["confirmed_delivery_count"], 1
        )
        self.assertEqual(filtered["filters"]["receiver"], "receiver-a")
        future = savings_report(
            "demo", since="2100-01-01T00:00:00Z", route="philip_v13"
        )
        self.assertEqual(future["selected_period"]["measurement_count"], 0)
        with self.assertRaisesRegex(ValueError, "since"):
            savings_report(
                "demo",
                since="2100-01-01T00:00:00Z",
                until="2000-01-01T00:00:00Z",
            )

    def test_backfill_uses_only_existing_values_and_preserves_unknown(self):
        snapshot = index("demo", self.repo)["snapshot"]
        build_context_pack(
            "demo", "Adapter timeout", snapshot_id=snapshot
        )
        record_run("demo", "context_followup", 12, {
            "command": "inspect",
        })
        added = backfill_savings("demo")
        self.assertGreaterEqual(added["context_packs"], 1)
        self.assertEqual(
            backfill_savings("demo"),
            {"deliveries": 0, "context_packs": 0, "runs": 0},
        )
        report = savings_report("demo")
        history = report["selected_period"]["hard_measured"][
            "historical_generated"
        ]
        self.assertEqual(history["context_pack_count"], 1)
        self.assertIsNone(history["confirmation"])
        self.assertIsNone(
            report["selected_period"]["hard_measured"][
                "total_input_tokens"
            ]
        )

    def test_counterfactual_requires_actual_baseline_and_target(self):
        digest = "a" * 32
        for route, tokens, elapsed in (
            ("without_tsumu", 4000, 120),
            ("tsumu_v04", 2500, 80),
        ):
            record_experiment("demo", {
                "route": route,
                "task_class": "testing",
                "cold_or_warm": "warm",
                "task_contract_digest": digest,
                "total_input_tokens": tokens,
                "total_output_tokens": 100,
                "elapsed_seconds": elapsed,
            })
        initial = savings_report("demo")["counterfactual"]
        self.assertEqual(initial["comparison_count"], 1)
        record_experiment("demo", {
            "route": "philip_v13",
            "task_class": "testing",
            "cold_or_warm": "warm",
            "task_contract_digest": digest,
            "total_input_tokens": 1200,
            "total_output_tokens": 100,
            "elapsed_seconds": 50,
        })
        report = savings_report("demo")
        self.assertEqual(report["counterfactual"]["comparison_count"], 1)
        self.assertEqual(
            report["counterfactual"]["actual_elapsed_seconds_saved"], 70
        )
        self.assertFalse(
            report["counterfactual"]["estimated_values_included"]
        )
        record_investment("demo", {
            "development_hours": 1,
            "development_cost": 1000,
            "currency": "JPY",
            "labor_value_per_hour": 5000,
            "source": "owner_record",
        })
        roi = savings_report("demo")["roi"]
        self.assertEqual(roi["status"], "counterfactual_available")
        self.assertEqual(roi["recovery_rate"], round(70 / 3600, 4))

    def test_roi_is_unknown_until_investment_is_registered(self):
        prepared = self.prepare()
        acknowledge_delivery("demo", prepared["delivery_id"], "savings-client")
        self.assertEqual(savings_report("demo")["roi"]["status"], "unknown")
        record_investment("demo", {
            "development_hours": 100,
            "development_cost": 500000,
            "currency": "JPY",
            "labor_value_per_hour": 5000,
            "source": "owner_record",
        })
        roi = savings_report("demo")["roi"]
        self.assertEqual(roi["status"], "estimated_only")
        self.assertIsNotNone(roi["estimated_recovery_rate_range"])

    def test_old_database_is_upgraded_additively(self):
        index("demo", self.repo)
        with connect() as db:
            snapshot = db.execute(
                """SELECT current_snapshot_id FROM project_state
                   WHERE project='demo'"""
            ).fetchone()["current_snapshot_id"]
            db.execute("DROP TABLE savings_investments")
            db.execute("DROP TABLE savings_measurements")
        with connect() as db:
            retained = db.execute(
                """SELECT current_snapshot_id FROM project_state
                   WHERE project='demo'"""
            ).fetchone()["current_snapshot_id"]
            tables = {
                row["name"] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        self.assertEqual(snapshot, retained)
        self.assertIn("savings_measurements", tables)
        self.assertIn("savings_investments", tables)

    def test_api_exposes_report_but_not_finish_or_investment(self):
        prepared = self.prepare()
        acknowledge_delivery("demo", prepared["delivery_id"], "savings-client")
        status, report = run_command([
            "savings", "report", "--project", "demo", "--summary",
        ])
        self.assertEqual(status, 200)
        self.assertIn("summary", report["data"])
        self.assertNotIn("selected_period", report["data"])
        status, _ = run_command([
            "savings", "finish", prepared["savings"]["measurement_id"],
            "--project", "demo",
        ])
        self.assertEqual(status, 403)

    def test_cross_project_verified_savings_unlocks_only_both_targets(self):
        second = Path(self.temp.name) / "repo-two"
        second.mkdir()
        add_project("demo-two", second)
        configure_cycle(
            version="1.4.0",
            codename="Thoth",
            development_tokens=500,
            development_seconds=50,
        )
        for project, digest in (
            ("demo", "b" * 32),
            ("demo-two", "c" * 32),
        ):
            record_experiment(project, {
                "route": "without_tsumu",
                "task_class": "testing",
                "cold_or_warm": "warm",
                "task_contract_digest": digest,
                "total_input_tokens": 1000,
                "total_output_tokens": 200,
                "elapsed_seconds": 100,
                "tests_passed": True,
                "acceptance_criteria_passed": True,
                "quality_score": .9,
            })
            record_experiment(project, {
                "route": "philip_v14",
                "task_class": "testing",
                "cold_or_warm": "warm",
                "task_contract_digest": digest,
                "total_input_tokens": 400,
                "total_output_tokens": 100,
                "elapsed_seconds": 40,
                "tests_passed": True,
                "acceptance_criteria_passed": True,
                "quality_score": .9,
            })
        status = cycle_status(version="1.4.0")
        gate = status["gate"]
        self.assertEqual(gate["verified_savings"]["tokens"], 1400)
        self.assertEqual(gate["verified_savings"]["seconds"], 120)
        self.assertTrue(gate["next_minor_update_recommended"])
        self.assertTrue(gate["policy"]["quality_must_be_verified"])
        report = savings_report(None, summary_only=True)
        self.assertEqual(report["scope"], "all_projects")
        self.assertIn("demo", report["project_breakdown"])

    def test_estimates_or_lower_quality_never_unlock_release_gate(self):
        configure_cycle(
            version="1.4.0",
            codename="Thoth",
            development_tokens=100,
            development_seconds=10,
        )
        prepared = self.prepare()
        acknowledge_delivery("demo", prepared["delivery_id"], "savings-client")
        digest = "d" * 32
        record_experiment("demo", {
            "route": "without_tsumu",
            "task_class": "testing",
            "cold_or_warm": "warm",
            "task_contract_digest": digest,
            "total_input_tokens": 1000,
            "total_output_tokens": 200,
            "elapsed_seconds": 100,
            "tests_passed": True,
            "acceptance_criteria_passed": True,
            "quality_score": .9,
        })
        record_experiment("demo", {
            "route": "philip_v14",
            "task_class": "testing",
            "cold_or_warm": "warm",
            "task_contract_digest": digest,
            "total_input_tokens": 10,
            "total_output_tokens": 10,
            "elapsed_seconds": 1,
            "tests_passed": False,
            "acceptance_criteria_passed": True,
            "quality_score": .5,
        })
        gate = cycle_status(version="1.4.0")["gate"]
        self.assertIsNone(gate["next_minor_update_recommended"])
        self.assertEqual(gate["verified_savings"]["comparison_count"], 0)
        self.assertFalse(gate["policy"]["estimated_values_can_unlock"])

    def test_provisional_recovery_is_visible_but_never_unlocks(self):
        configure_cycle(
            version="1.4.0",
            codename="Thoth",
            development_tokens=500,
            development_seconds=0.05,
        )
        self.add_provisional_measurement()
        gate = cycle_status(version="1.4.0")["gate"]
        self.assertEqual(
            gate["provisional_savings"]["estimated_input_tokens"], 2_000
        )
        self.assertTrue(gate["provisional_twofold_recovery_reached"])
        self.assertEqual(gate["recovery_status"], "forecast_reached")
        self.assertFalse(gate["provisional_savings"]["can_unlock"])
        self.assertIsNone(gate["next_minor_update_recommended"])

    def test_index_reuse_is_informational_not_token_gate_input(self):
        configure_cycle(
            version="1.4.0",
            codename="Thoth",
            development_tokens=500,
            development_seconds=0.05,
        )
        record_run("demo", "index", 1, {
            "snapshot_reused": True,
            "publication_avoided": 1,
            "files_scanned": 10,
            "cache_hits": 10,
            "bytes_reused": 8_000,
        })
        backfill_savings("demo")
        gate = cycle_status(version="1.4.0")["gate"]
        provisional = gate["provisional_savings"]
        self.assertIsNone(provisional["estimated_input_tokens"])
        self.assertEqual(
            provisional["potential_repository_reread_tokens_avoided"],
            2_000,
        )
        self.assertIsNone(gate["provisional_twofold_recovery_reached"])

    def test_report_separates_observed_potential_and_unverified_savings(self):
        prepared = self.prepare()
        acknowledge_delivery("demo", prepared["delivery_id"], "savings-client")
        record_run("demo", "index", 105, {
            "snapshot_reused": True,
            "publication_avoided": 1,
            "files_scanned": 42,
            "cache_hits": 42,
            "bytes_reused": 1_880_000,
        })
        report = savings_report("demo")
        breakdown = report["measurement_breakdown"]
        self.assertEqual(report["schema_version"], "1.1")
        self.assertIn("1.0", report["schema_compatibility"])
        self.assertEqual(
            breakdown["observed"]["measurement_class"], "observed"
        )
        self.assertEqual(
            breakdown["potential"]["measurement_class"], "potential"
        )
        self.assertEqual(
            breakdown["potential"]["baseline"], "full_repository_resend"
        )
        self.assertEqual(
            breakdown["potential"]["potential_repository_reread_tokens_avoided"],
            470_000,
        )
        self.assertFalse(breakdown["potential"]["gate_eligible"])
        self.assertFalse(
            breakdown["verified"]["without_philip_baseline_available"]
        )
        self.assertIsNone(breakdown["verified"]["actual_token_reduction"])
        self.assertIsNone(breakdown["verified"]["actual_time_reduction_seconds"])
        self.assertEqual(
            breakdown["verified"]["actual_reduction_status"], "unverified"
        )
        self.assertFalse(breakdown["verified"]["gate_eligible"])

    def test_verified_class_requires_quality_checked_ab_measurement(self):
        digest = "a" * 32
        for route, tokens, elapsed in (
            ("without_tsumu", 1_000, 100),
            ("philip_v15", 100, 20),
        ):
            record_experiment("demo", {
                "route": route,
                "task_class": "testing",
                "cold_or_warm": "warm",
                "task_contract_digest": digest,
                "total_input_tokens": tokens,
                "total_output_tokens": 0,
                "elapsed_seconds": elapsed,
                "tests_passed": True,
                "acceptance_criteria_passed": True,
                "quality_score": .9,
            })
        verified = savings_report("demo")["measurement_breakdown"]["verified"]
        self.assertTrue(verified["without_philip_baseline_available"])
        self.assertEqual(verified["actual_reduction_status"], "verified")
        self.assertEqual(verified["actual_token_reduction"], 900)
        self.assertEqual(verified["actual_time_reduction_seconds"], 80)
        self.assertTrue(verified["gate_eligible"])

    @patch("local_workbench.savings.sys.platform", "darwin")
    @patch("local_workbench.savings.subprocess.run")
    def test_missing_development_cost_is_reported_in_notification(
        self, run
    ):
        configure_cycle(version="1.4.0", codename="Thoth")
        result = notification_check()
        self.assertEqual(
            result["notification_kind"], "measurement_setup_required"
        )
        self.assertTrue(result["notification_sent"])
        self.assertIsNone(result["next_minor_update_recommended"])
        command = run.call_args.args[0]
        self.assertIn("未登録", command[2])

    @patch("local_workbench.savings.sys.platform", "darwin")
    @patch("local_workbench.savings.subprocess.run")
    def test_provisional_notification_is_not_a_verified_unlock(
        self, run
    ):
        configure_cycle(
            version="1.4.0",
            codename="Thoth",
            development_tokens=500,
            development_seconds=0.05,
        )
        self.add_provisional_measurement()
        result = notification_check()
        self.assertEqual(result["notification_kind"], "provisional_recovery")
        self.assertTrue(result["notification_sent"])
        self.assertIsNone(result["next_minor_update_recommended"])
        command = run.call_args.args[0]
        self.assertIn("推定", command[2])
        self.assertIn("実測確認", command[2])

    @patch("local_workbench.savings.sys.platform", "darwin")
    @patch("local_workbench.savings.subprocess.run")
    def test_notification_repeats_after_24_hours_until_acknowledged(
        self, run
    ):
        configure_cycle(
            version="1.4.0",
            codename="Thoth",
            development_tokens=100,
            development_seconds=10,
        )
        digest = "e" * 32
        for route, input_tokens, output_tokens, elapsed in (
            ("without_tsumu", 1000, 200, 100),
            ("philip_v14", 100, 100, 20),
        ):
            record_experiment("demo", {
                "route": route,
                "task_class": "testing",
                "cold_or_warm": "warm",
                "task_contract_digest": digest,
                "total_input_tokens": input_tokens,
                "total_output_tokens": output_tokens,
                "elapsed_seconds": elapsed,
                "tests_passed": True,
                "acceptance_criteria_passed": True,
                "quality_score": .9,
            })
        first = notification_check()
        second = notification_check()
        self.assertTrue(first["notification_sent"])
        self.assertFalse(second["notification_sent"])
        with connect() as db:
            db.execute(
                """UPDATE improvement_cycles
                   SET notified_at='2000-01-01T00:00:00Z'
                   WHERE version='1.4.0'"""
            )
        repeated = notification_check()
        self.assertTrue(repeated["notification_sent"])
        acknowledge_notification(version="1.4.0")
        acknowledged = notification_check()
        self.assertFalse(acknowledged["notification_sent"])
        self.assertTrue(acknowledged["notification_acknowledged"])
        self.assertEqual(run.call_count, 2)

    def test_reconfiguring_cycle_resets_old_notification_state(self):
        configure_cycle(version="1.4.0", codename="Thoth")
        with connect() as db:
            db.execute(
                """UPDATE improvement_cycles
                   SET notified_at='2000-01-01T00:00:00Z',
                       notification_acknowledged_at='2000-01-01T00:01:00Z'
                   WHERE version='1.4.0'"""
            )
        configured = configure_cycle(
            version="1.4.0",
            codename="Thoth",
            development_tokens=100,
            development_seconds=10,
        )
        self.assertIsNone(configured["cycle"]["notified_at"])
        self.assertIsNone(
            configured["cycle"]["notification_acknowledged_at"]
        )

    def test_notification_check_preserves_explicit_active_older_cycle(self):
        configure_cycle(
            version="1.4.0",
            codename="Thoth",
            development_tokens=100,
            development_seconds=10,
        )

        result = notification_check(notify=False)

        self.assertEqual(result["cycle_id"], "philip-1.4-thoth")
        with connect() as db:
            versions = [
                row["version"] for row in db.execute(
                    "SELECT version FROM improvement_cycles ORDER BY version"
                )
            ]
        self.assertEqual(versions, ["1.4.0"])

    @patch("local_workbench.savings.sys.platform", "darwin")
    @patch(
        "local_workbench.savings.shutil.which",
        return_value="/opt/philip/bin/philip",
    )
    @patch("local_workbench.savings.subprocess.run")
    def test_schedule_is_three_hour_low_load_sql_check(
        self, run, _which
    ):
        run.return_value.returncode = 0
        home = Path(self.temp.name) / "home"
        with patch(
            "local_workbench.savings.Path.home", return_value=home
        ):
            installed = install_notification_schedule(interval_hours=3)
        payload = plistlib.loads(
            Path(installed["plist"]).read_bytes()
        )
        self.assertEqual(payload["StartInterval"], 10_800)
        self.assertEqual(payload["ProcessType"], "Background")
        self.assertTrue(payload["LowPriorityIO"])
        self.assertEqual(payload["ProgramArguments"], [
            "/opt/philip/bin/philip",
            "savings", "notify", "check", "--json",
        ])
        self.assertFalse(installed["repository_scans"])
        self.assertFalse(installed["ai_started"])

    def test_cycle_status_is_read_only_api_but_configuration_is_not(self):
        configure_cycle(version="1.4.0", codename="Thoth")
        status, payload = run_command(["savings", "cycle", "status"])
        self.assertEqual(status, 200)
        self.assertEqual(payload["data"]["cycle"]["codename"], "Thoth")
        status, _ = run_command([
            "savings", "cycle", "configure",
            "--version", "1.4.0", "--codename", "Thoth",
        ])
        self.assertEqual(status, 403)

    def test_release_measurements_reject_negative_or_zero_values(self):
        with self.assertRaisesRegex(ValueError, "greater than zero"):
            configure_cycle(
                version="1.4.0",
                codename="Thoth",
                development_tokens=0,
                development_seconds=10,
            )
        with self.assertRaisesRegex(ValueError, "non-negative"):
            record_experiment("demo", {
                "route": "philip_v14",
                "task_class": "testing",
                "cold_or_warm": "warm",
                "task_contract_digest": "f" * 32,
                "total_input_tokens": -1,
            })
        status, _ = run_command([
            "savings", "investment", "--project", "demo",
            "--data-json", '{"development_hours":10}',
        ])
        self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
