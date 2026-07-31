#!/usr/bin/env python3
"""Exercise an installed Philip wheel without using the source tree."""

from __future__ import annotations

import argparse
import importlib
import json
import os
import pkgutil
import subprocess
import tempfile
from pathlib import Path


DUMMY_SECRET = "SMOKE_SECRET_SHOULD_NOT_LEAK"


def _run(executable: Path, arguments: list[str], environment: dict[str, str]) -> str:
    result = subprocess.run(
        [str(executable), *arguments],
        check=True,
        capture_output=True,
        text=True,
        env=environment,
    )
    return result.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--bin-dir",
        type=Path,
        default=Path(os.environ.get("VIRTUAL_ENV", "")) / "bin",
    )
    args = parser.parse_args()

    import local_workbench

    imported = []
    for module in pkgutil.iter_modules(local_workbench.__path__):
        name = f"local_workbench.{module.name}"
        importlib.import_module(name)
        imported.append(name)

    with tempfile.TemporaryDirectory(prefix="philip-wheel-smoke.") as temporary:
        root = Path(temporary)
        repository = root / "repo"
        (repository / "docs").mkdir(parents=True)
        (repository / "src").mkdir()
        (repository / "tests").mkdir()
        (repository / "docs" / "CONTRACT.md").write_text(
            "# Adapter contract\n"
            "Adapter timeout retry quality requires result confirmation.\n",
            encoding="utf-8",
        )
        (repository / "src" / "adapter.py").write_text(
            "def execute_with_timeout():\n"
            "    return {'timeout': 5, 'retry': 2, 'quality': 'confirmed'}\n",
            encoding="utf-8",
        )
        (repository / "tests" / "test_adapter.py").write_text(
            "def test_adapter_contract():\n"
            "    assert True\n",
            encoding="utf-8",
        )
        (repository / ".env").write_text(
            f"SMOKE_TOKEN={DUMMY_SECRET}\n", encoding="utf-8"
        )
        environment = os.environ.copy()
        environment["WORKBENCH_HOME"] = str(root / "state")
        philip = args.bin_dir / "philip"
        tsumu = args.bin_dir / "tsumu"
        outputs = [
            _run(philip, ["--version"], environment),
            _run(tsumu, ["--version"], environment),
            _run(
                philip,
                [
                    "project", "add", str(repository), "--name", "smoke", "--json"
                ],
                environment,
            ),
            _run(
                philip,
                ["project", "status", "--project", "smoke", "--json"],
                environment,
            ),
        ]
        proof = json.loads(_run(
            philip,
            [
                "proof", "build", "--project", "smoke",
                "--task", "Adapter timeout retry quality result confirmation",
                "--json",
            ],
            environment,
        ))
        prepared = json.loads(_run(
            philip,
            [
                "prepare", "--project", "smoke",
                "--task", "Adapter timeout retry quality result confirmation",
                "--receiver", "clean-wheel-smoke", "--profile", "standard",
                "--json",
            ],
            environment,
        ))
        delivery_id = prepared["data"]["delivery_id"]
        acknowledged = json.loads(_run(
            philip,
            [
                "delivery", "acknowledge", delivery_id,
                "--project", "smoke", "--receiver", "clean-wheel-smoke",
                "--json",
            ],
            environment,
        ))
        savings = json.loads(_run(
            philip,
            [
                "savings", "report", "--project", "smoke",
                "--summary", "--json",
            ],
            environment,
        ))
        cycle = json.loads(_run(
            philip,
            ["savings", "cycle", "status", "--json"],
            environment,
        ))
        inventory = json.loads(_run(
            philip,
            ["storage", "inventory", "--json"],
            environment,
        ))
        maintenance = json.loads(_run(
            philip,
            ["storage", "maintain", "--dry-run", "--json"],
            environment,
        ))
        schedule = json.loads(_run(
            philip,
            ["storage", "schedule", "status", "--json"],
            environment,
        ))
        outputs.extend([
            json.dumps(proof, ensure_ascii=False),
            json.dumps(prepared, ensure_ascii=False),
            json.dumps(acknowledged, ensure_ascii=False),
            json.dumps(savings, ensure_ascii=False),
            json.dumps(cycle, ensure_ascii=False),
            json.dumps(inventory, ensure_ascii=False),
            json.dumps(maintenance, ensure_ascii=False),
            json.dumps(schedule, ensure_ascii=False),
            _run(
                tsumu,
                ["project", "status", "--project", "smoke", "--json"],
                environment,
            ),
        ])
        if DUMMY_SECRET in "\n".join(outputs):
            raise RuntimeError("dummy secret leaked from installed wheel")
        print(json.dumps({
            "ok": True,
            "version": local_workbench.__version__,
            "imported_module_count": len(imported),
            "proof_bundle_id": proof["data"]["proof_bundle_id"],
            "delivery_id": delivery_id,
            "delivery_acknowledged": acknowledged["data"]["state"] == "acknowledged",
            "savings_confirmed":
                savings["data"]["summary"]["confirmed_delivery_count"] == 1,
            "cycle_status_available":
                "1.0" in cycle["data"].get("schema_compatibility", []),
            "storage_inventory_read_only":
                inventory["data"]["status"] == "ready"
                and not inventory["data"]["write_performed"],
            "storage_dry_run":
                maintenance["data"]["mode"] == "dry_run"
                and not maintenance["data"]["write_performed"],
            "storage_schedule_status_available":
                "installed" in schedule["data"],
            "secret_value_returned": False,
            "compatibility_entrypoint": "tsumu",
        }, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
