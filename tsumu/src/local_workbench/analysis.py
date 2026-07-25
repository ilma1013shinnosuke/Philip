"""Small, snapshot-only dependency and code-shape analysis.

This is deliberately an approximation.  Its useful property is repeatability:
all input comes from the immutable rows and blobs belonging to one published
snapshot, never from the project's working tree.
"""
from __future__ import annotations

import ast
import json
import posixpath
import re
from collections import defaultdict
from typing import Any

from . import reports
from .store import current_snapshot_id

MAX_FILES = 500
MAX_EDGES = 2_000
MAX_ITEMS_PER_FILE = 100
MAX_IMPACTED = 200

_JS_EXTENSIONS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
_CODE_EXTENSIONS = (".py",) + _JS_EXTENSIONS
_BOUNDARY_WORDS = ("adapter", "storage", "decision", "execution")


def _unique(values: list[str], limit: int = MAX_ITEMS_PER_FILE) -> list[str]:
    return list(dict.fromkeys(values))[:limit]


def _python_shape(text: str) -> tuple[list[str], list[str], list[str]]:
    symbols: list[str] = []
    imports: list[str] = []
    calls: list[str] = []
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return symbols, imports, calls
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            symbols.append(node.name)
        elif isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            prefix = "." * node.level + (node.module or "")
            imports.append(prefix)
        elif isinstance(node, ast.Call):
            target = node.func
            if isinstance(target, ast.Name):
                calls.append(target.id)
            elif isinstance(target, ast.Attribute):
                calls.append(target.attr)
    return _unique(symbols), _unique(imports), _unique(calls)


_JS_IMPORT = re.compile(
    r"""(?mx)
    (?:\b(?:import|export)\b[^\n;]*?\bfrom\s*|\bimport\s*|\brequire\s*\()
    \s*['"]([^'"]+)['"]
    """
)
_JS_SYMBOL = re.compile(
    r"\b(?:export\s+)?(?:async\s+)?(?:function|class|interface|type|enum)\s+([A-Za-z_$][\w$]*)"
    r"|\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>"
)
_JS_CALL = re.compile(r"\b([A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)\s*\(")
_JS_CALL_KEYWORDS = {"if", "for", "while", "switch", "catch", "function", "constructor"}


def _javascript_shape(text: str) -> tuple[list[str], list[str], list[str]]:
    symbols = [a or b for a, b in _JS_SYMBOL.findall(text)]
    imports = _JS_IMPORT.findall(text)
    calls = [
        match.rsplit(".", 1)[-1]
        for match in _JS_CALL.findall(text)
        if match.rsplit(".", 1)[-1] not in _JS_CALL_KEYWORDS
    ]
    return _unique(symbols), _unique(imports), _unique(calls)


def _resolve_import(source: str, specifier: str, paths: set[str]) -> str | None:
    """Resolve only imports demonstrably internal to this snapshot."""
    if source.endswith(".py"):
        dots = len(specifier) - len(specifier.lstrip("."))
        module = specifier[dots:]
        if dots:
            base = posixpath.dirname(source)
            for _ in range(max(0, dots - 1)):
                base = posixpath.dirname(base)
            stem = posixpath.join(base, module.replace(".", "/"))
        else:
            stem = module.replace(".", "/")
        candidates = (stem + ".py", posixpath.join(stem, "__init__.py"))
    else:
        if not specifier.startswith("."):
            return None
        stem = posixpath.normpath(posixpath.join(posixpath.dirname(source), specifier))
        candidates = (
            stem,
            *(stem + ext for ext in _JS_EXTENSIONS),
            *(posixpath.join(stem, "index" + ext) for ext in _JS_EXTENSIONS),
        )
    return next((candidate for candidate in candidates if candidate in paths), None)


def _is_test(path: str) -> bool:
    name = posixpath.basename(path).lower()
    return (
        "/test" in "/" + path.lower()
        or name.startswith("test_")
        or any(token in name for token in (".test.", ".spec.", "_test."))
    )


def _test_subject(path: str, paths: set[str]) -> str | None:
    directory, name = posixpath.split(path)
    stem, ext = posixpath.splitext(name)
    for prefix in ("test_",):
        if stem.startswith(prefix):
            stem = stem[len(prefix):]
    for suffix in ("_test", ".test", ".spec"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
    candidates = [posixpath.join(directory, stem + ext)]
    if posixpath.basename(directory).lower() in {"test", "tests", "__tests__"}:
        parent = posixpath.dirname(directory)
        candidates.extend(
            posixpath.join(parent, stem + candidate_ext)
            for candidate_ext in _CODE_EXTENSIONS
        )
    return next((candidate for candidate in candidates if candidate in paths and candidate != path), None)


def _cycles(paths: list[str], adjacency: dict[str, set[str]]) -> list[list[str]]:
    index = 0
    stack: list[str] = []
    on_stack: set[str] = set()
    indices: dict[str, int] = {}
    low: dict[str, int] = {}
    found: list[list[str]] = []

    def visit(node: str) -> None:
        nonlocal index
        indices[node] = low[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)
        for target in sorted(adjacency.get(node, ())):
            if target not in indices:
                visit(target)
                low[node] = min(low[node], low[target])
            elif target in on_stack:
                low[node] = min(low[node], indices[target])
        if low[node] == indices[node]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == node:
                    break
            if len(component) > 1 or node in adjacency.get(node, set()):
                found.append(sorted(component))

    for path in paths:
        if path not in indices:
            visit(path)
    return sorted(found)[:100]


def build_graph(project: str, snapshot_id: int | None = None) -> dict[str, Any]:
    selected = current_snapshot_id(project) if snapshot_id is None else int(snapshot_id)
    snapshot_rows = list(reports.rows(project, selected))
    truncated = len(snapshot_rows) > MAX_FILES
    snapshot_rows = snapshot_rows[:MAX_FILES]
    paths = {row["path"] for row in snapshot_rows}
    files: list[dict[str, Any]] = []
    imports_by_path: dict[str, list[str]] = {}

    for row in snapshot_rows:
        path = row["path"]
        ext = posixpath.splitext(path)[1].lower()
        text = reports._blob_text(row) if row["content_read"] and row["is_text"] else None
        symbols: list[str] = []
        imports: list[str] = []
        calls: list[str] = []
        if text is not None and ext == ".py":
            symbols, imports, calls = _python_shape(text)
        elif text is not None and ext in _JS_EXTENSIONS:
            symbols, imports, calls = _javascript_shape(text)
        imports_by_path[path] = imports
        findings = json.loads(row["findings_json"])[:MAX_ITEMS_PER_FILE]
        todos = []
        if text is not None:
            todos = [
                {"line": number, "text": match.group(1).strip()[:160]}
                for number, line in enumerate(text.splitlines(), 1)
                if (match := re.search(r"\b(?:TODO|FIXME|XXX)\b[:\s-]*(.*)", line, re.I))
            ][:MAX_ITEMS_PER_FILE]
        lower_parts = set(re.split(r"[/_.-]+", path.lower()))
        boundaries = [word for word in _BOUNDARY_WORDS if word in lower_parts]
        files.append({
            "path": path,
            "sha256": row["sha256"],
            "language": "python" if ext == ".py" else "typescript/javascript" if ext in _JS_EXTENSIONS else None,
            "symbols": symbols,
            "imports": imports,
            "calls": calls,
            "findings": findings,
            "todos": todos,
            "boundary_hints": boundaries,
            "is_test": _is_test(path),
        })

    edges: list[dict[str, str]] = []
    adjacency: dict[str, set[str]] = defaultdict(set)
    seen_edges: set[tuple[str, str, str]] = set()

    def add_edge(source: str, target: str, kind: str, reason: str) -> None:
        nonlocal truncated
        key = (source, target, kind)
        if key in seen_edges:
            return
        if len(edges) >= MAX_EDGES:
            truncated = True
            return
        seen_edges.add(key)
        edges.append({"from": source, "to": target, "kind": kind, "reason": reason})
        if kind == "import":
            adjacency[source].add(target)

    for source, imports in imports_by_path.items():
        for specifier in imports:
            target = _resolve_import(source, specifier, paths)
            if target:
                add_edge(source, target, "import", specifier)
    for source in sorted(paths):
        if _is_test(source):
            target = _test_subject(source, paths)
            if target:
                add_edge(source, target, "test", "filename association")

    hashes: dict[str, list[str]] = defaultdict(list)
    for item in files:
        if item["sha256"] != "CONTENT_NOT_READ":
            hashes[item["sha256"]].append(item["path"])
    duplicates = [
        {"sha256": digest, "paths": sorted(group)}
        for digest, group in sorted(hashes.items())
        if len(group) > 1
    ][:100]
    edges.sort(key=lambda item: (item["from"], item["to"], item["kind"]))
    return {
        "project": project,
        "snapshot": selected,
        "files": files,
        "edges": edges,
        "cycles": _cycles(sorted(paths), adjacency),
        "duplicate_content": duplicates,
        "summary": {"files": len(files), "edges": len(edges), "cycles": len(_cycles(sorted(paths), adjacency))},
        "truncated": truncated,
    }


def affected(project: str, changed_paths: list[str], snapshot_id: int) -> dict[str, Any]:
    graph = build_graph(project, snapshot_id)
    known = {item["path"] for item in graph["files"]}
    reasons: dict[str, list[str]] = defaultdict(list)
    queue: list[str] = []
    for path in dict.fromkeys(changed_paths):
        if path in known:
            reasons[path].append("changed")
            queue.append(path)

    reverse: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for edge in graph["edges"]:
        reverse[edge["to"]].append((edge["from"], edge["kind"]))
    cursor = 0
    while cursor < len(queue) and len(reasons) < MAX_IMPACTED:
        target = queue[cursor]
        cursor += 1
        for source, kind in sorted(reverse.get(target, ())):
            reason = f"{kind} dependency on {target}"
            if reason not in reasons[source]:
                reasons[source].append(reason)
            if source not in queue:
                queue.append(source)

    impacted = [
        {"path": path, "reasons": reasons[path][:10]}
        for path in queue[:MAX_IMPACTED]
    ]
    return {
        "project": project,
        "snapshot": int(snapshot_id),
        "changed_paths": list(dict.fromkeys(changed_paths))[:MAX_IMPACTED],
        "impacted": impacted,
        "truncated": graph["truncated"] or len(queue) > MAX_IMPACTED,
    }
