from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from . import __version__
from .reports import _blob_text, redact_text, rows, search
from .snapshot_view import SnapshotView
from .store import connect, current_snapshot_id, project as project_row, record_run, snapshot_row

PACK_SCHEMA_VERSION = "1.1"
BUILDER_VERSION = "context-builder-v1"
RANKER_VERSION = "local-ranker-v2"
POLICY_VERSION = "safe-read-v1"
PLUGIN_VERSION = "core-v1"
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")


class TokenEstimator(Protocol):
    name: str
    version: str

    def estimate(self, content: bytes) -> int: ...


@dataclass(frozen=True)
class BytesDivFourEstimator:
    name: str = "bytes_div4"
    version: str = "1"

    def estimate(self, content: bytes) -> int:
        return (len(content) + 3) // 4


_ESTIMATORS: dict[str, TokenEstimator] = {"bytes_div4": BytesDivFourEstimator()}


def register_token_estimator(estimator: TokenEstimator) -> None:
    if not estimator.name or not estimator.version:
        raise ValueError("token estimator requires name and version")
    _ESTIMATORS[estimator.name] = estimator


def session_status(project: str, session_id: str) -> dict[str, Any]:
    if not SESSION_ID_RE.fullmatch(session_id):
        raise ValueError("session id must be 1-128 safe identifier characters")
    with connect() as db:
        session = db.execute(
            "SELECT * FROM context_sessions WHERE session_id=? AND project=?",
            (session_id, project),
        ).fetchone()
        if session is None:
            raise ValueError(f"unknown context session: {session_id}")
        evidence = db.execute(
            """SELECT COUNT(*) AS evidence_count,
                      COALESCE(SUM(reuse_count),0) AS reuse_count
               FROM session_evidence WHERE session_id=? AND project=?""",
            (session_id, project),
        ).fetchone()
    return {
        "session_id": session_id,
        "project": project,
        "last_pack_id": session["last_pack_id"],
        "evidence_count": int(evidence["evidence_count"]),
        "reuse_count": int(evidence["reuse_count"]),
        "updated_at": session["updated_at"],
        "read_only": True,
    }


def _canonical(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")


def _normalized_question(question: str) -> str:
    return " ".join(question.strip().lower().split())


def _cache_key(
    project: str,
    snapshot_id: int,
    manifest_hash: str,
    question: str,
    budget: int,
    estimator: TokenEstimator,
    base_pack_id: str | None,
    session_id: str | None,
    session_digest: str | None,
) -> str:
    material = {
        "schema": PACK_SCHEMA_VERSION,
        "project": project,
        "snapshot": snapshot_id,
        "manifest": manifest_hash,
        "question": _normalized_question(question),
        "budget": budget,
        "estimator": [estimator.name, estimator.version],
        "builder": BUILDER_VERSION,
        "ranker": RANKER_VERSION,
        "policy": POLICY_VERSION,
        "plugin": PLUGIN_VERSION,
        "tool": __version__,
        "base_pack_id": base_pack_id,
        "session_id": session_id,
        "session_digest": session_digest,
    }
    return hashlib.sha256(_canonical(material)).hexdigest()


def _adaptive_budget(question: str, ceiling: int) -> tuple[int, str]:
    terms = re.findall(r"[A-Za-z0-9_.-]+|[\u3040-\u30ff\u3400-\u9fff]+", question)
    cross_cutting = bool(re.search(
        r"(?i)\b(architecture|design|impact|security|migration|refactor|all|across)\b|"
        r"(設計|影響|全体|横断|移行|安全|リファクタ)",
        question,
    ))
    if len(terms) <= 3 and not cross_cutting:
        selected, reason = 2_400, "focused_query"
    elif len(terms) <= 7 and not cross_cutting:
        selected, reason = 5_000, "multi_term_query"
    else:
        selected, reason = 8_000, "cross_cutting_query"
    return max(700, min(int(ceiling), selected)), reason


def _session_state(
    session_id: str | None, project: str
) -> tuple[str | None, dict[str, str], str | None]:
    if session_id is None:
        return None, {}, None
    if not SESSION_ID_RE.fullmatch(session_id):
        raise ValueError("session id must be 1-128 safe identifier characters")
    with connect() as db:
        session = db.execute(
            "SELECT last_pack_id FROM context_sessions WHERE session_id=? AND project=?",
            (session_id, project),
        ).fetchone()
        evidence = db.execute(
            "SELECT evidence_key,content_hash FROM session_evidence "
            "WHERE session_id=? AND project=? ORDER BY evidence_key",
            (session_id, project),
        ).fetchall()
    ledger = {row["evidence_key"]: row["content_hash"] for row in evidence}
    digest = hashlib.sha256(_canonical(ledger)).hexdigest() if ledger else "empty"
    return (session["last_pack_id"] if session else None), ledger, digest


def _coverage(items: list[dict[str, Any]]) -> str:
    if not items:
        return "insufficient"
    strong = sum(float(item.get("relevance", 0)) >= .4 for item in items)
    paths = {item.get("path_id") for item in items}
    if strong >= 2 and len(paths) >= 2:
        return "sufficient"
    return "partial"


def _contradiction(items: list[dict[str, Any]]) -> bool | str:
    assignments: dict[str, set[str]] = {}
    for item in items:
        for key, value in re.findall(
            r"(?m)^\s*([A-Z][A-Z0-9_]{2,})\s*[:=]\s*([\"']?[\w.-]+[\"']?)\s*$",
            item.get("excerpt", ""),
        ):
            assignments.setdefault(key, set()).add(value)
    comparable = [values for values in assignments.values() if values]
    if not comparable:
        return "unknown"
    return any(len(values) > 1 for values in comparable)


def _stale_evidence(
    project: str,
    snapshot_id: int,
    items: list[dict[str, Any]],
    *,
    view: SnapshotView | None = None,
) -> bool:
    if not items:
        return False
    root = Path(project_row(project)["root"]).resolve(strict=True)
    indexed = (
        view.by_path_id
        if view is not None
        else {row["path_id"]: row for row in rows(project, snapshot_id)}
    )
    for item in items:
        row = indexed.get(item["path_id"])
        if row is None or row["category"] in {"secret", "database", "raw"}:
            continue
        path = root / row["path"]
        try:
            if path.is_symlink() or not path.resolve(strict=True).is_relative_to(root):
                return True
            before = path.stat()
            if before.st_size == row["size"] and before.st_mtime_ns == row["mtime_ns"]:
                continue
            digest = hashlib.sha256()
            with path.open("rb") as handle:
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
            after = path.stat()
            if (
                before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns
                or digest.hexdigest() != row["sha256"]
            ):
                return True
        except OSError:
            return True
    return False


def _escalation(
    question: str, coverage: str, contradiction: bool | str, stale: bool
) -> tuple[list[str], dict[str, Any]]:
    rules = (
        ("design_change", r"(?i)\b(architecture|design|boundary|refactor)\b|設計|層境界"),
        ("cross_repository", r"(?i)\b(across|cross[-_ ]repository|multiple repos)\b|横断|複数リポジトリ"),
        ("production_impact", r"(?i)\b(production|deploy|release)\b|本番|リリース"),
        ("security", r"(?i)\b(security|secret|credential|auth)\b|秘密|認証|セキュリティ"),
        ("test_failure", r"(?i)\b(test failure|tests failed|failing test)\b|テスト失敗"),
        ("dangerous_operation", r"(?i)\b(database|\\bdb\\b|git|delete|external api|device)\b|DB|削除|外部API|実機"),
    )
    reasons = [name for name, pattern in rules if re.search(pattern, question)]
    if coverage in {"partial", "insufficient"}:
        reasons.append("insufficient_evidence")
    if contradiction is True:
        reasons.append("contradictory_evidence")
    if stale:
        reasons.append("related_files_changed")
    reasons = list(dict.fromkeys(reasons))
    return reasons, {
        "recommended": bool(reasons),
        "reasons": reasons,
        "recommended_max_bytes": 16_000 if reasons else None,
    }


def _validate_base_pack(
    base_pack_id: str | None, project: str, snapshot_id: int
) -> dict[str, Any] | None:
    if base_pack_id is None:
        return None
    with connect() as db:
        row = db.execute(
            "SELECT * FROM context_packs WHERE pack_id=?", (base_pack_id,)
        ).fetchone()
    if row is None:
        raise ValueError(f"unknown base pack: {base_pack_id}")
    if row["project"] != project:
        raise ValueError("base pack belongs to a different project")
    if int(row["snapshot_id"]) > snapshot_id:
        raise ValueError("base pack snapshot is newer than requested snapshot")
    return json.loads(row["payload_json"])


def _candidate_evidence(
    project: str,
    snapshot_id: int,
    question: str,
    limit: int,
    *,
    view: SnapshotView | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    snapshot_view = view or SnapshotView.load(project, snapshot_id)
    matches = search(
        project,
        question,
        max(limit * 3, 20),
        snapshot_id,
        view=snapshot_view,
    )
    indexed = snapshot_view.by_path_id
    evidence: list[dict[str, Any]] = []
    next_candidates: list[dict[str, Any]] = []
    candidate_bytes = 0
    candidates: list[dict[str, Any]] = []
    for match in matches:
        row = indexed[match["path_id"]]
        text = _blob_text(row, snapshot_view)
        if text is None:
            continue
        lines = text.splitlines()
        start = max(1, int(match["line_start"]) - 3)
        end = min(len(lines), int(match["line_end"]) + 3)
        excerpt = redact_text("\n".join(lines[start - 1:end]))[:2400]
        item = {
            "path_id": row["path_id"],
            "line_start": start,
            "line_end": end,
            "content_hash": row["sha256"],
            "relevance": match["relevance"],
            "reason": match["reason"],
            "excerpt": excerpt,
            "_category": row["category"],
        }
        candidate_bytes += len(_canonical({k: v for k, v in item.items() if not k.startswith("_")}))
        candidates.append(item)
    asks_for_tests = bool(re.search(r"\b(test|tests|testing|pytest)\b|テスト|試験", question, re.I))
    test_cap = limit if asks_for_tests else max(1, limit // 4)
    category_counts: dict[str, int] = {}
    remaining = list(candidates)
    preferred = ("document", "source", "test")
    for category in preferred:
        candidate = next((item for item in remaining if item["_category"] == category), None)
        if candidate is not None and len(evidence) < limit:
            evidence.append(candidate)
            remaining.remove(candidate)
            category_counts[category] = 1
    for item in remaining:
        category = item["_category"]
        if len(evidence) >= limit:
            break
        if category == "test" and category_counts.get("test", 0) >= test_cap:
            continue
        evidence.append(item)
        category_counts[category] = category_counts.get(category, 0) + 1
    selected_ids = {id(item) for item in evidence}
    for item in candidates:
        if id(item) not in selected_ids:
            next_candidates.append({
                "path_id": item["path_id"], "line_start": item["line_start"],
                "reason": "diversity_or_lower_rank",
            })
    for item in evidence:
        item.pop("_category", None)
    return evidence, next_candidates[:10], candidate_bytes


def _pack_id(payload: dict[str, Any]) -> str:
    material = json.loads(json.dumps(payload))
    material.pop("pack_id", None)
    material.pop("cache", None)
    # These fields describe the live repository at response time.  Excluding
    # them keeps the immutable cached pack identity stable when a later read
    # discovers that its evidence has become stale.
    material.pop("stale_snapshot", None)
    material.pop("escalation_required", None)
    material.pop("escalation_reasons", None)
    material.pop("budget_extension", None)
    material.get("budget", {}).pop("transmitted_bytes", None)
    material.get("tokens", {}).pop("transmitted", None)
    return hashlib.sha256(_canonical(material)).hexdigest()


def _finalize(payload: dict[str, Any], estimator: TokenEstimator) -> bytes:
    for _ in range(6):
        payload["pack_id"] = _pack_id(payload)
        encoded = _canonical(payload)
        byte_count = len(encoded)
        token_count = estimator.estimate(encoded)
        if (
            payload["budget"]["transmitted_bytes"] == byte_count
            and payload["tokens"]["transmitted"] == token_count
        ):
            return encoded
        payload["budget"]["transmitted_bytes"] = byte_count
        payload["tokens"]["transmitted"] = token_count
    return _canonical(payload)


def build_context_pack(
    project: str,
    question: str,
    *,
    snapshot_id: int | None = None,
    max_bytes: int = 12_000,
    limit: int = 10,
    estimator_name: str = "bytes_div4",
    base_pack_id: str | None = None,
    session_id: str | None = None,
    adaptive_budget: bool = False,
) -> dict[str, Any]:
    started = time.perf_counter()
    requested_max_bytes = int(max_bytes)
    budget_reason = "explicit_budget"
    if adaptive_budget:
        max_bytes, budget_reason = _adaptive_budget(question, requested_max_bytes)
    if max_bytes < 700:
        raise ValueError("context pack byte budget must be at least 700")
    if not question.strip():
        raise ValueError("context pack requires a question")
    if not 1 <= limit <= 50:
        raise ValueError("context pack limit must be between 1 and 50")
    estimator = _ESTIMATORS.get(estimator_name)
    if estimator is None:
        raise ValueError(f"unknown token estimator: {estimator_name}")
    selected_snapshot = (
        current_snapshot_id(project) if snapshot_id is None else int(snapshot_id)
    )
    snapshot = snapshot_row(project, selected_snapshot)
    view = SnapshotView.load(project, selected_snapshot)
    session_last_pack, session_ledger, session_digest = _session_state(session_id, project)
    auto_base = False
    if base_pack_id is None and session_last_pack is not None:
        base_pack_id = session_last_pack
        auto_base = True
    base_pack = _validate_base_pack(base_pack_id, project, selected_snapshot)
    cache_key = _cache_key(
        project, selected_snapshot, snapshot["manifest_hash"] or "",
        question, max_bytes, estimator, base_pack_id, session_id, session_digest,
    )
    with connect() as db:
        cached = db.execute(
            "SELECT payload_json FROM context_packs WHERE cache_key=?", (cache_key,)
        ).fetchone()
    if cached is not None:
        payload = json.loads(cached["payload_json"])
        cached_items = []
        for item in payload.get("evidence", []):
            path = payload.get("paths", {}).get(item.get("path_ref"), {})
            if path.get("path_id"):
                cached_items.append({**item, "path_id": path["path_id"]})
        stale = _stale_evidence(
            project, selected_snapshot, cached_items, view=view
        )
        payload["stale_snapshot"] = stale
        reasons, recommendation = _escalation(
            question,
            payload.get("evidence_coverage", "unknown"),
            payload.get("contradiction_detected", "unknown"),
            stale,
        )
        payload["escalation_required"] = bool(reasons)
        payload["escalation_reasons"] = reasons
        payload["budget_extension"] = recommendation
        payload["cache"] = {"hit": True, "key": cache_key}
        _finalize(payload, estimator)
        record_run(project, "context_pack", round((time.perf_counter() - started) * 1000), {
            "cache_hit": True, "pack_id": payload["pack_id"],
            "session_id": session_id, "transmitted_bytes": payload["budget"]["transmitted_bytes"],
        })
        return payload

    evidence, next_candidates, candidate_bytes = _candidate_evidence(
        project, selected_snapshot, question, limit, view=view
    )
    # Later serialization replaces path_id with path_ref in ``evidence``.
    # Keep an independent copy for the final live-state freshness check.
    quality_items = [dict(item) for item in evidence]
    coverage = _coverage(quality_items)
    contradiction = _contradiction(quality_items)
    stale = _stale_evidence(
        project, selected_snapshot, quality_items, view=view
    )
    escalation_reasons, budget_recommendation = _escalation(
        question, coverage, contradiction, stale
    )
    candidate_selection_count = len(quality_items)
    lower_candidate_count = len(next_candidates)
    if auto_base and base_pack is not None:
        previous_window = max(1, len(base_pack.get("evidence", [])))
        evidence = evidence[:previous_window]
    already_sent_count = 0
    if session_id is not None:
        unsent = []
        for item in evidence:
            key = f"{item['path_id']}:{item['line_start']}:{item['line_end']}"
            if session_ledger.get(key) == item["content_hash"]:
                already_sent_count += 1
            else:
                unsent.append(item)
        evidence = unsent
    removed_evidence: list[dict[str, Any]] = []
    if base_pack is not None:
        base_paths = base_pack.get("paths", {})
        base_items = {
            (
                base_paths.get(item.get("path_ref"), {}).get("path_id"),
                item.get("line_start"),
                item.get("line_end"),
            ): item.get("content_hash")
            for item in base_pack.get("evidence", [])
        }
        current_items = {
            (item["path_id"], item["line_start"], item["line_end"]): item["content_hash"]
            for item in evidence
        }
        evidence = [
            item for item in evidence
            if base_items.get((item["path_id"], item["line_start"], item["line_end"]))
            != item["content_hash"]
        ]
        removed_evidence = [
            {
                "path_id": key[0], "line_start": key[1], "line_end": key[2],
                "reason": "not_selected_or_removed_in_new_snapshot",
            }
            for key in sorted(base_items)
            if key not in current_items
            and session_ledger.get(f"{key[0]}:{key[1]}:{key[2]}") != base_items[key]
        ][:20]
    paths = {
        f"p{index + 1}": {
            "path_id": item["path_id"],
            "path": view.by_path_id[item["path_id"]]["path"],
        }
        for index, item in enumerate(evidence)
    }
    path_refs = {
        value["path_id"]: key for key, value in paths.items()
    }
    for item in evidence:
        item["path_ref"] = path_refs[item["path_id"]]
        item.pop("path_id", None)
    for item in next_candidates:
        if item["path_id"] in path_refs:
            item["path_ref"] = path_refs[item.pop("path_id")]
    selected_bytes = sum(len(_canonical(item)) for item in evidence)
    payload: dict[str, Any] = {
        "schema_version": PACK_SCHEMA_VERSION,
        "schema_compatibility": ["1.0"],
        "pack_id": "",
        "base_pack_id": base_pack_id,
        "cache_key": cache_key,
        "question": question.strip(),
        "snapshot": {
            "project": project, "id": selected_snapshot,
            "manifest_hash": snapshot["manifest_hash"],
        },
        "conclusion_candidates": [{
            "text": (
                f"{len(evidence)} relevant evidence location(s) selected locally."
                if evidence and coverage == "sufficient"
                else "Evidence is incomplete; no definitive conclusion should be drawn."
            ),
            "confidence": "candidate_only",
        }],
        "paths": paths,
        "evidence": evidence,
        "uncertainty": [] if evidence else [{
            "statement": (
                "Matching evidence was already transmitted in this session."
                if already_sent_count else "No matching indexed evidence was found."
            ),
            "reason": (
                "session_ledger_reuse"
                if already_sent_count
                else "query_may_require_different_terms_or_additional_snapshot_content"
            ),
        }],
        "next_candidates": next_candidates,
        "evidence_coverage": coverage,
        "contradiction_detected": contradiction,
        "stale_snapshot": stale,
        "omitted_relevant_candidates": 0,
        "escalation_required": bool(escalation_reasons),
        "escalation_reasons": escalation_reasons,
        "recommended_next_query": (
            (question.strip() + " implementation contract test")[:240]
            if coverage != "sufficient" or lower_candidate_count else None
        ),
        "budget_extension": budget_recommendation,
        "delta": {
            "included": base_pack is not None,
            "changed_count": len(evidence) if base_pack is not None else None,
            "removed_evidence": removed_evidence if base_pack is not None else [],
        },
        "budget": {
            "max_bytes": max_bytes, "candidate_bytes": candidate_bytes,
            "selected_bytes": selected_bytes, "transmitted_bytes": 0,
            "requested_max_bytes": requested_max_bytes,
            "mode": "adaptive" if adaptive_budget else "fixed",
            "reason": budget_reason,
        },
        "tokens": {
            "estimator": estimator.name, "version": estimator.version,
            "candidate": estimator.estimate(b"x" * candidate_bytes),
            "selected": estimator.estimate(b"x" * selected_bytes),
            "transmitted": 0,
        },
        "versions": {
            "builder": BUILDER_VERSION, "ranker": RANKER_VERSION,
            "policy": POLICY_VERSION, "plugin": PLUGIN_VERSION, "tool": __version__,
        },
        "truncated": False,
        "cache": {"hit": False, "key": cache_key},
        "session": {
            "id": session_id,
            "auto_base": auto_base,
            "already_sent_count": already_sent_count,
            "recorded_count": len(evidence),
        } if session_id is not None else None,
    }
    encoded = _finalize(payload, estimator)
    while len(encoded) > max_bytes:
        payload["truncated"] = True
        if payload["next_candidates"]:
            payload["next_candidates"].pop()
        elif payload["evidence"]:
            removed = payload["evidence"].pop()
            payload["paths"].pop(removed["path_ref"], None)
            payload["budget"]["selected_bytes"] = sum(
                len(_canonical(item)) for item in payload["evidence"]
            )
            payload["tokens"]["selected"] = estimator.estimate(
                b"x" * payload["budget"]["selected_bytes"]
            )
        elif payload["uncertainty"]:
            payload["uncertainty"].pop()
        else:
            raise ValueError("context pack budget is too small for the required envelope")
        encoded = _finalize(payload, estimator)
    final_stale = stale or _stale_evidence(
        project, selected_snapshot, quality_items, view=view
    )
    if final_stale != payload["stale_snapshot"]:
        payload["stale_snapshot"] = final_stale
        escalation_reasons, budget_recommendation = _escalation(
            question, coverage, contradiction, final_stale
        )
        payload["escalation_required"] = bool(escalation_reasons)
        payload["escalation_reasons"] = escalation_reasons
        payload["budget_extension"] = budget_recommendation
    if payload.get("session") is not None:
        payload["session"]["recorded_count"] = len(payload["evidence"])
    payload["omitted_relevant_candidates"] = (
        lower_candidate_count
        + max(0, candidate_selection_count - len(payload["evidence"]) - already_sent_count)
    )
    transmitted = len(encoded)
    payload["budget"]["transmitted_bytes"] = transmitted
    payload["tokens"]["transmitted"] = estimator.estimate(encoded)
    payload["pack_id"] = _pack_id(payload)
    encoded = _finalize(payload, estimator)
    if len(encoded) > max_bytes:
        raise ValueError("context pack exceeded byte budget after finalization")
    with connect() as db:
        db.execute(
            """INSERT INTO context_packs(
               pack_id,project,snapshot_id,base_pack_id,question,byte_budget,
               estimator_name,estimator_version,cache_key,payload_json,candidate_bytes,
               selected_bytes,transmitted_bytes) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                payload["pack_id"], project, selected_snapshot, base_pack_id, question,
                max_bytes, estimator.name, estimator.version, cache_key,
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                candidate_bytes, payload["budget"]["selected_bytes"],
                payload["budget"]["transmitted_bytes"],
            ),
        )
        if session_id is not None:
            if payload["evidence"]:
                db.execute(
                    """INSERT INTO context_sessions(session_id,project,last_pack_id)
                       VALUES(?,?,?)
                       ON CONFLICT(session_id,project) DO UPDATE SET
                         last_pack_id=excluded.last_pack_id,updated_at=CURRENT_TIMESTAMP""",
                    (session_id, project, payload["pack_id"]),
                )
            else:
                db.execute(
                    """INSERT INTO context_sessions(session_id,project,last_pack_id)
                       VALUES(?,?,?)
                       ON CONFLICT(session_id,project) DO UPDATE SET
                         updated_at=CURRENT_TIMESTAMP""",
                    (session_id, project, payload["pack_id"]),
                )
            for item in payload["evidence"]:
                path_id = payload["paths"][item["path_ref"]]["path_id"]
                evidence_key = f"{path_id}:{item['line_start']}:{item['line_end']}"
                db.execute(
                    """INSERT INTO session_evidence(
                         session_id,project,evidence_key,content_hash,first_pack_id,last_pack_id)
                       VALUES(?,?,?,?,?,?)
                       ON CONFLICT(session_id,project,evidence_key) DO UPDATE SET
                         content_hash=excluded.content_hash,last_pack_id=excluded.last_pack_id,
                         reuse_count=session_evidence.reuse_count+1,
                         updated_at=CURRENT_TIMESTAMP""",
                    (
                        session_id, project, evidence_key, item["content_hash"],
                        payload["pack_id"], payload["pack_id"],
                    ),
                )
    record_run(project, "context_pack", round((time.perf_counter() - started) * 1000), {
        "cache_hit": False, "pack_id": payload["pack_id"],
        "session_id": session_id, "transmitted_bytes": payload["budget"]["transmitted_bytes"],
    })
    return payload
