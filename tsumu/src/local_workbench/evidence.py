"""Snapshot-bound evidence compiler.

Facts are deterministic views over immutable snapshot content.  They can always
be rebuilt, contain a source location and hash, and never include protected
content.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from .analysis import affected
from .context import _stale_evidence
from .reports import _blob_text, redact_text, rows, search, search_many
from .risk import classify_task_risk
from .snapshot_view import SnapshotView
from .store import connect, current_snapshot_id, record_run, snapshot_row

SCHEMA_VERSION = "2.1"
PROOF_POLICY_VERSION = "proof-policy-v1.5-themis"
SAFE_CATEGORIES = {"source", "document", "config", "test"}
REQUIRED_CLASSES = ("contract", "implementation", "test", "counter_evidence")
_PATH_TOKEN = re.compile(
    r"(?<![A-Za-z0-9_./-])"
    r"([A-Za-z0-9_.@()+-]+(?:/[A-Za-z0-9_.@()+-]+)*"
    r"\.[A-Za-z0-9]{1,10})"
)
_SOURCE_SUFFIXES = {
    ".c", ".cc", ".cpp", ".go", ".java", ".js", ".jsx", ".mjs", ".cjs",
    ".kt", ".m", ".mm", ".php", ".py", ".rb", ".rs", ".swift", ".ts",
    ".tsx", ".mts", ".cts",
}


def _digest(*values: object) -> str:
    content = json.dumps(values, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(content.encode()).hexdigest()


def _fact_id(snapshot_id: int, item: dict[str, Any]) -> str:
    return "f-" + _digest(
        snapshot_id, item["path_id"], item["line_start"], item["line_end"],
        item["content_hash"],
    )[:24]


def _evidence_class(category: str, path: str) -> str:
    lowered = path.lower()
    if category == "document":
        return "contract"
    if category == "test":
        return "test"
    return "implementation"


def _store_facts(project: str, snapshot_id: int, facts: list[dict[str, Any]]) -> None:
    with connect() as db:
        db.executemany(
            """INSERT OR IGNORE INTO evidence_handles(
               fact_id,project,snapshot_id,path_id,line_start,line_end,content_hash)
               VALUES(?,?,?,?,?,?,?)""",
            [
                (
                    fact["fact_id"], project, snapshot_id, fact["path_id"],
                    fact["line_start"], fact["line_end"], fact["content_hash"],
                )
                for fact in facts
            ],
        )


def _load_handles(
    project: str, snapshot_id: int, fact_ids: list[str]
) -> list[dict[str, Any]]:
    if not fact_ids:
        return []
    placeholders = ",".join("?" for _ in fact_ids)
    with connect() as db:
        found = db.execute(
            f"""SELECT * FROM evidence_handles
                WHERE project=? AND snapshot_id=? AND fact_id IN ({placeholders})""",
            (project, snapshot_id, *fact_ids),
        ).fetchall()
    return [dict(row) for row in found]


def _json_bytes(value: object) -> int:
    return len(
        json.dumps(
            value, ensure_ascii=False, separators=(",", ":"),
        ).encode("utf-8")
    )


def _truncate_utf8(value: str, max_bytes: int) -> str:
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def _finalize_delivery_metrics(
    output: dict[str, Any], full_bytes: int, suppressed_count: int
) -> None:
    metrics = output["metrics"]
    transmitted = _json_bytes({
        key: value for key, value in output.items() if key != "metrics"
    })
    suppressed = max(0, full_bytes - transmitted)
    metrics.update({
        "full_bytes": full_bytes,
        "transmitted_bytes": transmitted,
        "evidence_suppressed_count": suppressed_count,
        "suppressed_bytes": suppressed,
        "reduction_rate": (
            round(suppressed / full_bytes, 4) if full_bytes else 0
        ),
        "measurement_scope": "delivery_payload_excluding_metrics",
    })


def _fact_records(project: str, proof: dict[str, Any]) -> list[dict[str, Any]]:
    facts = proof.get("facts", [])
    handles = {
        row["fact_id"]: row
        for row in _load_handles(
            project, proof["snapshot"]["id"],
            [item["fact_id"] for item in facts],
        )
    }
    records = []
    for fact in facts:
        handle = handles.get(fact["fact_id"])
        if handle is None:
            continue
        records.append({
            **fact,
            "path_id": handle["path_id"],
            "line_start": int(handle["line_start"]),
            "line_end": int(handle["line_end"]),
            "content_hash": handle["content_hash"],
        })
    return records


def compile_facts(
    project: str, snapshot_id: int | None = None, *, limit: int = 5000
) -> dict[str, Any]:
    if not 1 <= int(limit) <= 5000:
        raise ValueError("fact limit must be between 1 and 5000")
    selected = current_snapshot_id(project) if snapshot_id is None else int(snapshot_id)
    facts: list[dict[str, Any]] = []
    omitted = 0
    for row in rows(project, selected):
        if row["category"] not in SAFE_CATEGORIES or not row["is_text"]:
            continue
        symbols = json.loads(row["symbols_json"])
        for symbol in symbols:
            if str(symbol.get("kind", "")).lower() == "import":
                continue
            item = {
                "path_id": row["path_id"],
                "path": row["path"],
                "line_start": int(symbol.get("line", 1)),
                "line_end": int(symbol.get("end", symbol.get("line", 1))),
                "content_hash": row["sha256"],
                "kind": "symbol_definition",
                "evidence_class": _evidence_class(row["category"], row["path"]),
                "subject": str(symbol.get("name", ""))[:200],
                "predicate": "defined_in",
            }
            item["fact_id"] = _fact_id(selected, item)
            if len(facts) < limit:
                facts.append(item)
            else:
                omitted += 1
        for finding in json.loads(row["findings_json"]):
            item = {
                "path_id": row["path_id"],
                "path": row["path"],
                "line_start": int(finding.get("line", 1)),
                "line_end": int(finding.get("line", 1)),
                "content_hash": row["sha256"],
                "kind": "static_finding",
                "evidence_class": "counter_evidence",
                "subject": str(finding.get("kind", "finding"))[:200],
                "predicate": "reported_at",
            }
            item["fact_id"] = _fact_id(selected, item)
            if len(facts) < limit:
                facts.append(item)
            else:
                omitted += 1
    _store_facts(project, selected, facts)
    return {
        "schema_version": SCHEMA_VERSION,
        "snapshot": {
            "project": project,
            "id": selected,
            "manifest_hash": snapshot_row(project, selected)["manifest_hash"],
        },
        "facts": facts,
        "fact_count": len(facts),
        "omitted_fact_count": omitted,
        "rebuildable": True,
        "protected_content_indexed": False,
    }


def _match_to_fact(
    snapshot_id: int,
    match: dict[str, Any],
    evidence_class: str,
    indexed: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    row = indexed[match["path_id"]]
    item = {
        "path_id": row["path_id"],
        "path": row["path"],
        "line_start": int(match["line_start"]),
        "line_end": int(match["line_end"]),
        "content_hash": row["sha256"],
        "kind": "retrieved_evidence",
        "evidence_class": evidence_class,
        "subject": row["path"],
        "predicate": "supports_task",
        "relevance": match["relevance"],
        "reason": match["reason"],
    }
    item["fact_id"] = _fact_id(snapshot_id, item)
    return item


def _counter_query(task: str) -> str:
    return (
        task + " violation mismatch exception bypass direct call "
        "矛盾 違反 例外 未対応"
    )[:1000]


def _requested_paths(task: str, criteria: list[str]) -> list[str]:
    values = _PATH_TOKEN.findall(" ".join([task, *criteria]))
    return list(dict.fromkeys(value.removeprefix("./") for value in values))


def _snapshot_changes(
    project: str, snapshot_id: int
) -> list[dict[str, str]]:
    with connect() as db:
        found = db.execute(
            """SELECT path,change_kind FROM snapshot_changes
               WHERE snapshot_id=? ORDER BY path""",
            (snapshot_id,),
        ).fetchall()
    return [
        {"path": str(row["path"]), "change": str(row["change_kind"])}
        for row in found
    ]


def _requested_class(path: str) -> str | None:
    lowered = path.lower()
    suffix = "." + lowered.rsplit(".", 1)[-1] if "." in lowered else ""
    if suffix in {".md", ".mdx", ".rst", ".txt"}:
        return "contract"
    if (
        "/test" in f"/{lowered}"
        or lowered.startswith("test_")
        or any(token in lowered for token in (".test.", ".spec.", "_test."))
    ):
        return "test"
    if suffix in _SOURCE_SUFFIXES:
        return "implementation"
    return None


def _explicit_path_candidates(
    requested: list[str],
    indexed: dict[str, dict[str, Any]],
    snapshot_id: int,
    *,
    asks_for_tests: bool,
    view: SnapshotView,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    facts: list[dict[str, Any]] = []
    statuses: list[dict[str, Any]] = []
    rows_by_path = {
        str(row["path"]).lower(): row for row in indexed.values()
    }
    rows_by_name: dict[str, list[dict[str, Any]]] = {}
    for row in indexed.values():
        rows_by_name.setdefault(
            str(row["path"]).rsplit("/", 1)[-1].lower(), []
        ).append(row)
    resolved_source_stems: set[str] = set()
    for value in requested:
        lowered = value.lower()
        matched = (
            [rows_by_path[lowered]]
            if lowered in rows_by_path
            else rows_by_name.get(lowered.rsplit("/", 1)[-1], [])
        )
        if not matched:
            statuses.append({
                "requested": value,
                "status": "not_indexed",
                "resolved_paths": [],
            })
            continue
        usable = [
            row for row in matched
            if row["is_text"] and row["category"] in SAFE_CATEGORIES
        ]
        if not usable:
            statuses.append({
                "requested": value,
                "status": "unavailable",
                "resolved_paths": [row["path"] for row in matched[:5]],
            })
            continue
        statuses.append({
            "requested": value,
            "status": "selected",
            "resolved_paths": [row["path"] for row in usable[:5]],
        })
        for row in usable:
            symbols = [
                symbol for symbol in json.loads(row["symbols_json"])
                if str(symbol.get("kind", "")).lower() != "import"
            ]
            symbol = symbols[0] if symbols else {}
            line_start = int(symbol.get("line", 1))
            line_end = int(symbol.get("end", line_start))
            match = {
                "path_id": row["path_id"],
                "line_start": line_start,
                "line_end": line_end,
                "relevance": 1.0,
                "reason": ["explicit_path"],
            }
            facts.append(_match_to_fact(
                snapshot_id,
                match,
                _evidence_class(row["category"], row["path"]),
                indexed,
            ))
            if row["category"] == "source":
                resolved_source_stems.add(
                    row["path"].rsplit("/", 1)[-1].rsplit(".", 1)[0].lower()
                )
    if asks_for_tests and resolved_source_stems:
        for row in indexed.values():
            if row["category"] != "test" or not row["is_text"]:
                continue
            text = view.text(row)
            path_lower = str(row["path"]).lower()
            if not any(
                stem in path_lower or (text is not None and stem in text.lower())
                for stem in resolved_source_stems
            ):
                continue
            symbols = [
                symbol for symbol in json.loads(row["symbols_json"])
                if str(symbol.get("kind", "")).lower() != "import"
            ]
            symbol = symbols[0] if symbols else {}
            match = {
                "path_id": row["path_id"],
                "line_start": int(symbol.get("line", 1)),
                "line_end": int(symbol.get("end", symbol.get("line", 1))),
                "relevance": .98,
                "reason": ["explicit_path_related_test"],
            }
            facts.append(_match_to_fact(
                snapshot_id, match, "test", indexed
            ))
    return facts, statuses


def build_proof_bundle(
    project: str,
    task: str,
    *,
    criteria: list[str] | None = None,
    snapshot_id: int | None = None,
    max_facts: int | None = None,
) -> dict[str, Any]:
    if not task.strip() or len(task) > 4000:
        raise ValueError("task must be 1-4000 characters")
    criteria = [value.strip() for value in (criteria or []) if value.strip()]
    if len(criteria) > 20 or any(len(value) > 500 for value in criteria):
        raise ValueError("acceptance criteria must be at most 20 short values")
    combined_task = " ".join([task, *criteria])
    risk_classification = classify_task_risk(combined_task)
    requested_max_facts = max_facts
    selected = current_snapshot_id(project) if snapshot_id is None else int(snapshot_id)
    view = SnapshotView.load(project, selected)
    indexed = view.by_path_id
    requested_paths = _requested_paths(task, criteria)
    asks_for_changes = bool(re.search(
        r"(?i)\b(changed files?|modified files?|git diff|diff review)\b|"
        r"変更ファイル|変更差分|変更箇所|差分",
        combined_task,
    ))
    snapshot_changes = _snapshot_changes(project, selected) if asks_for_changes else []
    changed_paths = [
        item["path"] for item in snapshot_changes
        if item["change"] != "deleted"
    ]
    priority_path_count = len(set([*requested_paths, *changed_paths]))
    max_facts = (
        max(
            risk_classification["recommended_max_facts"],
            min(50, priority_path_count),
        )
        if max_facts is None else int(max_facts)
    )
    if not 3 <= max_facts <= 50:
        raise ValueError("max facts must be between 3 and 50")
    asks_for_tests = bool(
        re.search(
            r"(?i)\b(test|tests|testing|pytest|verify)\b|テスト|試験|検証",
            combined_task,
        )
    )
    explicit_facts, requested_path_status = _explicit_path_candidates(
        requested_paths,
        indexed,
        selected,
        asks_for_tests=asks_for_tests,
        view=view,
    )
    changed_facts, changed_path_status = _explicit_path_candidates(
        changed_paths,
        indexed,
        selected,
        asks_for_tests=False,
        view=view,
    )
    for fact in changed_facts:
        fact["reason"] = ["snapshot_change"]
    for item in changed_path_status:
        item["change"] = next(
            (
                change["change"] for change in snapshot_changes
                if change["path"] == item["requested"]
            ),
            "unknown",
        )
    changed_path_status.extend({
        "requested": item["path"],
        "status": "deleted",
        "resolved_paths": [],
        "change": "deleted",
    } for item in snapshot_changes if item["change"] == "deleted")
    matches = search_many(
        project,
        {
            "normal": " ".join([task, *criteria]),
            "counter": _counter_query(task),
        },
        {"normal": max_facts * 3, "counter": max_facts},
        selected,
        view=view,
    )
    normal = matches["normal"]
    counter = matches["counter"]
    facts: list[dict[str, Any]] = []
    seen: set[tuple[str, int, int]] = set()
    candidates: list[dict[str, Any]] = []
    for fact in [*explicit_facts, *changed_facts]:
        key = (fact["path_id"], fact["line_start"], fact["line_end"])
        if key in seen or len(facts) >= max_facts:
            continue
        seen.add(key)
        facts.append(fact)
    for match in normal:
        row = indexed[match["path_id"]]
        evidence_class = _evidence_class(row["category"], row["path"])
        fact = _match_to_fact(selected, match, evidence_class, indexed)
        key = (fact["path_id"], fact["line_start"], fact["line_end"])
        if key not in seen:
            seen.add(key)
            candidates.append(fact)
    # Ranking remains relevant, but it must not crowd out a required evidence
    # class.  Reserve one slot for each available contract/source/test class.
    for evidence_class in ("contract", "implementation", "test"):
        selected_fact = next(
            (
                item for item in candidates
                if item["evidence_class"] == evidence_class
                and item not in facts
            ),
            None,
        )
        if selected_fact is not None and len(facts) < max_facts:
            facts.append(selected_fact)
    for fact in candidates:
        if fact not in facts and len(facts) < max_facts:
            facts.append(fact)
    counter_candidates: list[dict[str, Any]] = []
    counter_facts: list[dict[str, Any]] = []
    negative = re.compile(
        r"(?i)\b(violation|mismatch|exception|bypass|direct call|unsupported|"
        r"conflict|contradiction)\b|矛盾|違反|例外|未対応|不一致"
    )
    for match in counter:
        row = indexed[match["path_id"]]
        text = _blob_text(row, view)
        if text is None:
            continue
        lines = text.splitlines()
        start = max(1, int(match["line_start"]) - 2)
        end = min(len(lines), int(match["line_end"]) + 2)
        excerpt = redact_text("\n".join(lines[start - 1:end]))
        if not negative.search(excerpt):
            continue
        fact = _match_to_fact(
            selected, match, "counter_evidence", indexed
        )
        counter_facts.append(fact)
        counter_candidates.append({
            "fact_id": fact["fact_id"],
            "path": fact["path"],
            "lines": [fact["line_start"], fact["line_end"]],
            "reason": "counter_term_match",
            "excerpt": excerpt[:240],
        })
        if len(counter_candidates) >= 2:
            break
    selected_paths = {fact["path"] for fact in facts}
    for status in [*requested_path_status, *changed_path_status]:
        if (
            status["status"] == "selected"
            and not selected_paths.intersection(status["resolved_paths"])
        ):
            status["status"] = "omitted_by_budget"
    found_classes = {fact["evidence_class"] for fact in facts}
    coverage = {
        kind: "complete" if kind in found_classes else "missing"
        for kind in REQUIRED_CLASSES
    }
    requested_missing = [
        item for item in requested_path_status
        if item["status"] != "selected"
    ]
    changed_missing = [
        item for item in changed_path_status
        if item["status"] != "selected"
    ]
    for item in requested_missing:
        evidence_class = _requested_class(item["requested"])
        if evidence_class is not None:
            coverage[evidence_class] = "missing"
    priority_implementation = [
        fact for fact in facts
        if fact["evidence_class"] == "implementation"
        and (
            "explicit_path" in (fact.get("reason") or [])
            or "snapshot_change" in (fact.get("reason") or [])
        )
    ]
    priority_related_tests = [
        fact for fact in facts
        if fact["evidence_class"] == "test"
        and (
            "explicit_path" in (fact.get("reason") or [])
            or "explicit_path_related_test" in (fact.get("reason") or [])
            or "snapshot_change" in (fact.get("reason") or [])
        )
    ]
    if asks_for_tests and priority_implementation and not priority_related_tests:
        coverage["test"] = "missing"
    coverage["explicit_paths"] = (
        "complete" if requested_paths and not requested_missing
        else "missing" if requested_missing
        else "not_requested"
    )
    coverage["changed_paths"] = (
        "complete" if asks_for_changes and changed_path_status and not changed_missing
        else "missing" if asks_for_changes
        else "not_requested"
    )
    # The counter pass is complete even when it finds no opposing candidate;
    # absence is different from skipping the search.
    coverage["counter_evidence"] = "complete"
    required = {"implementation"}
    lowered = combined_task.lower()
    if re.search(r"design|architecture|contract|設計|仕様|契約", lowered):
        required.add("contract")
    if asks_for_tests:
        required.add("test")
    if asks_for_changes:
        required.add("changed_paths")
    required.add("counter_evidence")
    missing = sorted(kind for kind in required if coverage[kind] == "missing")
    stale = _stale_evidence(project, selected, facts, view=view)
    risk_reasons = risk_classification["reasons"]
    structural_quality = (
        "sufficient" if not missing and not stale
        else "insufficient" if not facts
        else "partial"
    )
    all_implementation_paths = [
        fact["path"] for fact in facts
        if fact["evidence_class"] == "implementation"
    ]
    implementation_paths = (
        [fact["path"] for fact in priority_implementation]
        or all_implementation_paths
    )
    impact = (
        affected(project, implementation_paths, selected)
        if implementation_paths else None
    )
    related_counter_paths = {
        fact["path"] for fact in facts
    } | {
        item["path"] for item in (impact or {}).get("impacted", [])
    }
    related_counter_ids = {
        candidate["fact_id"] for candidate in counter_candidates
        if candidate["path"] in related_counter_paths
    }
    counter_candidates = [
        candidate for candidate in counter_candidates
        if candidate["fact_id"] in related_counter_ids
    ]
    counter_facts = [
        fact for fact in counter_facts
        if fact["fact_id"] in related_counter_ids
    ]
    impact_status = (
        "complete" if impact is not None and not impact["truncated"]
        else "partial" if impact is not None
        else "missing"
    )
    coverage["design_impact"] = impact_status
    required_classes_verified = all(
        any(
            fact["evidence_class"] == evidence_class
            and float(fact.get("relevance", 0)) >= .3
            for fact in facts
        )
        for evidence_class in required
        if evidence_class not in {"counter_evidence", "changed_paths"}
    )
    substantive_verified = not risk_reasons and (
        required_classes_verified
        and (impact_status == "complete" or "architecture_or_boundary" not in risk_reasons)
    )
    quality = (
        "partial"
        if risk_reasons and structural_quality == "sufficient"
        else structural_quality
    )
    unresolved = [
        {"kind": "missing_evidence_class", "value": value}
        for value in missing
    ]
    unresolved.extend({
        "kind": "requested_file_not_retrieved",
        "value": {
            "requested": item["requested"],
            "status": item["status"],
        },
    } for item in requested_missing)
    unresolved.extend({
        "kind": "changed_file_not_retrieved",
        "value": {
            "path": item["requested"],
            "status": item["status"],
            "change": item["change"],
        },
    } for item in changed_missing)
    if "architecture_or_boundary" in risk_reasons and impact_status != "complete":
        unresolved.append({
            "kind": "design_impact_not_verified", "value": impact_status,
        })
    if not substantive_verified:
        unresolved.append({
            "kind": "substantive_evidence_not_verified", "value": True,
        })
    if counter_candidates:
        unresolved.append({
            "kind": "counter_evidence_requires_review",
            "value": len(counter_candidates),
        })
    elif "architecture_or_boundary" in risk_reasons:
        unresolved.append({
            "kind": "counter_evidence_not_found",
            "value": "no_concrete_candidate",
        })
    bundle_id = "pb-" + _digest(
        PROOF_POLICY_VERSION, project, selected, task.strip(), criteria,
        [fact["fact_id"] for fact in facts],
    )[:24]
    claims = [{
        "claim_id": "c-" + _digest(bundle_id, "task-evidence")[:16],
        "statement": (
            "Required evidence classes were found for review."
            if quality == "sufficient"
            else "Evidence is incomplete; no definitive conclusion should be drawn."
        ),
        "status": "supported" if quality == "sufficient" else "unresolved",
        "supports": [
            fact["fact_id"] for fact in facts
            if fact["evidence_class"] != "counter_evidence"
        ],
        "counter_evidence": [
            fact["fact_id"] for fact in facts
            if fact["evidence_class"] == "counter_evidence"
        ],
    }]
    compact_facts = [{
        "fact_id": fact["fact_id"],
        "class": fact["evidence_class"],
        "relevance": fact["relevance"],
    } for fact in facts]
    output = {
        "schema_version": SCHEMA_VERSION,
        "schema_compatibility": ["1.1", "1.0"],
        "proof_policy_version": PROOF_POLICY_VERSION,
        "proof_bundle_id": bundle_id,
        "task_contract": {
            "task": task.strip(),
            "acceptance_criteria": criteria,
            "required_evidence_classes": sorted(required),
        },
        "snapshot": {
            "project": project,
            "id": selected,
            "manifest_hash": snapshot_row(project, selected)["manifest_hash"],
        },
        "claims": claims,
        "facts": compact_facts,
        "coverage_matrix": coverage,
        "requested_files": requested_path_status,
        "changed_files": changed_path_status,
        "evidence_coverage": quality,
        "structural_evidence_coverage": structural_quality,
        "substantive_evidence_verified": substantive_verified,
        "counter_evidence_checked": True,
        "counter_evidence_candidate_count": len(counter_candidates),
        "counter_evidence_candidates": counter_candidates,
        "impact_scope": {
            "status": impact_status,
            "source_paths": implementation_paths[:10],
            "impacted_count": len(impact["impacted"]) if impact else None,
            "impacted_paths": [
                item["path"] for item in (impact or {}).get("impacted", [])[:10]
            ],
            "truncated": impact["truncated"] if impact else None,
        },
        "stale_snapshot": stale,
        "compression_relaxed": (
            quality != "sufficient" or stale
            or risk_classification["compression_relaxed"]
        ),
        "frontier_review_required": (
            risk_classification["frontier_review_required"]
        ),
        "decision_readiness": (
            "frontier_review_required"
            if risk_classification["frontier_review_required"]
            else "additional_evidence_required"
            if unresolved or stale
            else "ready"
        ),
        "fact_budget": {
            "requested": requested_max_facts,
            "effective": max_facts,
            "auto_expanded": requested_max_facts is None and max_facts > 7,
        },
        "quality_gate": {
            "passed": (
                quality == "sufficient" and not stale
                and substantive_verified
                and not risk_classification["frontier_review_required"]
            ),
            "risk_reasons": risk_reasons,
            "frontier_review_required": (
                risk_classification["frontier_review_required"]
            ),
            "recommended_max_facts": (
                risk_classification["recommended_max_facts"]
            ),
        },
        "unresolved": unresolved,
    }
    _store_facts(project, selected, [*facts, *counter_facts])
    with connect() as db:
        db.execute(
            """INSERT OR IGNORE INTO proof_bundles(
               proof_bundle_id,project,snapshot_id,task_digest,payload_json)
               VALUES(?,?,?,?,?)""",
            (
                bundle_id, project, selected, _digest(task.strip(), criteria),
                json.dumps(output, ensure_ascii=False, separators=(",", ":")),
            ),
        )
    record_run(project, "proof_bundle", 0, {
        "proof_bundle_id": bundle_id,
        "snapshot_id": selected,
        "fact_count": len(facts),
        "coverage": quality,
        "stale": stale,
    })
    return output


def get_evidence(
    project: str,
    fact_id: str,
    snapshot_id: int,
    *,
    max_bytes: int = 4000,
    view: SnapshotView | None = None,
    check_stale: bool = True,
) -> dict[str, Any]:
    if not 256 <= int(max_bytes) <= 16_000:
        raise ValueError("evidence max bytes must be between 256 and 16000")
    if not re.fullmatch(r"f-[0-9a-f]{24}", fact_id):
        raise ValueError("invalid fact id")
    with connect() as db:
        handle = db.execute(
            """SELECT * FROM evidence_handles
               WHERE fact_id=? AND project=? AND snapshot_id=?""",
            (fact_id, project, snapshot_id),
        ).fetchone()
    if handle is None:
        raise ValueError(f"unknown fact id for snapshot {snapshot_id}: {fact_id}")
    snapshot_view = view or SnapshotView.load(project, snapshot_id)
    row = snapshot_view.by_path_id[handle["path_id"]]
    if row["category"] not in SAFE_CATEGORIES:
        raise ValueError("evidence content is unavailable for this classification")
    text = _blob_text(row, snapshot_view)
    if text is None:
        raise ValueError("snapshot evidence content is unavailable")
    lines = text.splitlines()
    start, end = int(handle["line_start"]), int(handle["line_end"])
    lo, hi = max(1, start - 3), min(len(lines), end + 3)
    candidate = {
        "path_id": row["path_id"], "line_start": start, "line_end": end,
        "content_hash": row["sha256"], "path": row["path"],
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "fact_id": fact_id,
        "snapshot": snapshot_id,
        "path_id": row["path_id"],
        "path": row["path"],
        "line_start": lo,
        "line_end": hi,
        "content_hash": row["sha256"],
        "text": _truncate_utf8(
            redact_text("\n".join(lines[lo - 1:hi])), int(max_bytes)
        ),
        "stale_snapshot": (
            _stale_evidence(
                project, snapshot_id, [candidate], view=snapshot_view
            )
            if check_stale else None
        ),
    }


def get_proof_bundle(project: str, proof_bundle_id: str) -> dict[str, Any]:
    if not re.fullmatch(r"pb-[0-9a-f]{24}", proof_bundle_id):
        raise ValueError("invalid proof bundle id")
    with connect() as db:
        row = db.execute(
            """SELECT payload_json FROM proof_bundles
               WHERE proof_bundle_id=? AND project=?""",
            (proof_bundle_id, project),
        ).fetchone()
    if row is None:
        raise ValueError(f"unknown proof bundle: {proof_bundle_id}")
    payload = json.loads(row["payload_json"])
    if payload.get("proof_policy_version") != PROOF_POLICY_VERSION:
        payload["evidence_coverage"] = "partial"
        payload["compression_relaxed"] = True
        payload["frontier_review_required"] = True
        payload["decision_readiness"] = "proof_rebuild_required"
        quality_gate = payload.setdefault("quality_gate", {})
        quality_gate["passed"] = False
        quality_gate["frontier_review_required"] = True
        for claim in payload.get("claims", []):
            claim["status"] = "unresolved"
            claim["statement"] = (
                "Proof policy is stale; rebuild before drawing a conclusion."
            )
        payload["unresolved"] = [
            *payload.get("unresolved", []),
            {
                "kind": "proof_policy_stale",
                "value": PROOF_POLICY_VERSION,
            },
        ]
        return payload
    facts = payload.get("facts", [])
    handles = _load_handles(
        project, payload["snapshot"]["id"],
        [item["fact_id"] for item in facts],
    )
    stale = _stale_evidence(
        project, payload["snapshot"]["id"], handles
    )
    payload["stale_snapshot"] = stale
    if stale:
        payload["evidence_coverage"] = "partial"
        payload["compression_relaxed"] = True
        payload.setdefault("quality_gate", {})["passed"] = False
        if not payload.get("frontier_review_required"):
            payload["decision_readiness"] = "additional_evidence_required"
        for claim in payload.get("claims", []):
            claim["status"] = "unresolved"
            claim["statement"] = (
                "Snapshot evidence is stale; rebuild before drawing a conclusion."
            )
        payload["unresolved"] = [
            *payload.get("unresolved", []),
            {"kind": "stale_snapshot", "value": "related_files_changed"},
        ]
    return payload


def proof_delta(
    project: str, proof_bundle_id: str, base_bundle_id: str
) -> dict[str, Any]:
    """Return only conservatively proven changes between compatible bundles."""
    current = get_proof_bundle(project, proof_bundle_id)
    try:
        base = get_proof_bundle(project, base_bundle_id)
    except ValueError:
        output = {
            "schema_version": SCHEMA_VERSION,
            "schema_compatibility": ["2.0", "1.1", "1.0"],
            "delivery_mode": "full",
            "proof_bundle_id": proof_bundle_id,
            "base_bundle_id": base_bundle_id,
            "fallback_reasons": ["base_bundle_unavailable"],
            "bundle": current,
            "metrics": {},
        }
        _finalize_delivery_metrics(output, _json_bytes(current), 0)
        return output
    compatibility_errors = []
    if current["task_contract"] != base.get("task_contract"):
        compatibility_errors.append("task_contract_changed")
    if current.get("proof_policy_version") != base.get("proof_policy_version"):
        compatibility_errors.append("proof_policy_changed")
    if (
        current.get("fact_budget", {}).get("effective")
        != base.get("fact_budget", {}).get("effective")
    ):
        compatibility_errors.append("fact_budget_changed")
    if compatibility_errors:
        output = {
            "schema_version": SCHEMA_VERSION,
            "schema_compatibility": ["2.0", "1.1", "1.0"],
            "delivery_mode": "full",
            "proof_bundle_id": proof_bundle_id,
            "base_bundle_id": base_bundle_id,
            "fallback_reasons": compatibility_errors,
            "bundle": current,
        }
        output["metrics"] = {}
        _finalize_delivery_metrics(output, _json_bytes(current), 0)
        return output

    base_records = _fact_records(project, base)
    current_records = _fact_records(project, current)
    base_exact = {
        (
            item["path_id"], item["line_start"], item["line_end"],
            item["content_hash"], item["class"],
        ): item
        for item in base_records
    }
    base_location = {
        (
            item["path_id"], item["line_start"], item["line_end"], item["class"],
        ): item
        for item in base_records
    }
    unchanged = []
    added = []
    updated = []
    matched_base_ids: set[str] = set()
    for fact in current_records:
        exact_key = (
            fact["path_id"], fact["line_start"], fact["line_end"],
            fact["content_hash"], fact["class"],
        )
        location_key = (
            fact["path_id"], fact["line_start"], fact["line_end"], fact["class"],
        )
        previous = base_exact.get(exact_key)
        if previous is not None:
            matched_base_ids.add(previous["fact_id"])
            unchanged.append({
                "fact_id": fact["fact_id"],
                "base_fact_id": previous["fact_id"],
            })
            continue
        previous = base_location.get(location_key)
        compact = {
            key: fact[key] for key in ("fact_id", "class", "relevance")
        }
        if previous is None:
            added.append(compact)
        else:
            matched_base_ids.add(previous["fact_id"])
            updated.append({
                **compact,
                "base_fact_id": previous["fact_id"],
                "change": "content_changed",
            })
    removed = [
        item["fact_id"] for item in base_records
        if item["fact_id"] not in matched_base_ids
    ]
    quality_fields = (
        "evidence_coverage", "structural_evidence_coverage",
        "substantive_evidence_verified", "stale_snapshot",
        "compression_relaxed", "frontier_review_required",
        "decision_readiness", "coverage_matrix", "unresolved",
        "quality_gate", "impact_scope",
    )
    quality_changes = {
        field: {"before": base.get(field), "after": current.get(field)}
        for field in quality_fields
        if base.get(field) != current.get(field)
    }
    output = {
        "schema_version": SCHEMA_VERSION,
        "schema_compatibility": ["2.0", "1.1", "1.0"],
        "delivery_mode": "delta",
        "proof_bundle_id": proof_bundle_id,
        "base_bundle_id": base_bundle_id,
        "snapshot": current["snapshot"],
        "task_contract": current["task_contract"],
        "quality": {
            "evidence_coverage": current["evidence_coverage"],
            "stale_snapshot": current["stale_snapshot"],
            "frontier_review_required": current["frontier_review_required"],
            "decision_readiness": current["decision_readiness"],
        },
        "added_facts": added,
        "updated_facts": updated,
        "removed_fact_ids": removed,
        "quality_changes": quality_changes,
        "unchanged_fact_count": len(unchanged),
        "base_required": True,
        "fallback_required_when_base_unavailable": True,
    }
    output["metrics"] = {}
    _finalize_delivery_metrics(output, _json_bytes(current), len(unchanged))
    record_run(project, "proof_delta", 0, {
        "proof_bundle_id": proof_bundle_id,
        "base_bundle_id": base_bundle_id,
        **output["metrics"],
    })
    return output


def expand_evidence(
    project: str,
    proof_bundle_id: str,
    fact_id: str,
    *,
    detail: bool = False,
    max_bytes: int | None = None,
) -> dict[str, Any]:
    proof = get_proof_bundle(project, proof_bundle_id)
    fact_ids = {item["fact_id"] for item in proof.get("facts", [])}
    if fact_id not in fact_ids:
        raise ValueError("fact does not belong to proof bundle")
    limit = int(max_bytes if max_bytes is not None else (8000 if detail else 800))
    evidence = get_evidence(
        project, fact_id, proof["snapshot"]["id"], max_bytes=limit
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "proof_bundle_id": proof_bundle_id,
        "expansion": "detail" if detail else "summary",
        "fact": evidence,
        "max_bytes": limit,
        "actual_text_bytes": len(evidence["text"].encode("utf-8")),
        "secret_redaction_applied": True,
    }


def proof_handoff(project: str, proof_bundle_id: str) -> dict[str, Any]:
    proof = get_proof_bundle(project, proof_bundle_id)
    unresolved = [
        item.get("kind", "unknown") for item in proof.get("unresolved", [])
    ][:5]
    message = (
        f"Use Philip bundle {proof_bundle_id} at snapshot "
        f"{proof['snapshot']['id']}. Coverage: {proof['evidence_coverage']}. "
        f"Stale: {str(proof['stale_snapshot']).lower()}. Frontier review: "
        f"{str(proof['frontier_review_required']).lower()}. "
        f"Unresolved: {', '.join(unresolved) if unresolved else 'none'}. "
        "Retrieve the bundle before deciding; do not reread unchanged facts."
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "proof_bundle_id": proof_bundle_id,
        "snapshot": proof["snapshot"],
        "message": message,
        "base_bundle_required_for_delta": True,
    }


def task_capsule(project: str, proof_bundle_id: str) -> dict[str, Any]:
    proof = get_proof_bundle(project, proof_bundle_id)
    return {
        "schema_version": SCHEMA_VERSION,
        "capsule_id": "tc-" + proof_bundle_id[3:],
        "proof_bundle_id": proof_bundle_id,
        "task_contract": proof["task_contract"],
        "snapshot": proof["snapshot"],
        "claims": proof["claims"],
        "coverage_matrix": proof["coverage_matrix"],
        "evidence_coverage": proof["evidence_coverage"],
        "fact_ids": [item["fact_id"] for item in proof["facts"]],
        "unresolved": proof["unresolved"],
        "stale_snapshot": proof["stale_snapshot"],
        "next_action": (
            "expand_missing_evidence"
            if proof["unresolved"] or proof["stale_snapshot"]
            else "ready_for_codex_reasoning"
        ),
    }


def local_answer(
    project: str, question: str, *, snapshot_id: int | None = None
) -> dict[str, Any]:
    factual = bool(re.search(
        r"(?i)\b(where|locate|definition|defined|import|count|changed|which file)\b|"
        r"場所|定義|どこ|import|件数|変更ファイル",
        question,
    ))
    if not factual:
        return {
            "schema_version": SCHEMA_VERSION,
            "completed_locally": False,
            "reason": "reasoning_required",
            "recommended_command": "proof build",
        }
    proof = build_proof_bundle(
        project, question, snapshot_id=snapshot_id, max_facts=10
    )
    eligible = (
        proof["evidence_coverage"] == "sufficient"
        and not proof["stale_snapshot"]
        and not proof["unresolved"]
        and not proof["quality_gate"]["risk_reasons"]
    )
    locations = []
    if eligible:
        for item in proof["facts"]:
            detail = get_evidence(
                project, item["fact_id"], proof["snapshot"]["id"]
            )
            locations.append({
                "fact_id": item["fact_id"], "path": detail["path"],
                "line_start": detail["line_start"],
                "line_end": detail["line_end"],
                "relevance": item["relevance"],
            })
    return {
        "schema_version": SCHEMA_VERSION,
        "completed_locally": eligible,
        "reason": (
            "verifiable_repository_fact" if eligible
            else "quality_gate_not_satisfied"
        ),
        "snapshot": proof["snapshot"],
        "facts": locations,
        "proof_bundle_id": proof["proof_bundle_id"],
        "evidence_coverage": proof["evidence_coverage"],
        "unresolved": proof["unresolved"],
    }
