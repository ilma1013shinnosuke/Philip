from __future__ import annotations

import os
import re
import subprocess
import sys
from typing import Any


def resource_snapshot() -> dict[str, Any]:
    logical_cpus = os.cpu_count() or 1
    try:
        load_1m = round(os.getloadavg()[0], 3)
    except (AttributeError, OSError):
        load_1m = 0.0
    battery_percent = None
    power_source = "unknown"
    if sys.platform == "darwin":
        try:
            output = subprocess.run(
                ["pmset", "-g", "batt"], capture_output=True, text=True, timeout=2
            ).stdout
            match = re.search(r"(\d+)%", output)
            battery_percent = int(match.group(1)) if match else None
            power_source = "battery" if "Battery Power" in output else "ac"
        except (OSError, subprocess.TimeoutExpired):
            pass
    load_ratio = load_1m / logical_cpus
    if power_source == "battery" and battery_percent is not None and battery_percent <= 20:
        recommended = 1
        reason = "low_battery"
    elif load_ratio >= 1.0:
        recommended = 1
        reason = "high_system_load"
    elif load_ratio >= 0.65:
        recommended = min(2, logical_cpus)
        reason = "moderate_system_load"
    elif power_source == "battery":
        recommended = min(3, logical_cpus)
        reason = "battery_reserve"
    else:
        recommended = min(6, max(1, logical_cpus - 2))
        reason = "ac_headroom"
    return {
        "logical_cpus": logical_cpus, "load_1m": load_1m,
        "load_ratio": round(load_ratio, 3), "power_source": power_source,
        "battery_percent": battery_percent,
        "temperature": {"status": "unavailable_without_privileged_sensor"},
        "recommended_workers": max(1, recommended), "reason": reason,
    }


def index_worker_plan(
    changed_files: int,
    changed_bytes: int,
    *,
    resources: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Choose index concurrency only when the workload can repay its overhead."""
    file_count = max(0, int(changed_files))
    byte_count = max(0, int(changed_bytes))
    snapshot = resource_snapshot() if resources is None else dict(resources)
    available = max(1, min(6, int(snapshot.get("recommended_workers", 1))))
    average_bytes = byte_count // file_count if file_count else 0
    if file_count == 0:
        workers, reason = 1, "no_changed_files"
    elif (
        byte_count < 64 * 1024 * 1024
        or average_bytes < 256 * 1024
    ):
        workers, reason = 1, "parallel_overhead_not_repaid"
    elif available == 1:
        workers, reason = 1, str(snapshot.get("reason", "resource_limited"))
    else:
        workers, reason = min(available, file_count), "parallel_workload"
    return {
        "workers": workers,
        "mode": "parallel" if workers > 1 else "serial",
        "reason": reason,
        "changed_files": file_count,
        "changed_bytes": byte_count,
        "average_changed_bytes": average_bytes,
        "resource_reason": snapshot.get("reason", "unknown"),
        "logical_cpus": snapshot.get("logical_cpus"),
        "load_ratio": snapshot.get("load_ratio"),
        "power_source": snapshot.get("power_source", "unknown"),
    }
