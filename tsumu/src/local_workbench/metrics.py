from __future__ import annotations

import json
from typing import Any

from .store import connect


def metrics_report(project: str, limit: int = 100) -> dict[str, Any]:
    bounded = max(1, min(int(limit), 1000))
    with connect() as db:
        snapshots = db.execute(
            "SELECT * FROM snapshots WHERE project=? AND state='published' "
            "ORDER BY id DESC LIMIT ?",
            (project, bounded),
        ).fetchall()
        packs = db.execute(
            "SELECT * FROM context_packs WHERE project=? ORDER BY created_at DESC LIMIT ?",
            (project, bounded),
        ).fetchall()
        task_columns = {
            row["name"] for row in db.execute("PRAGMA table_info(tasks)").fetchall()
        }
        tasks = db.execute(
            "SELECT * FROM tasks WHERE project=? ORDER BY created_at DESC LIMIT ?",
            (project, bounded),
        ).fetchall() if task_columns else []
        index_runs = db.execute(
            "SELECT summary_json,duration_ms FROM runs WHERE project=? AND kind='index' "
            "ORDER BY id DESC LIMIT ?",
            (project, bounded),
        ).fetchall()
        session_count = db.execute(
            "SELECT COUNT(*) AS n FROM context_sessions WHERE project=?", (project,)
        ).fetchone()["n"]
        session_evidence = db.execute(
            """SELECT COUNT(*) AS evidence_count,COALESCE(SUM(reuse_count),0) AS reuse_count
               FROM session_evidence WHERE project=?""",
            (project,),
        ).fetchone()
    snapshot_metrics = [json.loads(row["metrics_json"] or "{}") for row in snapshots]
    files_scanned = sum(item.get("files_scanned", 0) for item in snapshot_metrics)
    cache_hits = sum(item.get("cache_hits", 0) for item in snapshot_metrics)
    candidate_bytes = sum(row["candidate_bytes"] for row in packs)
    selected_bytes = sum(row["selected_bytes"] for row in packs)
    transmitted_bytes = sum(row["transmitted_bytes"] for row in packs)
    task_states: dict[str, int] = {}
    retries = 0
    for row in tasks:
        task_states[row["state"]] = task_states.get(row["state"], 0) + 1
        if "retry_count" in row.keys():
            retries += int(row["retry_count"] or 0)
    durations = [
        int(item.get("duration_ms", 0)) for item in snapshot_metrics
        if item.get("duration_ms") is not None
    ]
    run_summaries = [json.loads(row["summary_json"] or "{}") for row in index_runs]
    avoided = sum(int(item.get("publication_avoided", 0)) for item in run_summaries)
    reused_runs = [item for item in run_summaries if item.get("snapshot_reused")]
    files_scanned += sum(int(item.get("files_scanned", 0)) for item in reused_runs)
    cache_hits += sum(int(item.get("cache_hits", 0)) for item in reused_runs)
    pack_payloads = [json.loads(row["payload_json"] or "{}") for row in packs]
    session_suppressed = sum(
        int((payload.get("session") or {}).get("already_sent_count", 0))
        for payload in pack_payloads
    )
    return {
        "project": project,
        "snapshots_measured": len(snapshots),
        "context_packs_measured": len(packs),
        "candidate_bytes": candidate_bytes,
        "selected_context_bytes": selected_bytes,
        "transmitted_context_bytes": transmitted_bytes,
        "estimated_transmitted_tokens": (transmitted_bytes + 3) // 4,
        "selection_savings_bytes": max(0, candidate_bytes - selected_bytes),
        "transmission_savings_bytes": max(0, candidate_bytes - transmitted_bytes),
        "cache_hit_rate": round(cache_hits / files_scanned, 4) if files_scanned else 0,
        "reused_files": cache_hits,
        "files_scanned": files_scanned,
        "additional_retrievals": max(0, len(packs) - 1),
        "snapshot_reuse": {
            "count": avoided,
            "avoided_publications": avoided,
            "index_runs_measured": len(index_runs),
            "duration_ms": sum(int(row["duration_ms"]) for row in index_runs),
        },
        "session_context": {
            "sessions": int(session_count),
            "unique_evidence": int(session_evidence["evidence_count"]),
            "ledger_reuse_count": int(session_evidence["reuse_count"]),
            "suppressed_evidence": session_suppressed,
        },
        "task_states": task_states,
        "task_retries": retries,
        "snapshot_duration_ms": {
            "total": sum(durations),
            "average": round(sum(durations) / len(durations), 2) if durations else 0,
            "maximum": max(durations, default=0),
        },
    }
