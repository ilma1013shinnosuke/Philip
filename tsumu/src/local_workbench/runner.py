from __future__ import annotations

import json
import os
import resource
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from .indexer import _category, _iter_files
from .reports import redact_text

MAX_COPY_BYTES = 1_000_000_000
MAX_COPY_FILES = 50_000
MAX_FILE_BYTES = 20_000_000
MAX_OUTPUT_BYTES = 100_000
COMMAND_TIMEOUT_SECONDS = 300


def detect(root: Path) -> list[list[str]]:
    commands: list[list[str]] = []
    if (root / "pyproject.toml").exists() or (root / "pytest.ini").exists():
        if shutil.which("pytest"):
            commands.append(["pytest", "-q", "-p", "no:cacheprovider"])
        if shutil.which("ruff"):
            commands.append(["ruff", "check", "--no-cache", "."])
        if shutil.which("mypy"):
            commands.append(["mypy", "--cache-dir=/dev/null", "."])
    package = root / "package.json"
    if package.exists():
        try:
            scripts = json.loads(package.read_text(encoding="utf-8")).get("scripts", {})
        except (OSError, UnicodeError, json.JSONDecodeError):
            scripts = {}
        for script in ("test", "lint", "build"):
            if script in scripts and shutil.which("npm"):
                commands.append(["npm", "run", script])
    return commands


def _copy_project(root: Path, destination: Path) -> dict[str, int]:
    files = total = skipped = 0
    for rel, source in _iter_files(root):
        category = _category(rel, source)
        try:
            size = source.stat().st_size
        except OSError:
            skipped += 1
            continue
        if category in {"secret", "database", "raw", "cache", "generated"} or size > MAX_FILE_BYTES:
            skipped += 1
            continue
        if files >= MAX_COPY_FILES or total + size > MAX_COPY_BYTES:
            raise ValueError("isolated copy budget exceeded")
        target = destination / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target, follow_symlinks=False)
        files += 1
        total += size
    return {"files": files, "bytes": total, "skipped": skipped}


def _sandbox_profile(copy_root: Path, dependency_paths: list[Path]) -> str:
    def literal(path: Path) -> str:
        return str(path.resolve()).replace("\\", "\\\\").replace('"', '\\"')

    reads = [
        copy_root, Path("/System"), Path("/usr"), Path("/bin"), Path("/sbin"),
        Path("/Library/Frameworks"), Path("/private/var/db"),
        *dependency_paths,
    ]
    read_rules = "\n".join(
        f'(allow file-read* (subpath "{literal(path)}"))'
        for path in reads if path.exists()
    )
    return f"""(version 1)
(deny default)
(import "system.sb")
(allow process*)
(allow sysctl-read)
(allow file-read-metadata)
{read_rules}
(allow file-write* (subpath "{literal(copy_root)}"))
(deny network*)
"""


def _limits() -> None:
    desired = {
        resource.RLIMIT_CPU: COMMAND_TIMEOUT_SECONDS,
        resource.RLIMIT_AS: 8 * 1024 * 1024 * 1024,
        resource.RLIMIT_FSIZE: 50 * 1024 * 1024,
        resource.RLIMIT_NOFILE: 512,
    }
    for kind, soft_target in desired.items():
        try:
            _, hard = resource.getrlimit(kind)
            soft = soft_target if hard == resource.RLIM_INFINITY else min(soft_target, hard)
            resource.setrlimit(kind, (soft, hard))
        except (OSError, ValueError):
            # The sandbox, timeout, and output cap remain enforced if a platform
            # does not expose one optional rlimit.
            continue


def _sanitized_environment(copy_root: Path) -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin"),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "LC_ALL": os.environ.get("LC_ALL", ""),
        "HOME": str(copy_root / ".isolated-home"),
        "TMPDIR": str(copy_root / ".tmp"),
        "CI": "1",
        "NO_COLOR": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "RUFF_NO_CACHE": "1",
        "npm_config_cache": str(copy_root / ".npm-cache"),
    }


def _run_one(
    command: list[str], copy_root: Path, dependency_paths: list[Path]
) -> dict[str, Any]:
    profile = _sandbox_profile(copy_root, dependency_paths)
    wrapped = ["sandbox-exec", "-p", profile, *command]
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            wrapped, cwd=copy_root, capture_output=True, timeout=COMMAND_TIMEOUT_SECONDS,
            env=_sanitized_environment(copy_root), preexec_fn=_limits,
        )
        raw = (proc.stdout + b"\n" + proc.stderr)[:MAX_OUTPUT_BYTES]
        output = redact_text(raw.decode("utf-8", "replace"))
        lines = output.splitlines()
        return {
            "command": command, "passed": proc.returncode == 0,
            "exit_code": proc.returncode,
            "duration_ms": round((time.perf_counter() - started) * 1000),
            "output_truncated": len(proc.stdout) + len(proc.stderr) > MAX_OUTPUT_BYTES,
            "tail": lines[-30:] if proc.returncode else lines[-5:],
        }
    except subprocess.TimeoutExpired:
        return {
            "command": command, "passed": False, "error": "timeout",
            "timeout_seconds": COMMAND_TIMEOUT_SECONDS,
        }


def quality(root: Path, approved: bool) -> dict[str, Any]:
    commands = detect(root)
    plan = {
        "executed": False,
        "approval_required": "isolated_code_execution",
        "commands": commands,
        "target": str(root),
        "impact": "project code runs only in a disposable copy with network denied",
        "rollback": "automatic deletion of the disposable copy",
        "limits": {
            "network": "denied", "timeout_seconds_per_command": COMMAND_TIMEOUT_SECONDS,
            "output_bytes": MAX_OUTPUT_BYTES, "memory_bytes": 8 * 1024 * 1024 * 1024,
        },
    }
    if not approved:
        return plan
    if not commands:
        return {**plan, "approval_required": None, "status": "no_supported_checks"}
    if shutil.which("sandbox-exec") is None:
        return {**plan, "status": "blocked_sandbox_unavailable"}
    with tempfile.TemporaryDirectory(prefix="tsumu-runner-") as temporary:
        copy_root = Path(temporary) / "project"
        copy_root.mkdir()
        (copy_root / ".isolated-home").mkdir()
        (copy_root / ".tmp").mkdir()
        copied = _copy_project(root, copy_root)
        dependencies: list[Path] = []
        node_modules = root / "node_modules"
        if node_modules.is_dir():
            dependencies.append(node_modules)
            (copy_root / "node_modules").symlink_to(node_modules, target_is_directory=True)
        results = [_run_one(command, copy_root, dependencies) for command in commands]
    return {
        "executed": True, "approval_required": None,
        "passed": all(result.get("passed") for result in results),
        "copy": copied, "results": results,
        "failures": [result for result in results if not result.get("passed")],
        "isolation": {
            "disposable_copy_deleted": True, "network": "denied",
            "original_repository_write_access": "denied_by_sandbox",
        },
    }
