from __future__ import annotations

import unittest
from unittest.mock import patch

from local_workbench.resources import index_worker_plan, resource_snapshot


class ResourcePolicyTests(unittest.TestCase):
    def test_m4_class_ac_headroom_recommends_six_workers(self):
        with patch("os.cpu_count", return_value=10), patch(
            "os.getloadavg", return_value=(2.0, 0.0, 0.0)
        ), patch(
            "local_workbench.resources.subprocess.run"
        ) as run:
            run.return_value.stdout = "Now drawing from 'AC Power'\n80%;"
            report = resource_snapshot()
        self.assertEqual(report["recommended_workers"], 6)
        self.assertEqual(report["reason"], "ac_headroom")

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

    def test_small_index_stays_serial_and_large_index_uses_headroom(self):
        resources = {
            "recommended_workers": 6,
            "reason": "ac_headroom",
            "logical_cpus": 10,
            "load_ratio": 0.2,
            "power_source": "ac",
        }
        small = index_worker_plan(12, 100_000, resources=resources)
        current_scale = index_worker_plan(
            68, 1_000_000, resources=resources
        )
        large = index_worker_plan(200, 100_000_000, resources=resources)
        self.assertEqual((small["mode"], small["workers"]), ("serial", 1))
        self.assertEqual(
            (current_scale["mode"], current_scale["workers"]),
            ("serial", 1),
        )
        self.assertEqual(
            (large["mode"], large["workers"]), ("parallel", 6)
        )

    def test_index_respects_resource_limit_for_large_workload(self):
        plan = index_worker_plan(
            200,
            100_000_000,
            resources={
                "recommended_workers": 1,
                "reason": "low_battery",
                "logical_cpus": 10,
                "load_ratio": 0.1,
                "power_source": "battery",
            },
        )
        self.assertEqual((plan["mode"], plan["workers"]), ("serial", 1))
        self.assertEqual(plan["reason"], "low_battery")


if __name__ == "__main__":
    unittest.main()
