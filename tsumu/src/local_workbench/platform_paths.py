"""Platform-specific state paths with legacy locations kept explicit."""
from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path

LEGACY_MACOS_STATE_DIRECTORY = "Tsumu"
LEGACY_XDG_STATE_DIRECTORY = "tsumu"


def default_state_home(
    *,
    platform: str | None = None,
    user_home: Path | None = None,
    environment: Mapping[str, str] | None = None,
) -> Path:
    """Return the established state location without creating it."""
    selected_platform = sys.platform if platform is None else platform
    selected_home = Path.home() if user_home is None else Path(user_home)
    selected_environment = os.environ if environment is None else environment
    if selected_platform == "darwin":
        return (
            selected_home
            / "Library"
            / "Application Support"
            / LEGACY_MACOS_STATE_DIRECTORY
        )
    state_root = Path(
        selected_environment.get(
            "XDG_STATE_HOME", str(selected_home / ".local" / "state")
        )
    )
    return state_root / LEGACY_XDG_STATE_DIRECTORY
