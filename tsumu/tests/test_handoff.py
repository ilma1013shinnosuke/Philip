from __future__ import annotations

import unittest

from local_workbench.handoff import build_handoff
from local_workbench.api import run_command
from local_workbench.task_contract import build_task_contract


class HandoffTests(unittest.TestCase):
    def contract(self):
        return build_task_contract(
            "既存moduleを整理",
            alternatives=[],
        )

    def test_small_or_unavailable_input_uses_codex_only(self):
        result = build_handoff(
            self.contract(),
            fact_ids=["fact-2", "fact-1"],
            next_action="局所実装",
            gemini_available=True,
            input_characters=1000,
        )
        self.assertEqual(result["route"], "codex_only")
        self.assertFalse(result["execution_started"])
        self.assertFalse(
            result["content_policy"]["conversation_history_stored"]
        )

    def test_long_input_uses_one_way_gemini_then_codex(self):
        result = build_handoff(
            self.contract(),
            next_action="原典確認後に実装",
            gemini_available=True,
            input_characters=20_000,
        )
        self.assertEqual(result["route"], "gemini_then_codex")
        self.assertEqual(
            [stage["provider"] for stage in result["stages"]],
            ["gemini", "codex"],
        )
        self.assertEqual(result["fallback"], "codex_only")

    def test_same_input_is_deterministic(self):
        arguments = {
            "next_action": "検証",
            "unresolved": ["未確認A"],
            "files": ["src/a.py"],
        }
        self.assertEqual(
            build_handoff(self.contract(), **arguments),
            build_handoff(self.contract(), **arguments),
        )

    def test_read_only_api_builds_handoff_without_execution(self):
        import json

        status, payload = run_command([
            "handoff", "build",
            "--contract-json", json.dumps(self.contract(), ensure_ascii=False),
            "--next-action", "限定検証",
        ])
        self.assertEqual(status, 200)
        self.assertFalse(payload["data"]["execution_started"])


if __name__ == "__main__":
    unittest.main()
