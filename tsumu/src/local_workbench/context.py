from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Protocol

from . import __version__
from .reports import _blob_text, redact_text, rows, search
from .store import connect, current_snapshot_id, snapshot_row

PACK_SCHEMA_VERSION = "1.0"
BUILDER_VERSION = "context-builder-v1"
RANKER_VERSION = "local-ranker-v2"
POLICY_VERSION = "safe-read-v1"
PLUGIN_VERSION = "core-v1"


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
    }
    return hashlib.sha256(_canonical(material)).hexdigest()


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
    project: str, snapshot_id: int, question: str, limit: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], int]:
    matches = search(project, question, max(limit * 3, 20), snapshot_id)
    indexed = {row["path_id"]: row for row in rows(project, snapshot_id)}
    evidence: list[dict[str, Any]] = []
    next_candidates: list[dict[str, Any]] = []
    candidate_bytes = 0
    candidates: list[dict[str, Any]] = []
    for match in matches:
        row = indexed[match["path_id"]]
        text = _blob_text(row)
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
) -> dict[str, Any]:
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
    base_pack = _validate_base_pack(base_pack_id, project, selected_snapshot)
    cache_key = _cache_key(
        project, selected_snapshot, snapshot["manifest_hash"] or "",
        question, max_bytes, estimator, base_pack_id,
    )
    with connect() as db:
        cached = db.execute(
            "SELECT payload_json FROM context_packs WHERE cache_key=?", (cache_key,)
        ).fetchone()
    if cached is not None:
        payload = json.loads(cached["payload_json"])
        payload["cache"] = {"hit": True, "key": cache_key}
        _finalize(payload, estimator)
        return payload

    evidence, next_candidates, candidate_bytes = _candidate_evidence(
        project, selected_snapshot, question, limit
    )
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
        ][:20]
    paths = {
        f"p{index + 1}": {
            "path_id": item["path_id"],
            "path": next(
                row["path"] for row in rows(project, selected_snapshot)
                if row["path_id"] == item["path_id"]
            ),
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
                if evidence else "No local evidence matched the question."
            ),
            "confidence": "candidate_only",
        }],
        "paths": paths,
        "evidence": evidence,
        "uncertainty": [] if evidence else [{
            "statement": "No matching indexed evidence was found.",
            "reason": "query_may_require_different_terms_or_additional_snapshot_content",
        }],
        "next_candidates": next_candidates,
        "delta": {
            "included": base_pack is not None,
            "changed_count": len(evidence) if base_pack is not None else None,
            "removed_evidence": removed_evidence if base_pack is not None else [],
        },
        "budget": {
            "max_bytes": max_bytes, "candidate_bytes": candidate_bytes,
            "selected_bytes": selected_bytes, "transmitted_bytes": 0,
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
    return payload
