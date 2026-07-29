"""macOS notification and launchd adapter for the savings gate."""
from __future__ import annotations

import os
import plistlib
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

Runner = Callable[..., Any]


def send_notification(
    message: str,
    title: str,
    *,
    platform: str,
    runner: Runner,
) -> tuple[bool, str | None]:
    if platform != "darwin":
        return False, "macos_notification_unavailable"
    try:
        runner(
            [
                "osascript", "-e",
                f'display notification "{message}" with title "{title}"',
            ],
            check=True,
            capture_output=True,
            timeout=5,
        )
        return True, None
    except (OSError, subprocess.SubprocessError) as exc:
        return False, type(exc).__name__


def install_schedule(
    *,
    interval_hours: int,
    platform: str,
    executable: str | None,
    user_home: Path,
    uid: int,
    runner: Runner,
    replace: Callable[[Path, Path], None] = os.replace,
) -> dict[str, Any]:
    if platform != "darwin":
        raise ValueError("notification schedule is supported on macOS")
    if not 1 <= int(interval_hours) <= 24:
        raise ValueError("interval_hours must be between 1 and 24")
    if executable is None:
        raise ValueError("philip executable is not available on PATH")
    launch_agents = user_home / "Library" / "LaunchAgents"
    logs = user_home / "Library" / "Logs" / "Philip"
    launch_agents.mkdir(parents=True, exist_ok=True)
    logs.mkdir(parents=True, exist_ok=True)
    label = "com.philip.savings-gate"
    destination = launch_agents / f"{label}.plist"
    payload = {
        "Label": label,
        "ProgramArguments": [
            executable, "savings", "notify", "check", "--json",
        ],
        "RunAtLoad": True,
        "StartInterval": int(interval_hours) * 3600,
        "ProcessType": "Background",
        "LowPriorityIO": True,
        "StandardOutPath": str(logs / "savings-gate.log"),
        "StandardErrorPath": str(logs / "savings-gate-error.log"),
    }
    temporary = destination.with_suffix(".plist.tmp")
    temporary.write_bytes(plistlib.dumps(payload, sort_keys=True))
    temporary.chmod(0o600)
    replace(temporary, destination)
    domain = f"gui/{uid}"
    runner(
        ["launchctl", "bootout", domain, str(destination)],
        check=False,
        capture_output=True,
        timeout=5,
    )
    loaded = runner(
        ["launchctl", "bootstrap", domain, str(destination)],
        check=False,
        capture_output=True,
        text=True,
        timeout=5,
    )
    if loaded.returncode:
        raise OSError(
            "launchd could not load the Philip savings schedule"
        )
    return {
        "installed": True,
        "label": label,
        "interval_hours": int(interval_hours),
        "run_at_load": True,
        "low_priority_io": True,
        "plist": str(destination),
        "repository_scans": False,
        "ai_started": False,
    }
