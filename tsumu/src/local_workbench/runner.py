from __future__ import annotations

import json
import os
import resource
import shutil
import subprocess
import tempfile
import time
import re
from pathlib import Path
from typing import Any

from .indexer import _category, _iter_files
from .reports import redact_text

MAX_COPY_BYTES = 1_000_000_000
MAX_COPY_FILES = 50_000
MAX_FILE_BYTES = 20_000_000
MAX_OUTPUT_BYTES = 100_000
COMMAND_TIMEOUT_SECONDS = 300
MAX_RELATED_TESTS = 64

# These are intentionally conservative.  A false positive only widens a test
# run; a false negative must never narrow a safety-sensitive verification.
HIGH_RISK_TASK = re.compile(
    r"(?ix)\b(?:design|architecture|security|database|db|git|delete|delet(?:e|ion)|"
    r"external\s*api|physical\s*device|hardware|production)\b|"
    r"設計|セキュリティ|安全|DB|データベース|Git|削除|外部API|実機|本番"
)
EXPLICIT_TEST_PATH = re.compile(
    r"(?<![\w.-])(?:[A-Za-z0-9_@][A-Za-z0-9_@.-]*/)*"
    r"(?:[A-Za-z0-9_@.-]+\.test\.[A-Za-z0-9]+|"
    r"[A-Za-z0-9_@.-]+_test\.py|test_[A-Za-z0-9_@.-]+\.py)(?![\w.-])"
)
TERM = re.compile(r"[A-Za-z][A-Za-z0-9_-]{2,}|[\u3040-\u30ff\u3400-\u9fff]{2,}")
COMMON_TERMS = {
    "test", "tests", "testing", "verify", "verification", "check", "please",
    "with", "from", "that", "this", "task", "file", "files", "code",
}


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


def _test_files(root: Path) -> list[str]:
    """Return indexed project tests without reading their contents."""
    return sorted(
        rel for rel, path in _iter_files(root)
        if _category(rel, path) == "test"
    )


def _terms(text: str) -> set[str]:
    terms: set[str] = set()
    for raw in TERM.findall(text):
        term = raw.casefold()
        if term in COMMON_TERMS:
            continue
        terms.add(term)
        if term.endswith("s") and len(term) > 4:
            terms.add(term[:-1])
    return terms


def _request_text(task: str, criteria: str | list[str]) -> str:
    if isinstance(criteria, str):
        criterion_parts = [criteria]
    else:
        criterion_parts = [item for item in criteria if isinstance(item, str)]
    return "\n".join(part for part in [task, *criterion_parts] if part)


def select_tests(
    root: Path, task: str = "", criteria: str | list[str] = ""
) -> dict[str, Any]:
    """Create a deterministic, read-only test selection plan.

    It is deliberately a *plan*, not a claim that every runner can target an
    individual test.  Unknown relevance and safety-sensitive work always
    return the complete suite.
    """
    available = _test_files(root)
    request = _request_text(task, criteria)
    high_risk = bool(HIGH_RISK_TASK.search(request))
    explicit = sorted({match.group(0).replace("\\", "/") for match in EXPLICIT_TEST_PATH.finditer(request)})
    exact = sorted(path for path in explicit if path in available)
    missing = sorted(path for path in explicit if path not in available)

    if high_risk:
        return {
            "strategy": "all", "available_tests": available, "selected_tests": available,
            "frontier_review_required": True, "confidence": "high",
            "reasons": ["high_risk_task_requires_full_suite"],
            "explicit_test_paths": explicit, "missing_explicit_test_paths": missing,
        }
    if exact:
        return {
            "strategy": "related", "available_tests": available, "selected_tests": exact,
            "frontier_review_required": False, "confidence": "high",
            "reasons": ["explicit_test_path"],
            "explicit_test_paths": explicit, "missing_explicit_test_paths": missing,
        }

    terms = _terms(request)
    scored: list[tuple[int, str]] = []
    for path in available:
        normalized = (
            path.casefold().replace("/", " ").replace(".", " ")
            .replace("-", " ").replace("_", " ")
        )
        path_terms = _terms(normalized)
        score = len(terms & path_terms)
        if score:
            scored.append((score, path))
    selected = [path for score, path in scored if score >= 1]
    if selected and len(selected) <= MAX_RELATED_TESTS:
        return {
            "strategy": "related", "available_tests": available, "selected_tests": selected,
            "frontier_review_required": False, "confidence": "medium",
            "reasons": ["deterministic_path_term_match"],
            "explicit_test_paths": explicit, "missing_explicit_test_paths": missing,
        }
    reason = "related_tests_unknown" if not selected else "related_test_set_exceeds_limit"
    return {
        "strategy": "all", "available_tests": available, "selected_tests": available,
        "frontier_review_required": False, "confidence": "low",
        "reasons": [reason], "explicit_test_paths": explicit,
        "missing_explicit_test_paths": missing,
    }


def _commands_for_selection(
    commands: list[list[str]], selection: dict[str, Any]
) -> tuple[list[list[str]], str]:
    """Narrow only pytest safely; package runners retain their declared suite."""
    selected = selection["selected_tests"]
    if selection["strategy"] != "related" or not selected or any(
        not path.endswith(".py") for path in selected
    ):
        return commands, "full_suite"
    narrowed: list[list[str]] = []
    narrowed_pytest = False
    for command in commands:
        if command[:1] == ["pytest"]:
            narrowed.append([*command, *selected])
            narrowed_pytest = True
        else:
            narrowed.append(command)
    return narrowed, "selected_python_tests" if narrowed_pytest else "full_suite"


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


def quality(
    root: Path, approved: bool, task: str = "", criteria: str | list[str] = ""
) -> dict[str, Any]:
    """Run local checks only after approval, using a deterministic test plan."""
    selection = select_tests(root, task, criteria)
    commands, execution_scope = _commands_for_selection(detect(root), selection)
    selection = {**selection, "execution_scope": execution_scope}
    plan = {
        "executed": False,
        "approval_required": "isolated_code_execution",
        "commands": commands,
        "selection": selection,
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
