"""Small, deterministic, offline-only stock backtester.

The engine deliberately accepts only a CSV below a registered project root.  It
does not import strategy code, contact a network service, or place orders.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
import os
from datetime import date
from pathlib import Path
from typing import Any

from .store import project

ENGINE_VERSION = "sma-crossover-v1"
MAX_DATASET_BYTES = 100 * 1024 * 1024
MAX_RETURNED_TRADES = 50


def _dataset_path(project_name: str, relative_path: str) -> Path:
    root = Path(project(project_name)["root"]).resolve()
    if Path(relative_path).is_absolute():
        raise ValueError("dataset path must be relative to the registered project")
    unresolved = root / relative_path
    cursor = root
    for part in Path(relative_path).parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError("symlink dataset paths are not allowed")
    candidate = unresolved.resolve()
    if not candidate.is_relative_to(root):
        raise ValueError("dataset escapes the registered project")
    if not candidate.is_file():
        raise ValueError("dataset is not a regular file")
    if candidate.stat().st_size > MAX_DATASET_BYTES:
        raise ValueError(f"dataset exceeds {MAX_DATASET_BYTES} bytes")
    return candidate


def _load_csv(path: Path) -> tuple[list[dict[str, Any]], str]:
    digest = hashlib.sha256()
    raw = bytearray()
    with path.open("rb") as source:
        before = os.fstat(source.fileno())
        while chunk := source.read(1024 * 1024):
            digest.update(chunk)
            raw.extend(chunk)
        after = os.fstat(source.fileno())
    if before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns:
        raise ValueError("dataset changed during read")
    try:
        text = bytes(raw).decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("dataset must be UTF-8 CSV") from exc

    reader = csv.DictReader(text.splitlines())
    if reader.fieldnames is None or not {"date", "close"}.issubset(reader.fieldnames):
        raise ValueError("CSV requires date and close columns")
    bars: list[dict[str, Any]] = []
    seen: set[date] = set()
    previous: date | None = None
    for line, row in enumerate(reader, 2):
        if not row.get("date") or not row.get("close"):
            raise ValueError(f"missing date or close at line {line}")
        try:
            day = date.fromisoformat(row["date"].strip())
            close = float(row["close"])
            volume = float(row["volume"]) if row.get("volume", "").strip() else None
        except (ValueError, TypeError) as exc:
            raise ValueError(f"invalid value at line {line}") from exc
        if not math.isfinite(close) or close <= 0:
            raise ValueError(f"close must be finite and positive at line {line}")
        if volume is not None and (not math.isfinite(volume) or volume < 0):
            raise ValueError(f"volume must be finite and non-negative at line {line}")
        if day in seen:
            raise ValueError(f"duplicate date at line {line}")
        if previous is not None and day <= previous:
            raise ValueError(f"dates must be strictly increasing at line {line}")
        seen.add(day)
        previous = day
        bars.append({"date": day, "close": close, "volume": volume})
    if not bars:
        raise ValueError("dataset contains no rows")
    return bars, digest.hexdigest()


def run_sma_crossover(
    project_name: str,
    dataset: str,
    *,
    short_window: int = 20,
    long_window: int = 50,
    initial_cash: float = 100_000.0,
    fee_rate: float = 0.001,
    slippage_rate: float = 0.0005,
    tax_rate: float = 0.0,
    max_trades: int = MAX_RETURNED_TRADES,
) -> dict[str, Any]:
    """Backtest a long-only SMA crossover, executing each signal next bar."""
    if not (1 <= short_window < long_window):
        raise ValueError("windows must satisfy 1 <= short_window < long_window")
    if initial_cash <= 0 or not math.isfinite(initial_cash):
        raise ValueError("initial_cash must be finite and positive")
    if any(not math.isfinite(x) or x < 0 or x >= 1 for x in (fee_rate, slippage_rate, tax_rate)):
        raise ValueError("fee, slippage and tax rates must be in [0, 1)")
    if not 0 <= max_trades <= MAX_RETURNED_TRADES:
        raise ValueError(f"max_trades must be between 0 and {MAX_RETURNED_TRADES}")

    path = _dataset_path(project_name, dataset)
    bars, dataset_sha = _load_csv(path)
    if len(bars) <= long_window:
        raise ValueError("dataset needs at least long_window + 1 rows for next-bar execution")

    closes = [bar["close"] for bar in bars]
    cash, units, entry_cost = float(initial_cash), 0.0, 0.0
    trades: list[dict[str, Any]] = []
    equity_curve: list[float] = [cash]
    prior_signal = False
    for signal_index in range(long_window - 1, len(bars) - 1):
        short_sma = sum(closes[signal_index - short_window + 1 : signal_index + 1]) / short_window
        long_sma = sum(closes[signal_index - long_window + 1 : signal_index + 1]) / long_window
        signal = short_sma > long_sma
        execution = bars[signal_index + 1]  # no look-ahead: signal is known one bar earlier
        if signal and not prior_signal and units == 0:
            price = execution["close"] * (1 + slippage_rate)
            units = cash / (price * (1 + fee_rate))
            fee = units * price * fee_rate
            entry_cost = units * price + fee
            cash = 0.0
            trades.append({
                "side": "buy", "signal_date": bars[signal_index]["date"].isoformat(),
                "date": execution["date"].isoformat(), "price": round(price, 8),
                "units": round(units, 8), "fee": round(fee, 8),
            })
        elif not signal and prior_signal and units > 0:
            price = execution["close"] * (1 - slippage_rate)
            gross, fee = units * price, units * price * fee_rate
            pretax = gross - fee
            tax = max(0.0, pretax - entry_cost) * tax_rate
            cash = pretax - tax
            trades.append({
                "side": "sell", "signal_date": bars[signal_index]["date"].isoformat(),
                "date": execution["date"].isoformat(), "price": round(price, 8),
                "units": round(units, 8), "fee": round(fee, 8), "tax": round(tax, 8),
            })
            units, entry_cost = 0.0, 0.0
        prior_signal = signal
        equity_curve.append(cash + units * execution["close"])

    final_equity = cash + units * bars[-1]["close"]
    peak, max_drawdown = equity_curve[0], 0.0
    for equity in equity_curve:
        peak = max(peak, equity)
        max_drawdown = max(max_drawdown, (peak - equity) / peak)
    config = {
        "strategy": "sma_crossover", "short_window": short_window, "long_window": long_window,
        "initial_cash": initial_cash, "fee_rate": fee_rate,
        "slippage_rate": slippage_rate, "tax_rate": tax_rate,
        "execution": "next_bar_close", "position": "long_only",
    }
    config_version = hashlib.sha256(
        json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    manifest = {
        "dataset": dataset, "dataset_sha256": dataset_sha,
        "dataset_rows": len(bars), "dataset_start": bars[0]["date"].isoformat(),
        "dataset_end": bars[-1]["date"].isoformat(), "engine_version": ENGINE_VERSION,
        "config_version": config_version, "config": config,
    }
    return {
        "metrics": {
            "initial_cash": round(initial_cash, 2), "final_equity": round(final_equity, 2),
            "total_return": round(final_equity / initial_cash - 1, 8),
            "max_drawdown": round(max_drawdown, 8), "trade_count": len(trades),
        },
        "trades": trades[:max_trades],
        "trades_truncated": len(trades) > max_trades,
        "manifest": manifest,
        "guards": {
            "look_ahead": "signal_executed_next_bar", "external_api": "not_used",
            "live_trading": "not_implemented", "project_read_only": True,
        },
    }
