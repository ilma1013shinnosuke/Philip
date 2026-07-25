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
    elif load_ratio >= 1.25:
        recommended = 1
        reason = "high_system_load"
    elif load_ratio >= 0.75:
        recommended = min(2, logical_cpus)
        reason = "moderate_system_load"
    else:
        recommended = min(4, logical_cpus)
        reason = "normal"
    return {
        "logical_cpus": logical_cpus, "load_1m": load_1m,
        "load_ratio": round(load_ratio, 3), "power_source": power_source,
        "battery_percent": battery_percent,
        "temperature": {"status": "unavailable_without_privileged_sensor"},
        "recommended_workers": max(1, recommended), "reason": reason,
    }
