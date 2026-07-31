from __future__ import annotations

import base64
import csv
import hashlib
import io
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class WheelPackagingTests(unittest.TestCase):
    def test_wheel_contains_every_source_module_and_valid_record(self):
        with tempfile.TemporaryDirectory() as temporary:
            first_output = Path(temporary) / "first"
            second_output = Path(temporary) / "second"
            result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "build_wheel.py"),
                    "--output-dir",
                    str(first_output),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            wheel = Path(result.stdout.strip())
            second = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts" / "build_wheel.py"),
                    "--output-dir",
                    str(second_output),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(
                wheel.read_bytes(), Path(second.stdout.strip()).read_bytes()
            )
            self.assertTrue(wheel.is_file())
            self.assertEqual(
                wheel.name, "tsumu_dev_companion-3.0.0-py3-none-any.whl"
            )
            with zipfile.ZipFile(wheel) as archive:
                names = set(archive.namelist())
                expected_modules = {
                    path.relative_to(ROOT / "src").as_posix()
                    for path in (ROOT / "src").rglob("*.py")
                }
                self.assertTrue(expected_modules.issubset(names))
                self.assertIn("local_workbench/reports.py", names)
                self.assertIn("local_workbench/delivery.py", names)
                self.assertIn("local_workbench/snapshot_view.py", names)
                self.assertIn("local_workbench/v3_shadow.py", names)
                metadata_path = next(
                    name for name in names
                    if name.endswith(".dist-info/METADATA")
                )
                metadata = archive.read(metadata_path).decode("utf-8")
                self.assertIn("Version: 3.0.0\n", metadata)
                record_path = next(
                    name for name in names if name.endswith(".dist-info/RECORD")
                )
                record = list(csv.reader(
                    io.StringIO(archive.read(record_path).decode("utf-8"))
                ))
                recorded_paths = {row[0] for row in record}
                self.assertEqual(recorded_paths, names)
                for path, digest, size in record:
                    if path == record_path:
                        self.assertEqual((digest, size), ("", ""))
                        continue
                    content = archive.read(path)
                    actual = base64.urlsafe_b64encode(
                        hashlib.sha256(content).digest()
                    ).rstrip(b"=").decode("ascii")
                    self.assertEqual(digest, f"sha256={actual}")
                    self.assertEqual(int(size), len(content))


if __name__ == "__main__":
    unittest.main()
