from __future__ import annotations

import unittest

from local_workbench.savings import (
    backfill_all_savings as ledger_backfill_all,
    backfill_savings as ledger_backfill,
)
from local_workbench.savings_backfill import (
    backfill_all_savings,
    backfill_savings,
)


class SavingsBackfillBoundaryTests(unittest.TestCase):
    def test_public_ledger_uses_backfill_module(self):
        self.assertIs(ledger_backfill, backfill_savings)
        self.assertIs(ledger_backfill_all, backfill_all_savings)


if __name__ == "__main__":
    unittest.main()
