from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from local_workbench.platform_paths import default_state_home
from local_workbench.store import home


class PlatformPathTests(unittest.TestCase):
    def test_macos_default_preserves_legacy_tsumu_location(self):
        self.assertEqual(
            default_state_home(
                platform="darwin",
                user_home=Path("/Users/demo"),
                environment={},
            ),
            Path("/Users/demo/Library/Application Support/Tsumu"),
        )

    def test_non_macos_default_honors_xdg_state_home(self):
        self.assertEqual(
            default_state_home(
                platform="linux",
                user_home=Path("/home/demo"),
                environment={"XDG_STATE_HOME": "/state"},
            ),
            Path("/state/tsumu"),
        )

    def test_non_macos_default_preserves_legacy_fallback(self):
        self.assertEqual(
            default_state_home(
                platform="linux",
                user_home=Path("/home/demo"),
                environment={},
            ),
            Path("/home/demo/.local/state/tsumu"),
        )

    def test_explicit_workbench_home_still_has_priority(self):
        with tempfile.TemporaryDirectory() as temporary:
            configured = Path(temporary) / "state"
            with patch.dict(
                os.environ,
                {"WORKBENCH_HOME": str(configured)},
                clear=False,
            ):
                self.assertEqual(home(), configured.resolve())


if __name__ == "__main__":
    unittest.main()
