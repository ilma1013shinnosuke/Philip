from __future__ import annotations

import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.api import run_command
from local_workbench.evidence import (
    build_proof_bundle, compile_facts, expand_evidence, get_evidence,
    get_proof_bundle, local_answer, proof_delta, proof_handoff, task_capsule,
)
from local_workbench.delta import structural_delta, verification_delta
from local_workbench.indexer import index
from local_workbench.store import add_project
from local_workbench.store import connect


class EvidenceCompilerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.repo = root / "repo"
        (self.repo / "docs").mkdir(parents=True)
        (self.repo / "src").mkdir()
        (self.repo / "tests").mkdir()
        (self.repo / "docs" / "DESIGN.md").write_text(
            "# Adapter timeout contract\nTimeout must be checked.\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "adapter.py").write_text(
            "def execute_with_timeout():\n    return 'checked'\n",
            encoding="utf-8",
        )
        (self.repo / "tests" / "test_adapter.py").write_text(
            "def test_execute_with_timeout():\n    assert True\n",
            encoding="utf-8",
        )
        self.env = patch.dict(os.environ, {"WORKBENCH_HOME": str(root / "state")})
        self.env.start()
        add_project("demo", self.repo)
        self.snapshot = index("demo", self.repo)["snapshot"]

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def test_fact_graph_is_rebuildable_and_protected_free(self):
        first = compile_facts("demo", self.snapshot)
        second = compile_facts("demo", self.snapshot)
        self.assertEqual(first, second)
        self.assertTrue(first["rebuildable"])
        self.assertFalse(first["protected_content_indexed"])
        self.assertGreater(first["fact_count"], 0)

    def test_proof_has_contract_coverage_and_counter_search(self):
        proof = build_proof_bundle(
            "demo", "Adapter timeout設計をテストで検証",
            criteria=["契約、実装、テストを確認"],
            snapshot_id=self.snapshot,
        )
        self.assertIn(proof["evidence_coverage"], {
            "sufficient", "partial", "insufficient",
        })
        self.assertTrue(proof["counter_evidence_checked"])
        self.assertIn("contract", proof["coverage_matrix"])
        self.assertIn("implementation", proof["coverage_matrix"])
        self.assertIn("test", proof["coverage_matrix"])
        self.assertLessEqual(len(proof["facts"]), 20)
        self.assertFalse(
            proof["evidence_coverage"] == "sufficient"
            and proof["unresolved"]
        )

    def test_required_classes_are_reserved_within_hard_fact_limit(self):
        proof = build_proof_bundle(
            "demo", "Adapter timeout design implementation test",
            criteria=["contract implementation test counter evidence"],
            snapshot_id=self.snapshot, max_facts=4,
        )
        self.assertLessEqual(len(proof["facts"]), 4)
        self.assertEqual(proof["coverage_matrix"]["contract"], "complete")
        self.assertEqual(proof["coverage_matrix"]["implementation"], "complete")
        self.assertEqual(proof["coverage_matrix"]["test"], "complete")

    def test_high_risk_proof_requires_review_even_with_full_coverage(self):
        proof = build_proof_bundle(
            "demo", "security design contract implementation test",
            snapshot_id=self.snapshot, max_facts=7,
        )
        self.assertTrue(proof["compression_relaxed"])
        self.assertTrue(proof["quality_gate"]["frontier_review_required"])
        self.assertIn(
            "secret_or_security", proof["quality_gate"]["risk_reasons"]
        )

    def test_family_investment_design_feedback_is_not_false_sufficient(self):
        task = (
            "家族の老後資金向けNISA候補について、全世界株式と8資産バランス型の"
            "確定同点を、商品役割・下落耐性・継続可能性の判断基準へ分解して"
            "設計する。"
        )
        proof = build_proof_bundle(
            "demo", task,
            criteria=[
                "必要な設計文書・評価実装・テスト・反証候補が特定されること"
            ],
            snapshot_id=self.snapshot,
        )
        self.assertNotEqual(proof["evidence_coverage"], "sufficient")
        self.assertTrue(proof["frontier_review_required"])
        self.assertTrue(proof["compression_relaxed"])
        self.assertEqual(
            proof["decision_readiness"], "frontier_review_required"
        )
        self.assertFalse(proof["quality_gate"]["passed"])
        self.assertIn(
            "architecture_or_boundary", proof["quality_gate"]["risk_reasons"]
        )
        self.assertEqual(proof["fact_budget"]["effective"], 14)
        self.assertTrue(proof["fact_budget"]["auto_expanded"])

    def test_explicit_paths_and_related_test_outrank_distractors(self):
        (self.repo / "docs" / "FAMILY_CREDENTIAL_BROKER.md").write_text(
            "# Family credential broker\nCredentials stay behind the family boundary.\n",
            encoding="utf-8",
        )
        (self.repo / "lib" / "family").mkdir(parents=True)
        (self.repo / "lib" / "family" / "members.ts").write_text(
            "export function familyMembers() { return []; }\n",
            encoding="utf-8",
        )
        (self.repo / "tests" / "members.test.ts").write_text(
            "import { familyMembers } from '../lib/family/members';\n"
            "test('family boundary', () => { familyMembers(); });\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "edinet.py").write_text(
            "def credential_review(): return 'market'\n",
            encoding="utf-8",
        )
        (self.repo / "src" / "marketspeed.py").write_text(
            "def family_test(): return 'market'\n",
            encoding="utf-8",
        )
        snapshot = index("demo", self.repo)["snapshot"]
        proof = build_proof_bundle(
            "demo",
            "FAMILY_CREDENTIAL_BROKER.md と lib/family/members.ts と"
            "関連テストを確認してセキュリティ設計を検証",
            snapshot_id=snapshot,
        )
        requested = {
            item["requested"]: item for item in proof["requested_files"]
        }
        self.assertEqual(
            requested["FAMILY_CREDENTIAL_BROKER.md"]["status"], "selected"
        )
        self.assertEqual(
            requested["lib/family/members.ts"]["status"], "selected"
        )
        self.assertEqual(proof["coverage_matrix"]["test"], "complete")
        self.assertEqual(
            proof["impact_scope"]["source_paths"],
            ["lib/family/members.ts"],
        )
        paths = {
            get_evidence(
                "demo", fact["fact_id"], snapshot, max_bytes=256
            )["path"]
            for fact in proof["facts"]
        }
        self.assertIn("docs/FAMILY_CREDENTIAL_BROKER.md", paths)
        self.assertIn("lib/family/members.ts", paths)
        self.assertIn("tests/members.test.ts", paths)

    def test_changed_files_drive_plutus_review_and_prevent_false_sufficient(self):
        distractor = self.repo / "examples" / "d1" / "app" / "api" / "notes"
        distractor.mkdir(parents=True)
        (distractor / "route.ts").write_text(
            "export function saveFamilyAssetToIndexedDB() { return 'note'; }\n",
            encoding="utf-8",
        )
        index("demo", self.repo)

        changed_content = {
            "app/family-balance-sheet-editor.tsx":
                "export function FamilyBalanceSheetEditor() { return null; }\n",
            "lib/assets/device-store.ts":
                "export function saveAssetToIndexedDB() { return true; }\n",
            "lib/assets/family-balance-sheet.ts":
                "export function calculateFamilyBalanceSheet() { return 0; }\n",
            "lib/device-database.ts":
                "export function appendDeviceRecord() { return true; }\n",
            "lib/family-backup.ts":
                "export function restoreFamilyBackup() { return true; }\n",
            "tests/family-assets.test.mjs":
                "test('family assets', () => {});\n",
            "tests/prototype.test.mjs":
                "test('prototype compatibility', () => {});\n",
        }
        for relative, content in changed_content.items():
            path = self.repo / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        snapshot = index("demo", self.repo)["snapshot"]

        proof = build_proof_bundle(
            "demo",
            "P1-11: 所有者、持分、確認状態をIndexedDBへ追記保存し、"
            "家族集計とバックアップから再現できること。",
            criteria=[
                "変更ファイルと関連testを選択し、DB migration、"
                "追記不変条件、バックアップ互換をレビューする"
            ],
            snapshot_id=snapshot,
        )

        changed = {
            item["requested"]: item["status"]
            for item in proof["changed_files"]
        }
        self.assertEqual(changed, {
            relative: "selected" for relative in changed_content
        })
        self.assertEqual(proof["coverage_matrix"]["changed_paths"], "complete")
        self.assertNotEqual(proof["evidence_coverage"], "sufficient")
        self.assertTrue(proof["frontier_review_required"])
        self.assertIn(
            "database_change", proof["quality_gate"]["risk_reasons"]
        )
        self.assertGreaterEqual(
            proof["fact_budget"]["effective"], len(changed_content)
        )
        self.assertNotIn(
            "examples/d1/app/api/notes/route.ts",
            proof["impact_scope"]["source_paths"],
        )
        self.assertIn(
            "app/family-balance-sheet-editor.tsx",
            proof["impact_scope"]["source_paths"],
        )

    def test_missing_explicit_path_and_related_test_are_not_complete(self):
        (self.repo / "src" / "members.ts").write_text(
            "export const members = [];\n", encoding="utf-8"
        )
        snapshot = index("demo", self.repo)["snapshot"]
        proof = build_proof_bundle(
            "demo",
            "docs/MISSING_POLICY.md と src/members.ts の関連テストを検証",
            snapshot_id=snapshot,
        )
        self.assertEqual(proof["coverage_matrix"]["contract"], "missing")
        self.assertEqual(proof["coverage_matrix"]["test"], "missing")
        self.assertEqual(proof["coverage_matrix"]["explicit_paths"], "missing")
        self.assertNotEqual(proof["evidence_coverage"], "sufficient")
        self.assertTrue(any(
            item["kind"] == "requested_file_not_retrieved"
            for item in proof["unresolved"]
        ))

    def test_high_impact_device_cross_check_requires_frontier_review(self):
        proof = build_proof_bundle(
            "demo",
            "高影響機器の横断検証を行い、関連テストを確認する",
            snapshot_id=self.snapshot,
        )
        self.assertTrue(proof["frontier_review_required"])
        self.assertTrue(proof["compression_relaxed"])
        self.assertIn(
            "high_impact_device_review",
            proof["quality_gate"]["risk_reasons"],
        )

    def test_counter_candidate_has_bounded_redacted_detail(self):
        (self.repo / "docs" / "RISK.md").write_text(
            "# Known mismatch\nAdapter timeout policy mismatch is unresolved.\n",
            encoding="utf-8",
        )
        snapshot = index("demo", self.repo)["snapshot"]
        proof = build_proof_bundle(
            "demo", "Adapter timeout policy design",
            snapshot_id=snapshot,
        )
        self.assertGreaterEqual(proof["counter_evidence_candidate_count"], 1)
        candidate = proof["counter_evidence_candidates"][0]
        self.assertIn("fact_id", candidate)
        self.assertIn("reason", candidate)
        self.assertLessEqual(len(candidate["excerpt"]), 240)

    def test_unrelated_counter_candidate_is_suppressed(self):
        (self.repo / "src" / "unrelated.py").write_text(
            "def parse():\n"
            "    # unrelated exception mismatch\n"
            "    return None\n",
            encoding="utf-8",
        )
        snapshot = index("demo", self.repo)["snapshot"]
        proof = build_proof_bundle(
            "demo", "Adapter timeout policy design",
            snapshot_id=snapshot,
        )
        self.assertNotIn(
            "src/unrelated.py",
            [item["path"] for item in proof["counter_evidence_candidates"]],
        )

    def test_evidence_id_resolves_and_becomes_stale(self):
        proof = build_proof_bundle(
            "demo", "execute_with_timeout", snapshot_id=self.snapshot
        )
        fact = proof["facts"][0]
        detail = get_evidence("demo", fact["fact_id"], self.snapshot)
        self.assertEqual(detail["fact_id"], fact["fact_id"])
        self.assertFalse(detail["stale_snapshot"])
        (self.repo / detail["path"]).write_text("changed = True\n", encoding="utf-8")
        stale = get_evidence("demo", fact["fact_id"], self.snapshot)
        self.assertTrue(stale["stale_snapshot"])

    def test_api_identity_and_read_only_proof(self):
        status, response = run_command([
            "proof", "build", "--project", "demo",
            "--task", "Adapter timeout",
            "--snapshot", str(self.snapshot),
        ])
        self.assertEqual(status, 200)
        self.assertEqual(response["product"]["name"], "Philip")
        self.assertEqual(response["product"]["former_name"], "Tsumu")
        self.assertIn("proof_bundle_id", response["data"])

    def test_capsule_is_compact_and_local_gate_is_conservative(self):
        proof = build_proof_bundle(
            "demo", "execute_with_timeoutはどこで定義",
            snapshot_id=self.snapshot,
        )
        capsule = task_capsule("demo", proof["proof_bundle_id"])
        self.assertNotIn("facts", capsule)
        self.assertEqual(
            capsule["fact_ids"],
            [item["fact_id"] for item in proof["facts"]],
        )
        design = local_answer(
            "demo", "新しい層境界を設計して", snapshot_id=self.snapshot
        )
        self.assertFalse(design["completed_locally"])
        self.assertEqual(design["reason"], "reasoning_required")

    def test_structural_and_verification_delta(self):
        (self.repo / "src" / "adapter.py").write_text(
            "def execute_with_timeout(value):\n    return value\n",
            encoding="utf-8",
        )
        changed = index("demo", self.repo)["snapshot"]
        delta = structural_delta("demo", self.snapshot, changed)
        self.assertEqual(delta["changed_file_count"], 1)
        self.assertEqual(
            delta["changed_files"][0]["change"], "content_changed"
        )
        verification = verification_delta("demo")
        self.assertEqual(verification["status"], "unknown")

    def test_old_proof_policy_requires_rebuild(self):
        proof = build_proof_bundle(
            "demo", "execute_with_timeout", snapshot_id=self.snapshot
        )
        with connect() as db:
            row = db.execute(
                "SELECT payload_json FROM proof_bundles WHERE proof_bundle_id=?",
                (proof["proof_bundle_id"],),
            ).fetchone()
            payload = json.loads(row["payload_json"])
            payload.pop("proof_policy_version")
            db.execute(
                "UPDATE proof_bundles SET payload_json=? WHERE proof_bundle_id=?",
                (json.dumps(payload), proof["proof_bundle_id"]),
            )
        old = task_capsule("demo", proof["proof_bundle_id"])
        self.assertEqual(old["evidence_coverage"], "partial")
        self.assertEqual(old["next_action"], "expand_missing_evidence")
        rebuilt = get_proof_bundle("demo", proof["proof_bundle_id"])
        self.assertTrue(
            rebuilt["quality_gate"]["frontier_review_required"]
        )
        self.assertTrue(all(
            claim["status"] == "unresolved"
            for claim in rebuilt["claims"]
        ))

    def test_identical_proof_delta_suppresses_all_evidence(self):
        proof = build_proof_bundle(
            "demo", "execute_with_timeout", snapshot_id=self.snapshot
        )
        delta = proof_delta(
            "demo", proof["proof_bundle_id"], proof["proof_bundle_id"]
        )
        self.assertEqual(delta["delivery_mode"], "delta")
        self.assertEqual(delta["added_facts"], [])
        self.assertEqual(delta["updated_facts"], [])
        self.assertEqual(delta["removed_fact_ids"], [])
        self.assertEqual(delta["quality_changes"], {})
        self.assertEqual(delta["unchanged_fact_count"], len(proof["facts"]))
        self.assertGreater(delta["metrics"]["reduction_rate"], 0)
        self.assertEqual(
            delta["metrics"]["transmitted_bytes"],
            len(json.dumps(
                {
                    key: value for key, value in delta.items()
                    if key != "metrics"
                },
                ensure_ascii=False, separators=(",", ":"),
            ).encode("utf-8")),
        )

    def test_changed_fact_is_never_suppressed(self):
        base = build_proof_bundle(
            "demo", "execute_with_timeout", snapshot_id=self.snapshot
        )
        (self.repo / "src" / "adapter.py").write_text(
            "def execute_with_timeout():\n    return 'changed safely'\n",
            encoding="utf-8",
        )
        changed_snapshot = index("demo", self.repo)["snapshot"]
        current = build_proof_bundle(
            "demo", "execute_with_timeout", snapshot_id=changed_snapshot
        )
        delta = proof_delta(
            "demo", current["proof_bundle_id"], base["proof_bundle_id"]
        )
        changed_ids = {
            item["fact_id"] for item in delta["added_facts"]
        } | {
            item["fact_id"] for item in delta["updated_facts"]
        }
        self.assertTrue(changed_ids)
        self.assertFalse(changed_ids & {
            item["base_fact_id"]
            for item in delta["updated_facts"]
        })

    def test_incompatible_delta_falls_back_to_full_bundle(self):
        base = build_proof_bundle(
            "demo", "execute_with_timeout", snapshot_id=self.snapshot
        )
        other = build_proof_bundle(
            "demo", "different task", snapshot_id=self.snapshot
        )
        result = proof_delta(
            "demo", other["proof_bundle_id"], base["proof_bundle_id"]
        )
        self.assertEqual(result["delivery_mode"], "full")
        self.assertIn("task_contract_changed", result["fallback_reasons"])
        self.assertEqual(
            result["bundle"]["proof_bundle_id"], other["proof_bundle_id"]
        )

    def test_unavailable_base_falls_back_to_full_bundle(self):
        proof = build_proof_bundle(
            "demo", "execute_with_timeout", snapshot_id=self.snapshot
        )
        result = proof_delta(
            "demo", proof["proof_bundle_id"], "pb-" + ("0" * 24)
        )
        self.assertEqual(result["delivery_mode"], "full")
        self.assertEqual(
            result["fallback_reasons"], ["base_bundle_unavailable"]
        )

    def test_expand_is_bounded_and_handoff_is_self_describing(self):
        proof = build_proof_bundle(
            "demo", "execute_with_timeout", snapshot_id=self.snapshot
        )
        fact_id = proof["facts"][0]["fact_id"]
        summary = expand_evidence(
            "demo", proof["proof_bundle_id"], fact_id, max_bytes=256
        )
        self.assertLessEqual(summary["actual_text_bytes"], 256)
        self.assertEqual(summary["expansion"], "summary")
        handoff = proof_handoff("demo", proof["proof_bundle_id"])
        self.assertIn(proof["proof_bundle_id"], handoff["message"])
        self.assertIn(str(self.snapshot), handoff["message"])
        self.assertIn("Retrieve the bundle before deciding", handoff["message"])

    def test_expand_rejects_fact_from_another_bundle(self):
        first = build_proof_bundle(
            "demo", "execute_with_timeout", snapshot_id=self.snapshot
        )
        second = build_proof_bundle(
            "demo", "DESIGN contract", snapshot_id=self.snapshot
        )
        with self.assertRaisesRegex(ValueError, "does not belong"):
            expand_evidence(
                "demo", second["proof_bundle_id"],
                first["facts"][0]["fact_id"],
            )

    def test_expand_never_returns_secret_value(self):
        secret_value = "supersecretvalue123456"
        (self.repo / "src" / "adapter.py").write_text(
            "def execute_with_timeout():\n"
            f"    token = '{secret_value}'\n"
            "    return token\n",
            encoding="utf-8",
        )
        snapshot = index("demo", self.repo)["snapshot"]
        proof = build_proof_bundle(
            "demo", "execute_with_timeout", snapshot_id=snapshot
        )
        expanded = expand_evidence(
            "demo", proof["proof_bundle_id"], proof["facts"][0]["fact_id"],
            detail=True,
        )
        self.assertNotIn(secret_value, expanded["fact"]["text"])
        self.assertIn("[REDACTED:", expanded["fact"]["text"])

    def test_api_exposes_read_only_expand_and_handoff(self):
        proof = build_proof_bundle(
            "demo", "execute_with_timeout", snapshot_id=self.snapshot
        )
        fact_id = proof["facts"][0]["fact_id"]
        status, response = run_command([
            "proof", "expand", proof["proof_bundle_id"],
            "--project", "demo", "--fact", fact_id,
        ])
        self.assertEqual(status, 200)
        self.assertEqual(response["data"]["expansion"], "summary")
        status, response = run_command([
            "proof", "handoff", proof["proof_bundle_id"],
            "--project", "demo",
        ])
        self.assertEqual(status, 200)
        self.assertIn("message", response["data"])

    def test_cli_build_accepts_base_bundle_and_returns_delta(self):
        proof = build_proof_bundle(
            "demo", "execute_with_timeout", snapshot_id=self.snapshot
        )
        status, response = run_command([
            "proof", "build", "--project", "demo",
            "--task", "execute_with_timeout",
            "--snapshot", str(self.snapshot),
            "--base-bundle-id", proof["proof_bundle_id"],
        ])
        self.assertEqual(status, 200)
        self.assertEqual(response["data"]["delivery_mode"], "delta")
        self.assertEqual(response["data"]["unchanged_fact_count"], len(proof["facts"]))


if __name__ == "__main__":
    unittest.main()
