from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from .snapshot_view import SnapshotView
from .store import connect, current_snapshot_id

# Reports intentionally return locations and redacted metadata instead of secrets.

SECRET_VALUE_PATTERNS = [
    ("private_key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("generic_token", re.compile(r"(?i)\b(api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?[A-Za-z0-9_./+=-]{12,}")),
]


def redact_text(text: str) -> str:
    redacted = text
    for kind, pattern in SECRET_VALUE_PATTERNS:
        redacted = pattern.sub(f"[REDACTED:{kind}]", redacted)
    redacted = re.sub(
        r"(?im)^(\s*[A-Z][A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL)[A-Z0-9_]*\s*[:=]\s*).+$",
        r"\1[REDACTED:assigned_secret]",
        redacted,
    )
    return redacted


def rows(project_name: str, snapshot_id: int | None = None):
    selected = current_snapshot_id(project_name) if snapshot_id is None else int(snapshot_id)
    with connect() as db:
        valid = db.execute(
            "SELECT 1 FROM snapshots WHERE id=? AND project=? AND state='published'",
            (selected, project_name),
        ).fetchone()
        if valid is None:
            raise ValueError(f"unknown published snapshot {selected} for project {project_name}")
        return db.execute(
            "SELECT * FROM snapshot_files WHERE snapshot_id=? ORDER BY path", (selected,)
        ).fetchall()


def _blob_text(row: Any, view: SnapshotView | None = None) -> str | None:
    if view is not None:
        return view.text(dict(row) if not isinstance(row, dict) else row)
    if not row["is_text"] or not row["blob_sha256"]:
        return None
    with connect() as db:
        blob = db.execute(
            "SELECT content FROM content_blobs WHERE sha256=?", (row["blob_sha256"],)
        ).fetchone()
    if blob is None:
        return None
    try:
        return bytes(blob["content"]).decode("utf-8")
    except UnicodeError:
        return None


def _query_terms(query: str) -> tuple[list[str], bool]:
    terms = list(dict.fromkeys(
        term.lower()
        for term in re.findall(
            r"[A-Za-z0-9_.-]+|[\u3040-\u30ff\u3400-\u9fff]+", query
        )
        if len(term) > 1
    ))
    asks_for_tests = any(
        term in {"test", "tests", "testing", "pytest", "テスト", "試験"}
        for term in terms
    )
    return terms, asks_for_tests


def _score_search_row(
    row: dict[str, Any],
    text: str | None,
    terms: list[str],
    asks_for_tests: bool,
    selected: int,
) -> dict[str, Any] | None:
    if not row["is_text"]:
        return None
    path = row["path"]
    path_lower = path.lower()
    basename = Path(path).stem.lower()
    category = row["category"]
    symbols = json.loads(row["symbols_json"])
    non_import_symbols = [
        symbol
        for symbol in symbols
        if str(symbol.get("kind", "")).lower() != "import"
    ]
    symbol_matches = [
        (
            symbol,
            sum(term in str(symbol.get("name", "")).lower() for term in terms),
        )
        for symbol in non_import_symbols
    ]
    symbol, symbol_terms = max(
        symbol_matches, key=lambda item: item[1], default=({}, 0)
    )
    path_terms = sum(term in path_lower for term in terms)
    exact_name_terms = sum(
        term == basename or term == str(symbol.get("name", "")).lower()
        for term in terms
    )
    best_line, body_terms, heading_terms, import_only = 1, 0, 0, False
    if text is not None:
        for number, line in enumerate(text.splitlines(), 1):
            lowered = line.lower()
            matched = sum(term in lowered for term in terms)
            heading = (
                matched
                if re.match(
                    r"^\s*(#{1,6}\s+|(?:class|def|async def)\s+)", line
                )
                else 0
            )
            is_import = bool(
                re.match(r"^\s*(?:from\s+\S+\s+import|import\s+\S+)", line)
            )
            candidate = (heading * 2 + matched, matched, -number)
            current = (
                heading_terms * 2 + body_terms,
                body_terms,
                -best_line,
            )
            if candidate > current:
                best_line = number
                body_terms = matched
                heading_terms = heading
                import_only = is_import
    matched_terms = max(path_terms, symbol_terms, body_terms)
    if matched_terms == 0:
        return None
    score = (
        (
            30
            if exact_name_terms and (len(terms) <= 2 or matched_terms >= 2)
            else 8 if exact_name_terms else 0
        )
        + min(25, matched_terms * 5)
        + min(18, symbol_terms * 6)
        + min(16, heading_terms * 8)
        + min(10, path_terms * 3)
    )
    reasons: list[str] = []
    if exact_name_terms:
        reasons.append("exact_name")
    if matched_terms >= 2:
        reasons.append("multi_term")
    if category == "document" and re.search(
        r"(design|architecture|contract|spec|設計|仕様)", path_lower
    ):
        score += 30
        reasons.append("official_design")
    if category == "source" and "adapter" in path_lower:
        score += 14
        reasons.append("adapter_implementation")
    if category == "test":
        score += 7 if asks_for_tests else -8
        reasons.append("corresponding_test" if asks_for_tests else "test_support")
    if import_only:
        score -= 20
        reasons.append("import_only_penalty")
    line = (
        int(symbol.get("line", best_line))
        if symbol_terms >= body_terms else best_line
    )
    end = (
        int(symbol.get("end", line))
        if symbol_terms >= body_terms else line
    )
    return {
        "snapshot": selected,
        "path_id": row["path_id"],
        "path": path,
        "line_start": line,
        "line_end": end,
        "match": (
            "symbol"
            if symbol_terms >= body_terms and symbol_terms
            else "heading" if heading_terms else "content"
        ),
        "score": max(1, score),
        "relevance": round(min(1.0, max(0.01, score / 100)), 3),
        "reason": reasons[0] if len(reasons) == 1 else reasons or ["term_match"],
        "matched_terms": matched_terms,
    }


def search_many(
    project_name: str,
    queries: dict[str, str],
    limits: dict[str, int],
    snapshot_id: int | None = None,
    *,
    view: SnapshotView | None = None,
) -> dict[str, list[dict[str, Any]]]:
    snapshot_view = view or SnapshotView.load(project_name, snapshot_id)
    parsed = {
        name: _query_terms(query) for name, query in queries.items()
    }
    results: dict[str, list[dict[str, Any]]] = {
        name: [] for name in queries
    }
    for row in snapshot_view.rows:
        if not row["is_text"]:
            continue
        text = snapshot_view.text(row)
        for name, (terms, asks_for_tests) in parsed.items():
            scored = _score_search_row(
                row, text, terms, asks_for_tests, snapshot_view.snapshot_id
            )
            if scored is not None:
                results[name].append(scored)
    for name, items in results.items():
        results[name] = sorted(
            items, key=lambda result: (-result["score"], result["path"])
        )[:limits[name]]
    return results


def search(
    project_name: str,
    query: str,
    limit: int = 20,
    snapshot_id: int | None = None,
    *,
    view: SnapshotView | None = None,
) -> list[dict[str, Any]]:
    return search_many(
        project_name,
        {"query": query},
        {"query": limit},
        snapshot_id,
        view=view,
    )["query"]


def inspect(
    project_name: str,
    relative_or_symbol: str,
    snapshot_id: int | None = None,
    context: int = 3,
) -> dict[str, Any]:
    view = SnapshotView.load(project_name, snapshot_id)
    selected = view.snapshot_id
    if Path(relative_or_symbol).is_absolute() or ".." in Path(relative_or_symbol).parts:
        raise ValueError("inspect target must be a project-relative path or symbol")
    indexed = view.rows
    row = next(
        (
            candidate for candidate in indexed
            if candidate["path"] == relative_or_symbol or candidate["path_id"] == relative_or_symbol
        ),
        None,
    )
    if row is not None:
        if not row["is_text"] or row["category"] == "secret":
            return {
                "snapshot": selected, "path_id": row["path_id"], "path": row["path"],
                "detail": "content unavailable for this classification",
            }
        text = _blob_text(row, view)
        if text is None:
            return {
                "snapshot": selected, "path_id": row["path_id"], "path": row["path"],
                "detail": "snapshot content unavailable",
            }
        lines = text.splitlines()
        symbols = json.loads(row["symbols_json"])
        preview_end = min(len(lines), 20)
        return {
            "snapshot": selected, "path_id": row["path_id"], "path": row["path"],
            "sha256": row["sha256"], "symbols": symbols[:100],
            "findings": json.loads(row["findings_json"])[:100],
            "preview": {
                "line_start": 1, "line_end": preview_end,
                "text": redact_text("\n".join(lines[:preview_end])[:4000]),
            },
            "truncated": len(lines) > preview_end,
        }
    hits = search(project_name, relative_or_symbol, 10, selected, view=view)
    snippets = []
    for hit in hits:
        hit_row = next(candidate for candidate in indexed if candidate["path"] == hit["path"])
        text = _blob_text(hit_row, view)
        if text is None:
            continue
        lines = text.splitlines()
        start = max(1, hit["line_start"] - context)
        end = min(len(lines), hit["line_end"] + context)
        snippets.append({
            "path_id": hit["path_id"], "path": hit["path"], "line_start": start,
            "line_end": end, "relevance": hit["relevance"], "reason": hit["reason"],
            "sha256": hit_row["sha256"],
            "text": redact_text("\n".join(lines[start - 1:end])[:2000]),
        })
    return {"snapshot": selected, "symbol": relative_or_symbol, "matches": snippets}


def findings(project_name: str, limit: int = 50, snapshot_id: int | None = None) -> list[dict]:
    output = []
    for row in rows(project_name, snapshot_id):
        for item in json.loads(row["findings_json"]):
            output.append({"path": row["path"], **item})
            if len(output) >= limit:
                return output
    return output


def security_scan(project_name: str, limit: int = 50, snapshot_id: int | None = None) -> dict[str, Any]:
    hits: list[dict[str, Any]] = []
    skipped_sensitive = 0
    safe_placeholder = re.compile(
        r"(?i)(example|placeholder|dummy|fake|test[-_ ]?(?:key|token)|changeme|not[-_ ]?real)"
    )
    assignment = re.compile(
        r"(?i)\b(api[_-]?key|token|secret|password|credential)\b\s*[:=]\s*['\"]?([^'\"\s,;#]+)"
    )
    name_only = re.compile(r"(?i)\b(api[_-]?key|token|secret|password|credential)\b")
    env_lookup = re.compile(r"(?i)(?:getenv|environ(?:\.get)?|process\.env)[^\n]*(key|token|secret|password)")
    for row in rows(project_name, snapshot_id):
        if row["category"] == "secret":
            skipped_sensitive += 1
            low = row["path"].lower()
            if re.search(r"\.(?:pem|key|p12)$", low):
                severity = "critical"
                kind = "private_key_file"
            elif ".env.example" in low or ".env.sample" in low:
                severity = "info"
                kind = "environment_template"
            else:
                severity = "info"
                kind = "sensitive_file_not_read"
            hits.append({"path": row["path"], "line": 1, "kind": kind, "severity": severity})
            continue
        if not row["is_text"] or row["size"] > 2_000_000:
            continue
        text = _blob_text(row)
        if text is None:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            kind = severity = None
            if SECRET_VALUE_PATTERNS[0][1].search(line):
                kind, severity = "private_key", "critical"
            elif SECRET_VALUE_PATTERNS[1][1].search(line):
                kind, severity = "aws_access_key", "critical"
            elif env_lookup.search(line):
                kind, severity = "environment_variable_reference", "info"
            else:
                assigned = assignment.search(line)
                if assigned:
                    value = assigned.group(2)
                    if safe_placeholder.search(value):
                        kind, severity = "safe_placeholder", "ignored"
                    elif row["category"] == "test":
                        kind, severity = "fixture_secret_candidate", "warning"
                    elif len(value) >= 20 and len(set(value)) >= 8:
                        kind, severity = "assigned_secret", "critical"
                    else:
                        kind, severity = "suspicious_assignment", "warning"
                elif name_only.search(line):
                    kind, severity = "secret_identifier", "info"
            if kind and severity != "ignored":
                hits.append({
                    "path": row["path"], "line": number,
                    "kind": kind, "severity": severity,
                })
            if len(hits) >= limit:
                break
    counts = {
        severity: sum(item["severity"] == severity for item in hits)
        for severity in ("critical", "warning", "info")
    }
    return {
        "passed": counts["critical"] == 0,
        "finding_count": len(hits),
        "critical_count": counts["critical"],
        "warning_count": counts["warning"],
        "info_count": counts["info"],
        "findings": hits[:limit],
        "sensitive_files_not_read": skipped_sensitive,
    }


def storage(project_name: str, snapshot_id: int | None = None) -> dict[str, Any]:
    selected = current_snapshot_id(project_name) if snapshot_id is None else int(snapshot_id)
    data = rows(project_name, selected)
    by_category: dict[str, dict[str, int]] = {}
    for row in data:
        item = by_category.setdefault(row["category"], {"files": 0, "bytes": 0})
        item["files"] += 1
        item["bytes"] += row["size"]
    largest = sorted(({"path": r["path"], "bytes": r["size"], "category": r["category"]} for r in data), key=lambda x: x["bytes"], reverse=True)[:20]
    by_hash: dict[tuple[str, int], list[str]] = {}
    for row in data:
        if row["size"] and row["sha256"] != "CONTENT_NOT_READ":
            by_hash.setdefault((row["sha256"], row["size"]), []).append(row["path"])
    duplicates = [
        {"bytes_each": size, "wasted_bytes": size * (len(paths) - 1), "paths": paths}
        for (_, size), paths in by_hash.items() if len(paths) > 1
    ]
    duplicates.sort(key=lambda item: item["wasted_bytes"], reverse=True)
    with connect() as db:
        snapshots = db.execute(
            "SELECT * FROM snapshots WHERE project=? AND state='published' ORDER BY id DESC LIMIT 2",
            (project_name,),
        ).fetchall()
        daily = db.execute(
            """SELECT substr(completed_at,1,10) AS day,MIN(total_bytes) AS first_bytes,
                      MAX(total_bytes) AS last_bytes,COUNT(*) AS snapshots
               FROM snapshots WHERE project=? AND state='published'
               GROUP BY substr(completed_at,1,10) ORDER BY day DESC LIMIT 30""",
            (project_name,),
        ).fetchall()
        blob_stats = db.execute(
            """SELECT COUNT(DISTINCT cb.sha256) AS blobs,
                      COALESCE(SUM(cb.byte_count),0) AS bytes
               FROM content_blobs cb WHERE cb.sha256 IN (
                 SELECT DISTINCT sf.blob_sha256 FROM snapshot_files sf
                 JOIN snapshots s ON s.id=sf.snapshot_id
                 WHERE s.project=? AND sf.blob_sha256 IS NOT NULL)""",
            (project_name,),
        ).fetchone()
        retention = db.execute(
            """SELECT s.id,s.completed_at,s.total_bytes FROM snapshots s
               JOIN project_state ps ON ps.project=s.project
               WHERE s.project=? AND s.state IN ('published','failed','superseded')
                 AND s.id<>ps.current_snapshot_id
                 AND s.id NOT IN (SELECT snapshot_id FROM context_packs)
                 AND s.id NOT IN (
                   SELECT snapshot_id FROM tasks WHERE snapshot_id IS NOT NULL
                 )
               ORDER BY s.id""",
            (project_name,),
        ).fetchall()
    growth: dict[str, Any] = {"status": "baseline"}
    if len(snapshots) == 2:
        current, previous = snapshots
        growth = {
            "status": "compared",
            "from_snapshot": previous["id"], "to_snapshot": current["id"],
            "total_bytes_delta": current["total_bytes"] - previous["total_bytes"],
            "database_bytes_delta": current["database_bytes"] - previous["database_bytes"],
            "large_bytes_delta": current["large_bytes"] - previous["large_bytes"],
        }
    return {
        "total_files": len(data), "total_bytes": sum(r["size"] for r in data),
        "by_category": by_category, "largest": largest, "growth": growth,
        "duplicate_groups": duplicates[:20],
        "duplicate_wasted_bytes": sum(item["wasted_bytes"] for item in duplicates),
        "daily_growth": [
            {
                "day": row["day"], "snapshots": row["snapshots"],
                "first_bytes": row["first_bytes"], "last_bytes": row["last_bytes"],
                "bytes_delta": (row["last_bytes"] or 0) - (row["first_bytes"] or 0),
            }
            for row in daily
        ],
        "content_cache": {"blobs": blob_stats["blobs"], "bytes": blob_stats["bytes"]},
        "retention_candidates": [
            {"snapshot": row["id"], "completed_at": row["completed_at"], "bytes": row["total_bytes"]}
            for row in retention[:100]
        ],
        "retention_action": "report_only_requires_explicit_delete_approval",
    }


def git_review(root: Path) -> dict[str, Any]:
    env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
    inspection_failures: list[dict[str, str]] = []

    def run(
        *args: str,
        required: bool = True,
        operation: str | None = None,
    ) -> str:
        try:
            proc = subprocess.run(
                ["git", "--no-optional-locks", "-C", str(root), *args],
                capture_output=True, text=True, timeout=10, env=env,
            )
        except subprocess.TimeoutExpired:
            if required:
                inspection_failures.append({
                    "operation": operation or args[0],
                    "reason": "timeout",
                })
            return ""
        except (OSError, UnicodeError):
            if required:
                inspection_failures.append({
                    "operation": operation or args[0],
                    "reason": "execution_failed",
                })
            return ""
        if proc.returncode != 0:
            if required:
                inspection_failures.append({
                    "operation": operation or args[0],
                    "reason": "command_failed",
                })
            return ""
        return proc.stdout

    status = run("status", "--short", operation="status").splitlines()
    branch = run("branch", "--show-current", operation="branch").strip()
    upstream = run(
        "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}",
        required=False,
    ).strip()
    ahead: int | None = None
    behind: int | None = None
    if upstream:
        counts = run(
            "rev-list", "--left-right", "--count", f"{upstream}...HEAD",
            operation="upstream_comparison",
        ).split()
        if len(counts) == 2 and all(value.isdigit() for value in counts):
            behind, ahead = (int(value) for value in counts)

    def numstat(*args: str) -> list[dict[str, Any]]:
        output = []
        for line in run(
            "diff", *args, "--numstat", operation="diff_numstat",
        ).splitlines()[:200]:
            parts = line.split("\t")
            if len(parts) == 3:
                output.append({
                    "path": parts[2][:500], "added": parts[0], "deleted": parts[1],
                })
        return output

    unstaged = numstat()
    staged = numstat("--cached")
    tracked = [
        line
        for line in run("ls-files", operation="tracked_files").splitlines()
        if line
    ]
    untracked = [
        line
        for line in run(
            "ls-files", "--others", "--exclude-standard",
            operation="untracked_files",
        ).splitlines()
        if line
    ]
    ignored = [
        line for line in run(
            "ls-files", "--others", "--ignored", "--exclude-standard",
            operation="ignored_files",
        ).splitlines() if line
    ]
    secret_findings: list[dict[str, Any]] = []
    diff_scopes: list[tuple[str, tuple[str, ...]]] = [
        ("unstaged", ()), ("staged", ("--cached",)),
    ]
    if upstream and ahead:
        diff_scopes.append(("unpushed", (f"{upstream}..HEAD",)))
    for scope, arguments in diff_scopes:
        patch_text = run(
            "diff", *arguments, "--unified=0", "--no-ext-diff",
            operation=f"{scope}_secret_scan",
        )
        current_path = ""
        added_line = 0
        for line in patch_text.splitlines():
            if line.startswith("+++ b/"):
                current_path = line[6:]
            elif line.startswith("@@"):
                match = re.search(r"\+(\d+)", line)
                added_line = int(match.group(1)) if match else 0
            elif line.startswith("+") and not line.startswith("+++"):
                for kind, pattern in SECRET_VALUE_PATTERNS:
                    if pattern.search(line[1:]):
                        secret_findings.append({
                            "scope": scope, "path": current_path[:500],
                            "line": added_line, "kind": kind, "value_exposed": False,
                        })
                        break
                added_line += 1
    large_untracked = []
    for rel in untracked:
        path = root / rel
        try:
            size = path.stat().st_size
        except OSError:
            continue
        if size >= 10 * 1024 * 1024:
            large_untracked.append({"path": rel[:500], "bytes": size})
    large_unpushed = []
    if upstream and ahead:
        unpushed_paths = run(
            "diff", "--name-only", "-z", "--diff-filter=AM", f"{upstream}..HEAD",
            operation="unpushed_large_file_scan",
        ).split("\0")
        for rel in unpushed_paths:
            if not rel:
                continue
            raw_size = run(
                "cat-file", "-s", f"HEAD:{rel}", required=False,
            ).strip()
            if raw_size.isdigit() and int(raw_size) >= 10 * 1024 * 1024:
                large_unpushed.append({"path": rel[:500], "bytes": int(raw_size)})
    all_changed = [item["path"] for item in staged + unstaged]
    push_blockers: list[str] = []
    if not branch:
        push_blockers.append("detached_head")
    if status:
        push_blockers.append("working_tree_dirty")
    if secret_findings:
        push_blockers.append("secret_findings")
    if large_untracked:
        push_blockers.append("large_untracked_files")
    if large_unpushed:
        push_blockers.append("large_unpushed_files")
    if inspection_failures:
        push_blockers.append("git_inspection_failed")
    if not upstream:
        push_blockers.append("upstream_missing")
    elif ahead is None or behind is None:
        push_blockers.append("upstream_comparison_failed")
    else:
        if behind:
            push_blockers.append("behind_upstream")
        if not ahead:
            push_blockers.append("no_unpushed_commits")
    return {
        "read_only": True, "dirty_entries": len(status), "status": status[:50],
        "branch": branch or None, "upstream": upstream or None,
        "ahead": ahead, "behind": behind, "remote_refresh_performed": False,
        "push_readiness_scope": "local_tracking_ref_only",
        "tracked_count": len(tracked), "untracked_count": len(untracked),
        "ignored_count": len(ignored), "untracked_sample": untracked[:50],
        "ignored_sample": ignored[:20], "unstaged": unstaged, "staged": staged,
        "secret_findings": secret_findings[:50],
        "large_untracked": large_untracked[:20],
        "large_unpushed": large_unpushed[:20],
        "suggested_groups": _commit_groups(all_changed),
        "ownership": "unknown_without_task_provenance",
        "push_ready": not push_blockers,
        "push_blockers": push_blockers,
        "inspection_failures": inspection_failures[:20],
        "warning": "remote is not refreshed; commit/push are intentionally unavailable",
    }


def _commit_groups(paths: list[str]) -> list[dict]:
    groups: dict[str, list[str]] = {}
    for path in paths:
        top = path.split("/", 1)[0]
        groups.setdefault(top, []).append(path)
    return [{"group": name, "paths": items} for name, items in sorted(groups.items())]
