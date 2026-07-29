from __future__ import annotations

import unittest
from datetime import datetime, timezone

from local_workbench.savings import (
    _digest as ledger_digest,
    _nonnegative_int as ledger_nonnegative_int,
)
from local_workbench.savings_primitives import (
    _digest,
    _iso,
    _json,
    _nonnegative_float,
    _nonnegative_int,
    _parse_time,
)


class SavingsPrimitiveTests(unittest.TestCase):
    def test_digest_is_stable_and_reexported_by_ledger(self):
        self.assertEqual(_digest("project", 1), ledger_digest("project", 1))
        self.assertEqual(_digest("project", 1), _digest("project", 1))

    def test_time_normalization_remains_utc(self):
        parsed = _parse_time("2026-07-29 12:00:00+09:00")
        self.assertEqual(_iso(parsed), "2026-07-29T03:00:00Z")
        self.assertEqual(
            _iso(datetime(2026, 7, 29, tzinfo=timezone.utc)),
            "2026-07-29T00:00:00Z",
        )

    def test_json_and_nonnegative_values_keep_legacy_semantics(self):
        self.assertEqual(_json('{"value":1}'), {"value": 1})
        self.assertEqual(_json("[]"), {})
        self.assertIsNone(_nonnegative_int(True))
        self.assertEqual(_nonnegative_int(-4), 0)
        self.assertEqual(ledger_nonnegative_int(-4), 0)
        self.assertIsNone(_nonnegative_float(float("inf")))
        self.assertEqual(_nonnegative_float("-1.5"), 0.0)


if __name__ == "__main__":
    unittest.main()
