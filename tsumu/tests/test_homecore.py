from __future__ import annotations

import unittest
from unittest.mock import patch

from local_workbench.plugins import homecore_adapters, homecore_health


def indexed(path: str, symbols: list[dict], findings: list[dict] | None = None) -> dict:
    import json

    return {
        "path": path,
        "symbols_json": json.dumps(symbols),
        "findings_json": json.dumps(findings or []),
    }


class HomeCorePluginTests(unittest.TestCase):
    def test_adapter_rules_use_index_metadata_and_keep_compatibility(self):
        data = [
            indexed("adapters/aircon_adapter.py", [
                {"name": "AirconAdapter", "line": 3},
                {"name": "read_with_timeout", "line": 10},
                {"name": "retry_with_backoff", "line": 20},
                {"name": "validate_quality", "line": 30},
                {"name": "confirm_result", "line": 40},
            ]),
        ]
        with patch("local_workbench.plugins.rows", return_value=data):
            result = homecore_adapters("home")

        self.assertTrue(result["read_only"])
        self.assertEqual(result["analysis_source"], "index_metadata_only")
        adapter = result["adapters"][0]
        self.assertEqual(adapter["unverified"], ["missingness"])
        self.assertEqual(adapter["rules"]["timeout"]["evidence"][0], {
            "path": "adapters/aircon_adapter.py", "line": 10,
        })

    def test_health_reports_layers_boundary_and_loop_signal(self):
        data = [
            indexed("collection/device.py", [{"name": "SensorReader", "line": 2}]),
            indexed("storage/history.py", [{"name": "HistoryRepository", "line": 4}]),
            indexed("decision/policy.py", [{"name": "ComfortPolicy", "line": 7}]),
            indexed("execution/control.py", [
                {"name": "SensorReader", "line": 5},
                {"name": "CommandExecutor", "line": 12},
                {"name": "control_loop", "line": 20},
            ], [{"kind": "unsafe_exception", "line": 29}]),
        ]
        with patch("local_workbench.plugins.rows", return_value=data):
            result = homecore_health("home")

        self.assertEqual(result["four_layers"], {
            "collection": True, "storage": True, "decision": True, "execution": True,
        })
        self.assertFalse(result["reader_executor_separated"])
        self.assertEqual(result["boundary_violations"][0]["path"], "execution/control.py")
        self.assertEqual(result["operation_loop_risks"][0]["line"], 29)
        self.assertEqual(result["checks"]["device_or_network_mutation"], "not_performed")

    def test_clean_separation_has_no_findings(self):
        data = [
            indexed("readers/sensor.py", [{"name": "SensorReader", "line": 1}]),
            indexed("executors/switch.py", [{"name": "SwitchExecutor", "line": 1}]),
        ]
        with patch("local_workbench.plugins.rows", return_value=data):
            result = homecore_health("home")
        self.assertTrue(result["reader_executor_separated"])
        self.assertEqual(result["boundary_violations"], [])
        self.assertEqual(result["operation_loop_risks"], [])


if __name__ == "__main__":
    unittest.main()
