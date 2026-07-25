"""Bounded, local project memory and reproducible (non-executing) research recipes."""
from __future__ import annotations

import json
import re
import shlex
import uuid
from datetime import datetime, timezone
from pathlib import PurePath
from typing import Any

from .reports import redact_text
from .store import connect

MEMORY_KINDS = frozenset({"decision", "naming", "prohibition", "incident"})
READ_ONLY_COMMANDS = frozenset({"cat", "find", "git", "grep", "head", "ls", "pwd", "rg", "sed", "tail", "wc"})
READ_ONLY_GIT = frozenset({"branch", "diff", "grep", "log", "ls-files", "rev-parse", "show", "status"})
MAX_TITLE = 200
MAX_BODY = 16_000
MAX_SCOPE = 500
MAX_EVIDENCE_JSON = 12_000
MAX_RECIPE_JSON = 16_000
MAX_STEPS = 50

SCHEMA = """
CREATE TABLE IF NOT EXISTS project_memories (
  id TEXT PRIMARY KEY, project TEXT NOT NULL, kind TEXT NOT NULL, title TEXT NOT NULL,
  body TEXT NOT NULL, scope TEXT NOT NULL, snapshot_id INTEGER, confidence REAL NOT NULL,
  expires_at TEXT, superseded_by TEXT, evidence_json TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS project_memories_project_created
  ON project_memories(project, created_at DESC);
CREATE TABLE IF NOT EXISTS research_recipes (
  id TEXT PRIMARY KEY, project TEXT NOT NULL, name TEXT NOT NULL, steps_json TEXT NOT NULL,
  policy_version TEXT NOT NULL, tool_version TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS research_recipes_project_created
  ON research_recipes(project, created_at DESC);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _db():
    db = connect()
    db.executescript(SCHEMA)
    return db


def _bounded(value: Any, name: str, maximum: int, *, empty: bool = False) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} must be text")
    value = value.strip()
    if (not value and not empty) or len(value.encode("utf-8")) > maximum:
        raise ValueError(f"invalid {name}")
    return value


def _project(db: Any, project: str) -> None:
    if db.execute("SELECT 1 FROM projects WHERE name=?", (project,)).fetchone() is None:
        raise ValueError(f"unknown project: {project}")


def _path(value: str) -> None:
    if "\x00" in value or len(value) > 1000:
        raise ValueError("invalid evidence path")
    path = PurePath(value)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("evidence paths must be project-relative")


def _evidence(value: Any) -> str:
    if value is None:
        value = []
    if not isinstance(value, (list, dict)):
        raise ValueError("evidence must be a JSON object or list")

    def visit(item: Any, key: str = "") -> None:
        if isinstance(item, dict):
            if len(item) > 50:
                raise ValueError("evidence is too large")
            for child_key, child in item.items():
                if not isinstance(child_key, str):
                    raise ValueError("evidence keys must be text")
                visit(child, child_key)
        elif isinstance(item, list):
            if len(item) > 100:
                raise ValueError("evidence is too large")
            for child in item:
                visit(child, key)
        elif not isinstance(item, (str, int, float, bool, type(None))):
            raise ValueError("evidence must contain JSON values")
        elif isinstance(item, str) and key.lower() in {"path", "file", "filename", "source_path"}:
            _path(item)

    visit(value)
    encoded = json.dumps(value, separators=(",", ":"), ensure_ascii=False)
    if len(encoded.encode("utf-8")) > MAX_EVIDENCE_JSON:
        raise ValueError("evidence is too large")
    return redact_text(encoded)


def _memory(row: Any, current_snapshot: int | None = None) -> dict[str, Any]:
    result = dict(row)
    result["evidence"] = json.loads(result.pop("evidence_json"))
    result["confidence"] = float(result["confidence"])
    expired = bool(result["expires_at"] and result["expires_at"] <= _now())
    snapshot_stale = bool(
        result["snapshot_id"] is not None
        and current_snapshot is not None
        and int(result["snapshot_id"]) != current_snapshot
    )
    result["stale"] = expired or snapshot_stale or result["superseded_by"] is not None
    return result


def save_memory(project: str, kind: str, title: str, body: str, *, scope: str = "",
                snapshot_id: int | None = None, confidence: float = 1.0,
                expires_at: str | None = None, evidence: Any = None) -> dict[str, Any]:
    if kind not in MEMORY_KINDS:
        raise ValueError("invalid memory kind")
    title = _bounded(title, "title", MAX_TITLE)
    body = redact_text(_bounded(body, "body", MAX_BODY))
    scope = _bounded(scope, "scope", MAX_SCOPE, empty=True)
    if not isinstance(confidence, (int, float)) or isinstance(confidence, bool) or not 0 <= confidence <= 1:
        raise ValueError("confidence must be between 0 and 1")
    if expires_at is not None:
        expires_at = _bounded(expires_at, "expires_at", 64)
        try:
            datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("expires_at must be ISO-8601") from exc
    memory_id, created = uuid.uuid4().hex, _now()
    with _db() as db:
        _project(db, project)
        if snapshot_id is not None and db.execute(
            "SELECT 1 FROM snapshots WHERE id=? AND project=? AND state='published'",
            (snapshot_id, project),
        ).fetchone() is None:
            raise ValueError("snapshot is not published for project")
        db.execute(
            """INSERT INTO project_memories VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            (memory_id, project, kind, title, body, scope, snapshot_id, float(confidence),
             expires_at, None, _evidence(evidence), created),
        )
    return get_memory(project, memory_id)


def get_memory(project: str, memory_id: str) -> dict[str, Any]:
    with _db() as db:
        row = db.execute("SELECT * FROM project_memories WHERE project=? AND id=?",
                         (project, memory_id)).fetchone()
        state = db.execute("SELECT current_snapshot_id FROM project_state WHERE project=?",
                           (project,)).fetchone()
    if row is None:
        raise ValueError("unknown memory")
    return _memory(row, state["current_snapshot_id"] if state else None)


def list_memories(project: str, *, kind: str | None = None, include_stale: bool = False,
                  limit: int = 100) -> list[dict[str, Any]]:
    if kind is not None and kind not in MEMORY_KINDS:
        raise ValueError("invalid memory kind")
    if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 200:
        raise ValueError("limit must be between 1 and 200")
    with _db() as db:
        _project(db, project)
        rows = db.execute(
            "SELECT * FROM project_memories WHERE project=? AND (? IS NULL OR kind=?) "
            "ORDER BY created_at DESC,id DESC LIMIT ?",
            (project, kind, kind, limit),
        ).fetchall()
        state = db.execute("SELECT current_snapshot_id FROM project_state WHERE project=?",
                           (project,)).fetchone()
    values = [_memory(row, state["current_snapshot_id"] if state else None) for row in rows]
    return values if include_stale else [value for value in values if not value["stale"]]


def search_memories(project: str, query: str, *, include_stale: bool = False,
                    limit: int = 50) -> list[dict[str, Any]]:
    query = _bounded(query, "query", 500).lower()
    terms = re.findall(r"[\w.-]+", query)
    values = list_memories(project, include_stale=include_stale, limit=200)
    matches = [value for value in values if all(
        term in f"{value['title']} {value['body']} {value['scope']}".lower() for term in terms
    )]
    return matches[:max(1, min(int(limit), 100))]


def supersede_memory(project: str, memory_id: str, superseded_by: str) -> dict[str, Any]:
    if memory_id == superseded_by:
        raise ValueError("memory cannot supersede itself")
    with _db() as db:
        for value in (memory_id, superseded_by):
            if db.execute("SELECT 1 FROM project_memories WHERE project=? AND id=?",
                          (project, value)).fetchone() is None:
                raise ValueError("unknown memory")
        db.execute("UPDATE project_memories SET superseded_by=? WHERE project=? AND id=?",
                   (superseded_by, project, memory_id))
    return get_memory(project, memory_id)


def _validate_steps(steps: Any) -> str:
    if not isinstance(steps, list) or not steps or len(steps) > MAX_STEPS:
        raise ValueError("steps must be a non-empty bounded list")
    clean = []
    for step in steps:
        if isinstance(step, str):
            if re.search(r"[|;&><`$()\n\r]", step):
                raise ValueError("shell syntax is not allowed")
            argv = shlex.split(step)
            clean.append({"argv": argv})
        elif isinstance(step, dict) and set(step) <= {"argv", "note"} and isinstance(step.get("argv"), list):
            argv = step["argv"]
            clean.append({"argv": argv, **({"note": _bounded(step["note"], "note", 500)} if "note" in step else {})})
        else:
            raise ValueError("each step must contain argv")
        if not argv or len(argv) > 30 or not all(isinstance(arg, str) and 0 < len(arg) <= 1000 for arg in argv):
            raise ValueError("invalid recipe argv")
        if argv[0] not in READ_ONLY_COMMANDS:
            raise ValueError("command is not read-only")
        if argv[0] == "git" and (len(argv) < 2 or argv[1] not in READ_ONLY_GIT):
            raise ValueError("git command is not read-only")
    encoded = json.dumps(clean, separators=(",", ":"), ensure_ascii=False)
    if len(encoded.encode()) > MAX_RECIPE_JSON:
        raise ValueError("recipe is too large")
    return encoded


def save_recipe(project: str, name: str, steps: Any, *, policy_version: str = "1",
                tool_version: str = "1") -> dict[str, Any]:
    recipe_id, created = uuid.uuid4().hex, _now()
    with _db() as db:
        _project(db, project)
        db.execute("INSERT INTO research_recipes VALUES(?,?,?,?,?,?,?)", (
            recipe_id, project, _bounded(name, "name", 200), _validate_steps(steps),
            _bounded(policy_version, "policy_version", 100),
            _bounded(tool_version, "tool_version", 100), created,
        ))
    return get_recipe(project, recipe_id)


def _recipe(row: Any) -> dict[str, Any]:
    value = dict(row)
    value["steps"] = json.loads(value.pop("steps_json"))
    return value


def get_recipe(project: str, recipe_id: str) -> dict[str, Any]:
    with _db() as db:
        row = db.execute("SELECT * FROM research_recipes WHERE project=? AND id=?",
                         (project, recipe_id)).fetchone()
    if row is None:
        raise ValueError("unknown recipe")
    return _recipe(row)


def list_recipes(project: str, *, limit: int = 100) -> list[dict[str, Any]]:
    if not isinstance(limit, int) or not 1 <= limit <= 200:
        raise ValueError("invalid limit")
    with _db() as db:
        _project(db, project)
        rows = db.execute("SELECT * FROM research_recipes WHERE project=? "
                          "ORDER BY created_at DESC,id DESC LIMIT ?", (project, limit)).fetchall()
    return [_recipe(row) for row in rows]


def replay_plan(project: str, recipe_id: str) -> dict[str, Any]:
    """Return a validated plan. Deliberately never starts a subprocess."""
    recipe = get_recipe(project, recipe_id)
    return {
        "recipe_id": recipe["id"], "project": project, "name": recipe["name"],
        "steps": recipe["steps"], "policy_version": recipe["policy_version"],
        "tool_version": recipe["tool_version"], "execution": "not_started",
    }
