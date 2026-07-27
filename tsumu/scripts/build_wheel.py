#!/usr/bin/env python3
"""Build Philip's pure-Python wheel without downloading build dependencies."""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import os
import time
import tomllib
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "src"
DEFAULT_EPOCH = 1_577_836_800  # 2020-01-01T00:00:00Z


def _digest(content: bytes) -> str:
    encoded = base64.urlsafe_b64encode(hashlib.sha256(content).digest())
    return "sha256=" + encoded.rstrip(b"=").decode("ascii")


def _zip_info(path: str, epoch: int) -> zipfile.ZipInfo:
    timestamp = time.gmtime(max(epoch, 315_532_800))[:6]
    info = zipfile.ZipInfo(path, timestamp)
    info.compress_type = zipfile.ZIP_DEFLATED
    info.create_system = 3
    info.external_attr = 0o100644 << 16
    return info


def _metadata(project: dict[str, object]) -> bytes:
    name = str(project["name"])
    version = str(project["version"])
    description = str(project["description"])
    requires_python = str(project["requires-python"])
    license_value = project.get("license", {})
    license_text = (
        str(license_value.get("text", ""))
        if isinstance(license_value, dict)
        else str(license_value)
    )
    fields = [
        "Metadata-Version: 2.1",
        f"Name: {name}",
        f"Version: {version}",
        f"Summary: {description}",
        f"Requires-Python: {requires_python}",
    ]
    if license_text:
        fields.append(f"License: {license_text}")
    return ("\n".join(fields) + "\n\n").encode("utf-8")


def _entry_points(configuration: dict[str, object]) -> bytes:
    project = configuration["project"]
    assert isinstance(project, dict)
    scripts = project.get("scripts", {})
    assert isinstance(scripts, dict)
    lines = ["[console_scripts]"]
    lines.extend(f"{name} = {target}" for name, target in sorted(scripts.items()))
    return ("\n".join(lines) + "\n").encode("utf-8")


def build(output_dir: Path) -> Path:
    configuration = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    project = configuration["project"]
    assert isinstance(project, dict)
    distribution = str(project["name"]).replace("-", "_").replace(".", "_")
    version = str(project["version"])
    wheel_name = f"{distribution}-{version}-py3-none-any.whl"
    output_dir.mkdir(parents=True, exist_ok=True)
    destination = output_dir / wheel_name
    dist_info = f"{distribution}-{version}.dist-info"

    entries: dict[str, bytes] = {}
    for source_path in sorted(SOURCE.rglob("*.py")):
        archive_path = source_path.relative_to(SOURCE).as_posix()
        entries[archive_path] = source_path.read_bytes()
    entries[f"{dist_info}/METADATA"] = _metadata(project)
    entries[f"{dist_info}/WHEEL"] = (
        "Wheel-Version: 1.0\n"
        "Generator: philip-reproducible-builder 1\n"
        "Root-Is-Purelib: true\n"
        "Tag: py3-none-any\n\n"
    ).encode("ascii")
    entries[f"{dist_info}/entry_points.txt"] = _entry_points(configuration)
    entries[f"{dist_info}/top_level.txt"] = b"local_workbench\n"

    record_path = f"{dist_info}/RECORD"
    record_buffer = io.StringIO(newline="")
    writer = csv.writer(record_buffer, lineterminator="\n")
    for archive_path, content in sorted(entries.items()):
        writer.writerow((archive_path, _digest(content), len(content)))
    writer.writerow((record_path, "", ""))
    entries[record_path] = record_buffer.getvalue().encode("utf-8")

    epoch = int(os.environ.get("SOURCE_DATE_EPOCH", DEFAULT_EPOCH))
    with zipfile.ZipFile(
        destination, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9
    ) as archive:
        for archive_path, content in sorted(entries.items()):
            archive.writestr(_zip_info(archive_path, epoch), content)
    return destination


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--output-dir", type=Path, default=ROOT / "dist"
    )
    args = parser.parse_args()
    print(build(args.output_dir))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
