from __future__ import annotations

import unittest
from unittest.mock import patch

from local_workbench.resources import resource_snapshot


class ResourcePolicyTests(unittest.TestCase):
    def test_high_load_reduces_workers(self):
        with patch("os.cpu_count", return_value=4), patch(
            "os.getloadavg", return_value=(8.0, 0.0, 0.0)
        ), patch(
            "local_workbench.resources.subprocess.run"
        ) as run:
            run.return_value.stdout = "Now drawing from 'AC Power'\n"
            report = resource_snapshot()
        self.assertEqual(report["recommended_workers"], 1)
        self.assertEqual(report["reason"], "high_system_load")


if __name__ == "__main__":
    unittest.main()
