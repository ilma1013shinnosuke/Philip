"""Deterministic cross-project status and conflict summary."""

from __future__ import annotations

from typing import Any

_STATES = {
    "ready", "running", "waiting", "blocked", "succeeded", "failed",
}
_RESOURCES = {"light", "heavy"}


def summarize_projects(records: list[dict[str, Any]]) -> dict[str, Any]:
    if not isinstance(records, list) or len(records) > 50:
        raise ValueError("project states must be a list of at most 50 records")
    normalized = []
    names = set()
    for record in records:
        if not isinstance(record, dict) or set(record) != {
            "project", "state", "priority", "targets", "resource"
        }:
            raise ValueError("project state contains invalid fields")
        name = record["project"]
        if (
            not isinstance(name, str)
            or not name
            or len(name) > 100
            or name in names
        ):
            raise ValueError("project names must be unique and short")
        names.add(name)
        state = record["state"]
        resource = record["resource"]
        priority = record["priority"]
        targets = record["targets"]
        if state not in _STATES or resource not in _RESOURCES:
            raise ValueError("unknown project state or resource class")
        if isinstance(priority, bool) or not isinstance(priority, int):
            raise ValueError("priority must be an integer")
        if (
            not isinstance(targets, list)
            or len(targets) > 50
            or any(not isinstance(item, str) or not item for item in targets)
        ):
            raise ValueError("targets must be short string lists")
        normalized.append({
            "project": name,
            "state": state,
            "priority": priority,
            "targets": sorted(set(targets)),
            "resource": resource,
        })
    normalized.sort(
        key=lambda item: (-item["priority"], item["project"].casefold())
    )
    target_owners: dict[str, list[str]] = {}
    for item in normalized:
        if item["state"] in {"succeeded", "failed"}:
            continue
        for target in item["targets"]:
            target_owners.setdefault(target, []).append(item["project"])
    conflicts = [
        {"kind": "shared_target", "target": target, "projects": sorted(owners)}
        for target, owners in sorted(target_owners.items())
        if len(owners) > 1
    ]
    active_heavy = [
        item["project"] for item in normalized
        if item["resource"] == "heavy" and item["state"] == "running"
    ]
    if len(active_heavy) > 1:
        conflicts.append({
            "kind": "concurrent_heavy_load",
            "projects": sorted(active_heavy),
        })
    return {
        "projects": normalized,
        "counts": {
            state: sum(item["state"] == state for item in normalized)
            for state in sorted(_STATES)
        },
        "conflicts": conflicts,
        "safe_to_start_next_heavy_task": not active_heavy,
        "human_decision_required": bool(conflicts),
        "execution_started": False,
    }
