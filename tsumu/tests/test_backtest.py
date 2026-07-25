from __future__ import annotations

import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.backtest import run_sma_crossover
from local_workbench.store import add_project


class BacktestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.env = patch.dict(os.environ, {"WORKBENCH_HOME": str(self.base / "state")})
        self.env.start()
        add_project("stocks", self.repo)

    def tearDown(self):
        self.env.stop()
        self.temp.cleanup()

    def write_rows(self, rows):
        path = self.repo / "prices.csv"
        with path.open("w", newline="", encoding="utf-8") as target:
            writer = csv.DictWriter(target, fieldnames=["date", "close", "volume"])
            writer.writeheader()
            writer.writerows(rows)

    def test_reproducible_next_bar_backtest(self):
        prices = [10, 10, 10, 11, 12, 13, 12, 11, 10, 11, 12]
        self.write_rows([
            {"date": f"2026-01-{index:02d}", "close": value, "volume": 100}
            for index, value in enumerate(prices, 1)
        ])
        result = run_sma_crossover(
            "stocks", "prices.csv", short_window=2, long_window=3,
            fee_rate=0.01, slippage_rate=0.01, tax_rate=0.2,
        )
        self.assertEqual(result["trades"][0]["signal_date"], "2026-01-04")
        self.assertEqual(result["trades"][0]["date"], "2026-01-05")
        self.assertGreaterEqual(result["metrics"]["trade_count"], 2)
        self.assertEqual(result["manifest"]["dataset_rows"], len(prices))
        self.assertEqual(len(result["manifest"]["dataset_sha256"]), 64)
        self.assertEqual(len(result["manifest"]["config_version"]), 64)
        self.assertEqual(result, run_sma_crossover(
            "stocks", "prices.csv", short_window=2, long_window=3,
            fee_rate=0.01, slippage_rate=0.01, tax_rate=0.2,
        ))

    def test_rejects_missing_duplicate_and_unsorted_rows(self):
        cases = [
            [{"date": "2026-01-01", "close": "", "volume": 1}],
            [
                {"date": "2026-01-01", "close": 10, "volume": 1},
                {"date": "2026-01-01", "close": 11, "volume": 1},
            ],
            [
                {"date": "2026-01-02", "close": 10, "volume": 1},
                {"date": "2026-01-01", "close": 11, "volume": 1},
            ],
        ]
        for rows in cases:
            with self.subTest(rows=rows):
                self.write_rows(rows)
                with self.assertRaises(ValueError):
                    run_sma_crossover("stocks", "prices.csv", short_window=1, long_window=2)

    def test_dataset_cannot_escape_project(self):
        outside = self.base / "outside.csv"
        outside.write_text("date,close\n2026-01-01,1\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "escapes"):
            run_sma_crossover("stocks", "../outside.csv", short_window=1, long_window=2)

    def test_trade_output_is_bounded(self):
        values = [10, 12, 9, 12, 9, 12, 9, 12, 9, 12]
        self.write_rows([
            {"date": f"2026-02-{index:02d}", "close": value, "volume": ""}
            for index, value in enumerate(values, 1)
        ])
        result = run_sma_crossover(
            "stocks", "prices.csv", short_window=1, long_window=2, max_trades=1
        )
        self.assertEqual(len(result["trades"]), 1)
        self.assertTrue(result["trades_truncated"])


if __name__ == "__main__":
    unittest.main()
