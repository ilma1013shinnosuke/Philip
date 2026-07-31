"""macOS launchd adapter for low-load Philip storage maintenance."""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

LABEL = "com.philip.storage-maintenance"


def _destination(user_home: Path) -> Path:
    return user_home / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def schedule_status(*, user_home: Path | None = None) -> dict[str, Any]:
    destination = _destination(user_home or Path.home())
    if not destination.is_file() or destination.is_symlink():
        return {"installed": False, "label": LABEL}
    try:
        payload = plistlib.loads(destination.read_bytes())
    except (OSError, plistlib.InvalidFileException):
        return {"installed": False, "label": LABEL, "reason": "invalid_plist"}
    if not isinstance(payload, dict):
        return {"installed": False, "label": LABEL, "reason": "invalid_plist"}
    arguments = payload.get("ProgramArguments", [])
    interval = payload.get("StartInterval", 0)
    valid = (
        payload.get("Label") == LABEL
        and isinstance(arguments, list)
        and len(arguments) == 5
        and isinstance(arguments[0], str)
        and arguments[1:] == [
            "storage", "maintain", "--scheduled", "--json"
        ]
        and isinstance(interval, int)
        and not isinstance(interval, bool)
        and 3600 <= interval <= 168 * 3600
    )
    return {
        "installed": bool(valid),
        "label": LABEL,
        "interval_hours": interval // 3600 if isinstance(interval, int) else 0,
        "low_priority_io": bool(payload.get("LowPriorityIO", False)),
        "valid": bool(valid),
    }


def install_schedule(
    *,
    interval_hours: int = 24,
    platform: str | None = None,
    executable: str | None = None,
    user_home: Path | None = None,
    uid: int | None = None,
    runner: Callable[..., Any] = subprocess.run,
    replace: Callable[[Path, Path], None] = os.replace,
) -> dict[str, Any]:
    platform = platform or sys.platform
    if platform != "darwin":
        raise ValueError("storage schedule installation is supported on macOS")
    if not 1 <= int(interval_hours) <= 168:
        raise ValueError("interval_hours must be between 1 and 168")
    executable = executable or shutil.which("philip")
    if executable is None:
        raise ValueError("philip executable is not available on PATH")
    executable_path = Path(executable).expanduser().resolve()
    if not executable_path.is_file():
        raise ValueError("philip executable is unavailable")
    destination = _destination(user_home or Path.home())
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_symlink():
        raise ValueError("storage schedule path must not be a symlink")
    previous = destination.read_bytes() if destination.is_file() else None
    payload = {
        "Label": LABEL,
        "ProgramArguments": [
            str(executable_path),
            "storage", "maintain", "--scheduled", "--json",
        ],
        "RunAtLoad": False,
        "StartInterval": int(interval_hours) * 3600,
        "ProcessType": "Background",
        "LowPriorityIO": True,
        "Nice": 10,
        "StandardOutPath": "/dev/null",
        "StandardErrorPath": "/dev/null",
    }
    temporary = destination.with_suffix(".plist.tmp")
    temporary.write_bytes(plistlib.dumps(payload, sort_keys=True))
    temporary.chmod(0o600)
    replace(temporary, destination)
    domain = f"gui/{uid if uid is not None else os.getuid()}"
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
        timeout=5,
    )
    if loaded.returncode:
        if previous is None:
            destination.unlink(missing_ok=True)
        else:
            restore = destination.with_suffix(".plist.restore")
            restore.write_bytes(previous)
            restore.chmod(0o600)
            replace(restore, destination)
            runner(
                ["launchctl", "bootstrap", domain, str(destination)],
                check=False,
                capture_output=True,
                timeout=5,
            )
        raise OSError("launchd could not load the Philip storage schedule")
    return {
        "installed": True,
        "label": LABEL,
        "interval_hours": int(interval_hours),
        "run_at_load": False,
        "low_priority_io": True,
        "repository_scans": False,
        "ai_started": False,
        "network_used": False,
    }
