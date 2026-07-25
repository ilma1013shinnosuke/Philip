from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from .analysis import build_graph
from .reports import _blob_text, rows
from .store import current_snapshot_id

MAX_FINDINGS = 100
_CODE_REF = re.compile(r"`([A-Za-z_][\w.]*)\(\)`")
_PATH_REF = re.compile(r"`([^`\n]+\.(?:py|ts|tsx|js|jsx|toml|ya?ml|json))`")


def review_consistency(
    project: str, snapshot_id: int | None = None
) -> dict[str, Any]:
    selected = current_snapshot_id(project) if snapshot_id is None else int(snapshot_id)
    graph = build_graph(project, selected)
    indexed = list(rows(project, selected))
    paths = {row["path"] for row in indexed}
    symbols = {
        symbol
        for file in graph["files"]
        for symbol in file.get("symbols", [])
    }
    findings: list[dict[str, Any]] = []
    for row in indexed:
        if row["category"] != "document":
            continue
        text = _blob_text(row)
        if text is None:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            for symbol in _CODE_REF.findall(line):
                leaf = symbol.rsplit(".", 1)[-1]
                if leaf not in symbols and len(findings) < MAX_FINDINGS:
                    findings.append({
                        "kind": "documented_symbol_missing", "document": row["path"],
                        "line": number, "reference": symbol,
                    })
            for path in _PATH_REF.findall(line):
                if path not in paths and len(findings) < MAX_FINDINGS:
                    findings.append({
                        "kind": "documented_path_missing", "document": row["path"],
                        "line": number, "reference": path,
                    })

    incoming: dict[str, int] = defaultdict(int)
    for edge in graph["edges"]:
        if edge["kind"] in {"import", "test"}:
            incoming[edge["to"]] += 1
    entry_names = {
        "__init__.py", "__main__.py", "main.py", "app.py", "cli.py", "index.ts",
        "index.js", "page.tsx", "route.ts",
    }
    deletion_candidates = []
    for file in graph["files"]:
        path = file["path"]
        if (
            file["is_test"] or path.rsplit("/", 1)[-1] in entry_names
            or incoming[path] or file["boundary_hints"]
        ):
            continue
        if file["language"] and file["symbols"]:
            deletion_candidates.append({
                "path": path, "reason": "no indexed incoming import_or_test_edge",
                "symbols": file["symbols"][:10], "confidence": "low",
                "requires_manual_review": True,
            })
    fixture_files = [
        path for path in paths
        if "/fixture" in "/" + path.lower() or path.lower().startswith("fixtures/")
    ]
    test_paths = {file["path"] for file in graph["files"] if file["is_test"]}
    fixture_checks = []
    for fixture in fixture_files[:100]:
        stem = fixture.rsplit("/", 1)[-1].split(".", 1)[0].lower()
        related = sorted(path for path in test_paths if stem in path.lower())
        fixture_checks.append({
            "fixture": fixture, "related_tests": related[:10],
            "status": "matched_by_name" if related else "unverified",
        })
    return {
        "project": project, "snapshot": selected,
        "documentation_findings": findings,
        "deletion_candidates": deletion_candidates[:MAX_FINDINGS],
        "fixture_checks": fixture_checks,
        "limitations": [
            "static import resolution is approximate",
            "deletion candidates are never deleted automatically",
        ],
        "truncated": len(findings) >= MAX_FINDINGS or len(deletion_candidates) > MAX_FINDINGS,
    }
