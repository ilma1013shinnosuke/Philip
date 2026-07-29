from __future__ import annotations

import unittest

from local_workbench.savings import classify_task as ledger_classify_task
from local_workbench.task_classification import classify_task


class TaskClassificationTests(unittest.TestCase):
    def test_classification_is_deterministic_and_keeps_priority(self):
        cases = {
            "security review and test": "security",
            "architecture design": "architecture",
            "schema migration": "database",
            "git commit review": "git",
            "external API device check": "external_or_device",
            "pytest build": "testing",
            "コードを修正する": "implementation",
            "原因を調査する": "investigation",
            "短い文書整形": "routine",
        }
        for task, expected in cases.items():
            with self.subTest(task=task):
                self.assertEqual(classify_task(task), expected)
                self.assertEqual(ledger_classify_task(task), expected)
