from __future__ import annotations

import ast
import fnmatch
import hashlib
import json
import os
import re
import subprocess
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Iterable

from .resources import index_worker_plan
from .store import connect, record_run

SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", ".next", "dist", "build", ".venv", "venv",
    "__pycache__", ".pytest_cache", ".ruff_cache", ".mypy_cache", "cache", "raw",
    ".workbench-data", ".verification-state",
}
SECRET_NAMES = re.compile(r"(^|/)(\.env($|\.)|.*(secret|credential|private[_-]?key).*)", re.I)
SAFE_SECURITY_DOCUMENT = re.compile(
    r"(?i)(?:^|[/_.-])"
    r"(?:broker|policy|design|contract|spec|guide|readme|architecture)"
    r"(?:$|[/_.-])"
)
DB_EXT = {".db", ".sqlite", ".sqlite3", ".parquet", ".duckdb"}
TEXT_EXT = {
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".mts", ".cts",
    ".go", ".rs", ".java", ".kt", ".swift",
    ".c", ".h", ".cpp", ".hpp", ".rb", ".sh", ".zsh", ".toml", ".yaml", ".yml", ".json",
    ".md", ".txt", ".ini", ".cfg", ".sql", ".css", ".scss", ".html",
}
FINDING_PATTERNS = {
    "todo": re.compile(r"\b(TODO|FIXME|XXX|HACK)\b", re.I),
    "unsafe_exception": re.compile(r"\bexcept\s*:|\bexcept\s+Exception\b|\bcatch\s*\([^)]*Exception", re.I),
    "temporary": re.compile(r"\b(temp(orary)?|暫定|仮実装|not implemented)\b", re.I),
}
IMPORT_RE = re.compile(r"^\s*(?:from\s+([\w.]+)\s+import|import\s+([\w.]+)|(?:const|let|var).+from\s+['\"]([^'\"]+))")
DEF_RE = re.compile(r"^\s*(?:async\s+)?(?:def|class|function)\s+([A-Za-z_]\w*)|^\s*(?:export\s+)?(?:const|let)\s+([A-Za-z_]\w*)\s*=")
MAX_BLOB_BYTES = 2_000_000


def _category(rel: str, path: Path) -> str:
    low = rel.lower()
    if (
        path.suffix.lower() in {".md", ".rst", ".txt"}
        and SAFE_SECURITY_DOCUMENT.search(path.stem)
    ):
        return "document"
    if SECRET_NAMES.search(low) or path.suffix.lower() in {".pem", ".key", ".p12"}:
        return "secret"
    if path.suffix.lower() in DB_EXT:
        return "database"
    if any(part.lower() == "raw" for part in Path(rel).parts):
        return "raw"
    if any(part.lower() in {"cache", ".cache"} for part in Path(rel).parts):
        return "cache"
    if any(part.lower() in {"dist", "build", "generated", "outputs"} for part in Path(rel).parts):
        return "generated"
    if path.suffix.lower() in {".md", ".rst", ".txt"}:
        return "document"
    if "tests" in Path(rel).parts or path.name.startswith("test_") or path.name.endswith(".test.ts"):
        return "test"
    if path.suffix.lower() in {".toml", ".yaml", ".yml", ".json", ".ini", ".cfg"}:
        return "config"
    return "source" if path.suffix.lower() in TEXT_EXT else "other"


def _custom_ignores(root: Path) -> list[str]:
    path = root / ".tsumuignore"
    if not path.is_file() or path.is_symlink():
        return []
    try:
        return [
            line.strip() for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
    except (OSError, UnicodeError):
        return []


def _ignored(rel: str, patterns: list[str]) -> bool:
    for pattern in patterns:
        normalized = pattern.lstrip("/")
        if normalized.endswith("/") and (rel + "/").startswith(normalized):
            return True
        if fnmatch.fnmatch(rel, normalized) or fnmatch.fnmatch(Path(rel).name, normalized):
            return True
    return False


def _git_files(root: Path) -> list[str] | None:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(root), "ls-files", "-co", "--exclude-standard", "-z"],
            capture_output=True, check=False, timeout=20, env=env,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode:
        return None
    return sorted(item for item in proc.stdout.decode("utf-8", "surrogateescape").split("\0") if item)


def _iter_files(root: Path) -> Iterable[tuple[str, Path]]:
    patterns = _custom_ignores(root)
    git_files = _git_files(root)
    if git_files is not None:
        for rel in git_files:
            path = root / rel
            if (
                _ignored(rel, patterns)
                or any(part in SKIP_DIRS or part.endswith(".egg-info") for part in Path(rel).parts)
                or path.is_symlink()
                or not path.is_file()
            ):
                continue
            yield rel, path
        return
    for base, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = sorted(
            d for d in dirs
            if d not in SKIP_DIRS and not d.endswith(".egg-info") and not (Path(base) / d).is_symlink()
        )
        for name in sorted(files):
            path = Path(base) / name
            if path.is_symlink():
                continue
            rel = path.relative_to(root).as_posix()
            if not _ignored(rel, patterns):
                yield rel, path


def _read_stable(root: Path, rel: str, capture: bool) -> tuple[os.stat_result, str, bytes | None]:
    path = root / rel
    root_resolved = root.resolve(strict=True)
    for _ in range(3):
        cursor = root_resolved
        for part in Path(rel).parts:
            cursor = cursor / part
            if cursor.is_symlink():
                raise OSError("symlink paths are not indexed")
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(root_resolved):
            raise OSError("path escapes project root")
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        descriptor = os.open(resolved, flags)
        try:
            before = os.fstat(descriptor)
            digest = hashlib.sha256()
            chunks: list[bytes] = []
            captured = 0
            while True:
                chunk = os.read(descriptor, 1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                if capture and captured + len(chunk) <= MAX_BLOB_BYTES:
                    chunks.append(chunk)
                    captured += len(chunk)
            after = os.fstat(descriptor)
        finally:
            os.close(descriptor)
        if (
            before.st_ino == after.st_ino
            and before.st_size == after.st_size
            and before.st_mtime_ns == after.st_mtime_ns
        ):
            content = b"".join(chunks) if capture and before.st_size <= MAX_BLOB_BYTES else None
            return after, digest.hexdigest(), content
    raise OSError(f"file changed repeatedly while indexing: {rel}")


def _analyze(content: bytes | None, suffix: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    if content is None:
        return [], []
    try:
        text = content.decode("utf-8")
    except UnicodeError:
        return [], []
    symbols: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    if suffix == ".py":
        try:
            tree = ast.parse(text)
            for node in ast.walk(tree):
                if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                    symbols.append({
                        "name": node.name, "kind": type(node).__name__, "line": node.lineno,
                        "end": getattr(node, "end_lineno", node.lineno),
                    })
                elif isinstance(node, (ast.Import, ast.ImportFrom)):
                    module = getattr(node, "module", None) or ",".join(alias.name for alias in node.names)
                    symbols.append({"name": module, "kind": "import", "line": node.lineno, "end": node.lineno})
        except SyntaxError as exc:
            findings.append({"kind": "parse_error", "line": exc.lineno or 1})
    else:
        for number, line in enumerate(text.splitlines(), 1):
            match = DEF_RE.search(line)
            if match:
                symbols.append({
                    "name": match.group(1) or match.group(2), "kind": "symbol",
                    "line": number, "end": number,
                })
            imported = IMPORT_RE.search(line)
            if imported:
                symbols.append({
                    "name": next(value for value in imported.groups() if value),
                    "kind": "import", "line": number, "end": number,
                })
    for number, line in enumerate(text.splitlines(), 1):
        for kind, pattern in FINDING_PATTERNS.items():
            if pattern.search(line):
                findings.append({"kind": kind, "line": number})
    return symbols[:500], findings[:500]


def _path_id(project_name: str, rel: str) -> str:
    return hashlib.sha256(f"{project_name}\0{rel}".encode()).hexdigest()[:20]


def git_summary(root: Path) -> dict[str, Any]:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    try:
        proc = subprocess.run(
            ["git", "--no-optional-locks", "-C", str(root), "status", "--porcelain=v1", "-z"],
            capture_output=True, check=False, timeout=5, env=env,
        )
        if proc.returncode:
            return {"repository": False}
        entries = [item for item in proc.stdout.decode("utf-8", "replace").split("\0") if item]
        counts = {"modified": 0, "added": 0, "deleted": 0, "untracked": 0, "conflicted": 0}
        samples: list[dict[str, str]] = []
        skip_next = False
        for entry in entries:
            if skip_next:
                skip_next = False
                continue
            code, path = entry[:2], entry[3:]
            if code == "??":
                kind = "untracked"
            elif "U" in code:
                kind = "conflicted"
            elif "D" in code:
                kind = "deleted"
            elif "A" in code:
                kind = "added"
            else:
                kind = "modified"
            if "R" in code or "C" in code:
                skip_next = True
            counts[kind] += 1
            if len(samples) < 20:
                samples.append({"path": path[:500], "kind": kind})
        return {"repository": True, "counts": counts, "samples": samples}
    except (OSError, subprocess.TimeoutExpired):
        return {"repository": False}


def _base_rows(db: Any, snapshot_id: int | None) -> dict[str, Any]:
    if snapshot_id is None:
        return {}
    return {
        row["path"]: row
        for row in db.execute("SELECT * FROM snapshot_files WHERE snapshot_id=?", (snapshot_id,))
    }


def _file_candidate(
    rel: str,
    path: Path,
    initial: os.stat_result,
    category: str,
    old: dict[str, Any] | None,
) -> dict[str, Any]:
    metadata_unchanged = bool(
        old
        and old["size"] == initial.st_size
        and old["mtime_ns"] == initial.st_mtime_ns
        and old["category"] == category
    )
    return {
        "rel": rel,
        "path": path,
        "initial": initial,
        "category": category,
        "old": old,
        "metadata_unchanged": metadata_unchanged,
        "protected": category in {"secret", "database", "raw"},
    }


def _process_candidate(
    root: Path,
    project_name: str,
    candidate: dict[str, Any],
) -> dict[str, Any] | None:
    rel = candidate["rel"]
    path = candidate["path"]
    initial = candidate["initial"]
    category = candidate["category"]
    old = candidate["old"]
    metadata_unchanged = candidate["metadata_unchanged"]
    protected = candidate["protected"]
    is_text_candidate = path.suffix.lower() in TEXT_EXT and not protected
    content: bytes | None = None
    reused = False
    if protected:
        stat, sha, content_read = initial, "CONTENT_NOT_READ", 0
        symbols_json = findings_json = "[]"
        reused = metadata_unchanged
    elif metadata_unchanged:
        stat, sha = initial, old["sha256"]
        content_read = int(old["content_read"])
        symbols_json = old["symbols_json"]
        findings_json = old["findings_json"]
        reused = True
    else:
        try:
            stat, sha, content = _read_stable(
                root, rel, is_text_candidate
            )
        except OSError:
            return None
        content_read = int(content is not None)
        if old and old["sha256"] == sha:
            symbols_json = old["symbols_json"]
            findings_json = old["findings_json"]
            reused = True
        else:
            symbols, file_findings = _analyze(
                content, path.suffix.lower()
            )
            symbols_json = json.dumps(symbols, separators=(",", ":"))
            findings_json = json.dumps(
                file_findings, separators=(",", ":")
            )
    blob_sha = (
        sha
        if content is not None
        else old["blob_sha256"] if metadata_unchanged else None
    )
    return {
        "rel": rel,
        "stat": stat,
        "sha": sha,
        "category": category,
        "is_text": int(is_text_candidate and content_read),
        "content_read": content_read,
        "blob_sha": blob_sha,
        "symbols_json": symbols_json,
        "findings_json": findings_json,
        "content": content,
        "metadata_unchanged": metadata_unchanged,
        "old_exists": old is not None,
        "reused": reused,
        "hashed": not protected and not metadata_unchanged,
        "path_id": _path_id(project_name, rel),
    }


def index(project_name: str, root: Path) -> dict[str, Any]:
    started = time.perf_counter()
    build_id = uuid.uuid4().hex
    with connect() as db:
        state = db.execute(
            "SELECT current_snapshot_id FROM project_state WHERE project=?", (project_name,)
        ).fetchone()
        if state is None:
            raise ValueError(f"unknown project: {project_name}")
        base_snapshot_id = state["current_snapshot_id"]
        cursor = db.execute(
            "INSERT INTO snapshots(project,base_snapshot_id,build_id,state) VALUES(?,?,?,'staging')",
            (project_name, base_snapshot_id, build_id),
        )
        snapshot_id = int(cursor.lastrowid)
        previous = _base_rows(db, base_snapshot_id)

    changes = {"added": [], "modified": [], "deleted": []}
    scanned = reused = hashed = total_bytes = unchanged_bytes = database_bytes = large_bytes = 0
    categories: dict[str, int] = {}
    large: list[dict[str, Any]] = []
    staged_rows: list[tuple[Any, ...]] = []
    blob_rows: dict[str, bytes] = {}
    seen: set[str] = set()
    try:
        discovery_started = time.perf_counter()
        candidates: list[dict[str, Any]] = []
        for rel, path in _iter_files(root):
            try:
                initial = path.stat()
            except OSError:
                continue
            category = _category(rel, path)
            old = previous.get(rel)
            candidates.append(
                _file_candidate(
                    rel,
                    path,
                    initial,
                    category,
                    dict(old) if old is not None else None,
                )
            )
        discovery_ms = round(
            (time.perf_counter() - discovery_started) * 1000, 2
        )
        expensive = [
            candidate
            for candidate in candidates
            if not candidate["protected"]
            and not candidate["metadata_unchanged"]
        ]
        expensive_bytes = sum(
            candidate["initial"].st_size for candidate in expensive
        )
        worker_plan = index_worker_plan(
            len(expensive),
            expensive_bytes,
        )
        analysis_started = time.perf_counter()
        processed_expensive: dict[str, dict[str, Any] | None] = {}
        if worker_plan["workers"] > 1:
            with ThreadPoolExecutor(
                max_workers=worker_plan["workers"],
                thread_name_prefix="philip-index",
            ) as pool:
                results = pool.map(
                    lambda item: _process_candidate(
                        root, project_name, item
                    ),
                    expensive,
                )
                processed_expensive = {
                    candidate["rel"]: result
                    for candidate, result in zip(expensive, results)
                }
        for candidate in candidates:
            if candidate["rel"] in processed_expensive:
                result = processed_expensive[candidate["rel"]]
            else:
                result = _process_candidate(
                    root, project_name, candidate
                )
            if result is None:
                continue
            rel = result["rel"]
            stat = result["stat"]
            category = result["category"]
            metadata_unchanged = result["metadata_unchanged"]
            content = result["content"]
            if result["reused"]:
                reused += 1
                unchanged_bytes += stat.st_size
            if result["hashed"]:
                hashed += 1
            seen.add(rel)
            scanned += 1
            total_bytes += stat.st_size
            categories[category] = categories.get(category, 0) + 1
            if category == "database":
                database_bytes += stat.st_size
            if stat.st_size >= 10 * 1024 * 1024:
                large_bytes += stat.st_size
                large.append({"path": rel, "bytes": stat.st_size, "category": category})
            if not metadata_unchanged:
                changes[
                    "modified" if result["old_exists"] else "added"
                ].append(rel)
            if content is not None:
                blob_rows.setdefault(result["sha"], content)
            staged_rows.append((
                snapshot_id, result["path_id"], rel, stat.st_size,
                stat.st_mtime_ns, result["sha"], category,
                result["is_text"], result["content_read"],
                result["blob_sha"], result["symbols_json"],
                result["findings_json"],
            ))
        analysis_ms = round(
            (time.perf_counter() - analysis_started) * 1000, 2
        )
        for rel in sorted(set(previous) - seen):
            changes["deleted"].append(rel)

        manifest = hashlib.sha256()
        for row in sorted(staged_rows, key=lambda item: item[2]):
            protected_marker = (
                str(row[4]) if row[6] in {"secret", "database", "raw"} else ""
            )
            manifest.update(
                f"{row[2]}\0{row[3]}\0{row[5]}\0{row[6]}\0{protected_marker}\n".encode()
            )
        manifest_hash = manifest.hexdigest()
        duration_ms = round((time.perf_counter() - started) * 1000)
        metrics = {
            "files_scanned": scanned, "files_hashed": hashed, "cache_hits": reused,
            "cache_hit_rate": round(reused / scanned, 4) if scanned else 0,
            "bytes_total": total_bytes, "bytes_reused": unchanged_bytes,
            "estimated_tokens_saved": unchanged_bytes // 4, "duration_ms": duration_ms,
            "snapshot_reused": False, "publication_avoided": 0,
            "discovery_ms": discovery_ms, "analysis_ms": analysis_ms,
            "index_workers": worker_plan["workers"],
            "index_mode": worker_plan["mode"],
            "index_worker_reason": worker_plan["reason"],
            "index_resource_reason": worker_plan.get(
                "resource_reason", "unknown"
            ),
            "index_changed_files": worker_plan.get(
                "changed_files", len(expensive)
            ),
            "index_changed_bytes": worker_plan.get(
                "changed_bytes", expensive_bytes
            ),
            "parallelized_files": (
                len(expensive) if worker_plan["workers"] > 1 else 0
            ),
        }
        with connect() as db:
            db.executemany(
                "INSERT OR IGNORE INTO content_blobs(sha256,content,byte_count) VALUES(?,?,?)",
                [(sha, content, len(content)) for sha, content in blob_rows.items()],
            )
            db.executemany(
                """INSERT INTO snapshot_files(
                   snapshot_id,path_id,path,size,mtime_ns,sha256,category,is_text,content_read,
                   blob_sha256,symbols_json,findings_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                staged_rows,
            )
            db.executemany(
                "INSERT INTO snapshot_changes(snapshot_id,path,change_kind) VALUES(?,?,?)",
                [
                    (snapshot_id, rel, kind)
                    for kind, paths in changes.items() for rel in paths
                ],
            )
            db.commit()
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT current_snapshot_id FROM project_state WHERE project=?", (project_name,)
            ).fetchone()["current_snapshot_id"]
            current_row = db.execute(
                "SELECT id,manifest_hash FROM snapshots WHERE id=? AND project=? AND state='published'",
                (current, project_name),
            ).fetchone()
            same_manifest = bool(
                current_row is not None and current_row["manifest_hash"] == manifest_hash
            )
            if same_manifest:
                metrics["snapshot_reused"] = True
                metrics["publication_avoided"] = 1
                metrics["reused_snapshot_id"] = int(current)
                db.execute(
                    "UPDATE snapshots SET state='superseded',completed_at=CURRENT_TIMESTAMP,"
                    "manifest_hash=?,metrics_json=?,categories_json=? WHERE id=? AND state='staging'",
                    (manifest_hash, json.dumps(metrics), json.dumps(categories), snapshot_id),
                )
                db.execute(
                    "UPDATE project_state SET last_metrics_json=? WHERE project=?",
                    (json.dumps(metrics), project_name),
                )
                # The completed scan is represented by the run metric. It is not an
                # immutable snapshot because identical content already has a published
                # identity; remove staged rows instead of accumulating duplicate indexes.
                db.execute("DELETE FROM snapshots WHERE id=? AND state='superseded'", (snapshot_id,))
                db.commit()
                result = {
                    "snapshot": int(current), "base_snapshot": base_snapshot_id,
                    "manifest_hash": manifest_hash,
                    "state": "reused" if current == base_snapshot_id else "superseded",
                    "published": False, "reused": True,
                    "changes": {"added": [], "modified": [], "deleted": []},
                    "change_counts": {"added": 0, "modified": 0, "deleted": 0},
                    "changes_truncated": False, "categories": categories,
                    "large_files": sorted(
                        large, key=lambda item: item["bytes"], reverse=True
                    )[:20],
                    "metrics": metrics, "git": git_summary(root),
                }
                record_run(project_name, "index", duration_ms, {
                    "snapshot_reused": True, "publication_avoided": 1,
                    "reused_snapshot_id": int(current),
                    "files_scanned": scanned, "cache_hits": reused,
                    "bytes_reused": unchanged_bytes,
                })
                return result
            if current != base_snapshot_id:
                db.execute(
                    "UPDATE snapshots SET state='superseded',completed_at=CURRENT_TIMESTAMP,"
                    "manifest_hash=?,metrics_json=?,categories_json=? WHERE id=? AND state='staging'",
                    (manifest_hash, json.dumps(metrics), json.dumps(categories), snapshot_id),
                )
                published = False
            else:
                db.execute(
                    """UPDATE snapshots SET state='published',completed_at=CURRENT_TIMESTAMP,
                       manifest_hash=?,total_files=?,total_bytes=?,database_bytes=?,large_bytes=?,
                       metrics_json=?,categories_json=? WHERE id=? AND state='staging'""",
                    (
                        manifest_hash, scanned, total_bytes, database_bytes, large_bytes,
                        json.dumps(metrics), json.dumps(categories), snapshot_id,
                    ),
                )
                db.execute(
                    """UPDATE project_state SET current_snapshot_id=?,snapshot=?,
                       last_metrics_json=? WHERE project=?""",
                    (snapshot_id, snapshot_id, json.dumps(metrics), project_name),
                )
                published = True
            db.commit()
        if not published:
            return {
                "snapshot": snapshot_id, "state": "superseded", "published": False,
                "base_snapshot": base_snapshot_id,
            }
    except Exception as exc:
        with connect() as db:
            db.execute(
                "UPDATE snapshots SET state='failed',completed_at=CURRENT_TIMESTAMP,error_json=? WHERE id=?",
                (json.dumps({"type": type(exc).__name__, "message": str(exc)[:500]}), snapshot_id),
            )
        raise

    change_counts = {key: len(paths) for key, paths in changes.items()}
    change_limit = 50
    result = {
        "snapshot": snapshot_id, "base_snapshot": base_snapshot_id,
        "manifest_hash": manifest_hash, "state": "published", "published": True,
        "changes": {key: paths[:change_limit] for key, paths in changes.items()},
        "change_counts": change_counts,
        "changes_truncated": any(count > change_limit for count in change_counts.values()),
        "categories": categories,
        "large_files": sorted(large, key=lambda item: item["bytes"], reverse=True)[:20],
        "metrics": metrics, "git": git_summary(root),
    }
    record_run(project_name, "index", duration_ms, {
        "snapshot_reused": False, "publication_avoided": 0,
        "change_counts": result["change_counts"],
    })
    return result
