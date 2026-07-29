"""Receiver-aware, exact evidence delivery for Philip Themis.

Only acknowledged evidence may be referenced or used as an exact patch base.
Every patch is locally reconstructed and hash-checked before it can leave the
process.  The registered repository remains read-only.
"""
from __future__ import annotations

import difflib
import hashlib
import json
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .context import _stale_evidence
from .evidence import build_proof_bundle, get_evidence
from .indexer import index
from .snapshot_view import SnapshotView
from .store import connect, project as project_row, record_run

SCHEMA_VERSION = "2.2"
SCHEMA_COMPATIBILITY = ["2.1", "2.0", "1.1", "1.0"]
DELIVERY_POLICY_VERSION = "thoth-delivery-v1"
RECEIVER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
DELIVERY_RE = re.compile(r"^ed-[0-9a-f]{24}$")
PROFILE_BYTES = {"compact": 800, "standard": 1600, "review": 4000}
PATCH_MAX_RATIO = 0.6


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")


def _digest(*values: object) -> str:
    return hashlib.sha256(_canonical(values)).hexdigest()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime) -> str:
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _validate_receiver(receiver_id: str) -> str:
    if not RECEIVER_RE.fullmatch(receiver_id):
        raise ValueError(
            "receiver must be 1-128 characters using letters, digits, . _ : -"
        )
    return receiver_id


def make_exact_patch(base: str, current: str) -> list[dict[str, Any]]:
    """Create deterministic line operations that exactly reconstruct current."""
    before = base.split("\n")
    after = current.split("\n")
    matcher = difflib.SequenceMatcher(a=before, b=after, autojunk=False)
    operations: list[dict[str, Any]] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        operations.append({
            "at": i1,
            "delete": i2 - i1,
            "insert": after[j1:j2],
        })
    return operations


def apply_exact_patch(base: str, operations: list[dict[str, Any]]) -> str:
    """Apply Hermes line operations; used by verification and client tests."""
    lines = base.split("\n")
    offset = 0
    for operation in operations:
        at = int(operation["at"]) + offset
        delete = int(operation["delete"])
        insert = list(operation["insert"])
        if at < 0 or delete < 0 or at + delete > len(lines):
            raise ValueError("invalid exact patch operation")
        lines[at:at + delete] = insert
        offset += len(insert) - delete
    return "\n".join(lines)


def _proof_fragments(
    project: str, proof: dict[str, Any], profile: str
) -> tuple[list[dict[str, Any]], bool]:
    max_bytes = PROFILE_BYTES[profile]
    fragments: list[dict[str, Any]] = []
    snapshot_id = int(proof["snapshot"]["id"])
    view = SnapshotView.load(project, snapshot_id)
    for fact in proof.get("facts", []):
        evidence = get_evidence(
            project,
            fact["fact_id"],
            snapshot_id,
            max_bytes=max_bytes,
            view=view,
            check_stale=False,
        )
        text = evidence["text"]
        body_hash = _digest("redacted-body", text)
        fragment_id = "ef-" + _digest(
            evidence["path_id"],
            fact["class"],
            body_hash,
            evidence["content_hash"],
        )[:24]
        fragments.append({
            "fragment_id": fragment_id,
            "body_hash": body_hash,
            "fact_id": fact["fact_id"],
            "path_id": evidence["path_id"],
            "path": evidence["path"],
            "class": fact["class"],
            "relevance": fact.get("relevance"),
            "line_start": int(evidence["line_start"]),
            "line_end": int(evidence["line_end"]),
            "content_hash": evidence["content_hash"],
            "envelope_hash": _digest(
                "file-envelope", evidence["content_hash"]
            ),
            "text": text,
        })
    stale = _stale_evidence(
        project,
        snapshot_id,
        [
            {
                "path_id": fragment["path_id"],
                "content_hash": fragment["content_hash"],
            }
            for fragment in fragments
        ],
        view=view,
    )
    return fragments, stale


def _known_evidence(project: str, receiver_id: str) -> list[dict[str, Any]]:
    with connect() as db:
        records = db.execute(
            """SELECT * FROM receiver_evidence
               WHERE project=? AND receiver_id=?
               ORDER BY path_id,evidence_class,line_start,updated_at DESC""",
            (project, receiver_id),
        ).fetchall()
    return [dict(record) for record in records]


def _latest_acknowledged_delivery(
    project: str, receiver_id: str
) -> tuple[str, dict[str, Any]] | None:
    with connect() as db:
        row = db.execute(
            """SELECT delivery_id,payload_json FROM evidence_deliveries
               WHERE project=? AND receiver_id=? AND state='acknowledged'
               ORDER BY acknowledged_at DESC,created_at DESC LIMIT 1""",
            (project, receiver_id),
        ).fetchone()
    if row is None:
        return None
    return row["delivery_id"], json.loads(row["payload_json"])


def _delivery_content(
    fragments: list[dict[str, Any]],
    known: list[dict[str, Any]],
    *,
    allow_patch: bool,
) -> tuple[dict[str, Any], dict[str, Any]]:
    paths: dict[str, dict[str, str]] = {}
    path_refs: dict[str, str] = {}
    for fragment in fragments:
        if fragment["path_id"] not in path_refs:
            ref = f"p{len(path_refs) + 1}"
            path_refs[fragment["path_id"]] = ref
            paths[ref] = {
                "path_id": fragment["path_id"],
                "path": fragment["path"],
            }
    known_by_fragment = {
        item["fragment_id"]: item for item in known
    }
    known_by_location: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for item in known:
        known_by_location.setdefault(
            (item["path_id"], item["evidence_class"]), []
        ).append(item)

    full: list[dict[str, Any]] = []
    patches: list[dict[str, Any]] = []
    references: list[dict[str, Any]] = []
    private: list[dict[str, Any]] = []
    for fragment in fragments:
        common = {
            "fragment_id": fragment["fragment_id"],
            "fact_id": fragment["fact_id"],
            "path_ref": path_refs[fragment["path_id"]],
            "class": fragment["class"],
            "relevance": fragment["relevance"],
            "lines": [fragment["line_start"], fragment["line_end"]],
            "body_hash": fragment["body_hash"],
            "envelope_hash": fragment["envelope_hash"],
        }
        private.append(fragment)
        acknowledged = known_by_fragment.get(fragment["fragment_id"])
        if (
            acknowledged is not None
            and acknowledged["body_hash"] == fragment["body_hash"]
        ):
            references.append({
                **common,
                "base_delivery_id": acknowledged[
                    "acknowledged_delivery_id"
                ],
            })
            continue
        patch_added = False
        if allow_patch:
            candidates = known_by_location.get(
                (fragment["path_id"], fragment["class"]), []
            )
            if candidates:
                base = min(
                    candidates,
                    key=lambda item: abs(
                        int(item["line_start"]) - fragment["line_start"]
                    ),
                )
                operations = make_exact_patch(
                    base["redacted_text"], fragment["text"]
                )
                reconstructed = apply_exact_patch(
                    base["redacted_text"], operations
                )
                patch_item = {
                    **common,
                    "base_fragment_id": base["fragment_id"],
                    "base_delivery_id": base["acknowledged_delivery_id"],
                    "operations": operations,
                    "algorithm": "exact_line_ops_v1",
                    "locally_verified": True,
                    "result_body_hash": _digest(
                        "redacted-body", reconstructed
                    ),
                }
                full_item = {**common, "text": fragment["text"]}
                if (
                    operations
                    and
                    reconstructed == fragment["text"]
                    and patch_item["result_body_hash"] == fragment["body_hash"]
                    and len(_canonical(patch_item))
                    < len(_canonical(full_item)) * PATCH_MAX_RATIO
                ):
                    patches.append(patch_item)
                    patch_added = True
        if not patch_added:
            full.append({**common, "text": fragment["text"]})

    if full and not patches and not references:
        mode = "full"
    elif references and not full and not patches:
        mode = "reference"
    elif patches and not full and not references:
        mode = "patch"
    else:
        mode = "mixed"
    content = {
        "mode": mode,
        "paths": paths,
        "full_fragments": full,
        "patches": patches,
        "references": references,
    }
    counts = {
        "full": len(full),
        "patch": len(patches),
        "reference": len(references),
    }
    return content, {"fragments": private, "counts": counts}


def _quality_summary(proof: dict[str, Any]) -> dict[str, Any]:
    return {
        "proof_bundle_id": proof["proof_bundle_id"],
        "task_contract": proof["task_contract"],
        "snapshot": proof["snapshot"],
        "evidence_coverage": proof["evidence_coverage"],
        "structural_evidence_coverage": proof[
            "structural_evidence_coverage"
        ],
        "substantive_evidence_verified": proof[
            "substantive_evidence_verified"
        ],
        "stale_snapshot": proof["stale_snapshot"],
        "compression_relaxed": proof["compression_relaxed"],
        "frontier_review_required": proof["frontier_review_required"],
        "decision_readiness": proof["decision_readiness"],
        "coverage_matrix": proof["coverage_matrix"],
        "impact_scope": proof["impact_scope"],
        "unresolved": proof["unresolved"],
        "counter_evidence_candidates": proof[
            "counter_evidence_candidates"
        ],
        "quality_gate": proof["quality_gate"],
        "requested_files": proof.get("requested_files", []),
        "changed_files": proof.get("changed_files", []),
    }


def prepare_delivery(
    project: str,
    proof: dict[str, Any],
    receiver_id: str,
    *,
    profile: str = "compact",
    ttl_hours: int = 24,
    force_full: bool = False,
) -> dict[str, Any]:
    receiver = _validate_receiver(receiver_id)
    if profile not in PROFILE_BYTES:
        raise ValueError("profile must be compact, standard, or review")
    if not 1 <= int(ttl_hours) <= 168:
        raise ValueError("delivery ttl must be between 1 and 168 hours")
    effective_profile = (
        "review" if proof["compression_relaxed"] else profile
    )
    fragments, final_stale = _proof_fragments(
        project, proof, effective_profile
    )
    if final_stale and effective_profile != "review":
        effective_profile = "review"
        fragments, final_stale = _proof_fragments(
            project, proof, effective_profile
        )
    known = [] if force_full else _known_evidence(project, receiver)
    base_delivery = (
        None
        if force_full
        else _latest_acknowledged_delivery(project, receiver)
    )
    delivery, private = _delivery_content(
        fragments, known, allow_patch=True
    )
    quality = _quality_summary(proof)
    if final_stale:
        quality["stale_snapshot"] = True
        quality["evidence_coverage"] = "partial"
        quality["decision_readiness"] = "additional_evidence_required"
        quality["quality_gate"] = {
            **quality["quality_gate"],
            "passed": False,
        }
        quality["unresolved"] = [
            *quality["unresolved"],
            {
                "kind": "stale_snapshot",
                "value": "related_files_changed_during_prepare",
            },
        ]
    quality_hash = _digest("quality-summary", quality)
    quality_ref: dict[str, Any] | None = None
    if (
        base_delivery is not None
        and base_delivery[1].get("quality_hash") == quality_hash
    ):
        previous_ref = base_delivery[1].get("quality_ref") or {}
        quality_ref = {
            "base_delivery_id": previous_ref.get(
                "base_delivery_id", base_delivery[0]
            ),
            "quality_hash": quality_hash,
        }
    required_bases = {
        item["base_delivery_id"]
        for item in [
            *delivery["patches"],
            *delivery["references"],
        ]
    }
    if quality_ref is not None:
        required_bases.add(quality_ref["base_delivery_id"])
    delivery["base_required"] = bool(required_bases)
    delivery["required_base_delivery_ids"] = sorted(required_bases)
    delivery["fallback_required_when_base_unavailable"] = bool(
        required_bases
    )
    full_content, _ = _delivery_content(
        fragments, [], allow_patch=False
    )
    full_content["base_required"] = False
    full_content["required_base_delivery_ids"] = []
    full_content["fallback_required_when_base_unavailable"] = False
    input_digest = _digest(
        DELIVERY_POLICY_VERSION,
        project,
        receiver,
        proof["proof_bundle_id"],
        profile,
        effective_profile,
        force_full,
        [fragment["fragment_id"] for fragment in fragments],
    )
    now = _utcnow()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            """SELECT * FROM evidence_deliveries
               WHERE project=? AND receiver_id=? AND input_digest=?
                 AND state='prepared'""",
            (project, receiver, input_digest),
        ).fetchone()
        if existing is not None:
            if _parse_time(existing["expires_at"]) > now:
                cached = json.loads(existing["payload_json"])
                cached["cache"] = {"hit": True}
                return cached
            db.execute(
                """UPDATE evidence_deliveries SET state='expired'
                   WHERE delivery_id=? AND state='prepared'""",
                (existing["delivery_id"],),
            )
        delivery_id = "ed-" + uuid.uuid4().hex[:24]
        expires_at = _iso(now + timedelta(hours=int(ttl_hours)))
        output: dict[str, Any] = {
            "schema_version": SCHEMA_VERSION,
            "schema_compatibility": SCHEMA_COMPATIBILITY,
            "delivery_policy_version": DELIVERY_POLICY_VERSION,
            "codename": "Themis",
            "operation": "prepare",
            "read_only": True,
            "repository_modified": False,
            "secret_redaction_applied": True,
            "delivery_id": delivery_id,
            "receiver_id": receiver,
            "expires_at": expires_at,
            "requested_profile": profile,
            "effective_profile": effective_profile,
            "force_full": bool(force_full),
            "quality_hash": quality_hash,
            "delivery": delivery,
            "metrics": {},
            "cache": {"hit": False},
        }
        if quality_ref is None:
            output["quality"] = quality
        else:
            output["quality_ref"] = quality_ref
        measured_output = {
            key: value for key, value in output.items()
            if key != "metrics"
        }
        full_output = {
            key: value
            for key, value in measured_output.items()
            if key != "quality_ref"
        }
        full_output["quality"] = quality
        full_output["delivery"] = full_content
        full_bytes = len(_canonical(full_output))
        transmitted_bytes = len(_canonical(measured_output))
        output["metrics"] = {
            "candidate_bytes": full_bytes,
            "full_bytes": full_bytes,
            "transmitted_bytes": transmitted_bytes,
            "suppressed_bytes": max(0, full_bytes - transmitted_bytes),
            "reduction_rate": (
                round(max(0, full_bytes - transmitted_bytes) / full_bytes, 4)
                if full_bytes else 0
            ),
            "full_fragment_count": private["counts"]["full"],
            "patch_fragment_count": private["counts"]["patch"],
            "reference_fragment_count": private["counts"]["reference"],
            "estimated_tokens": (transmitted_bytes + 3) // 4,
            "measurement_scope": "utf8_compact_json_before_envelope",
        }
        db.execute(
            """INSERT INTO evidence_deliveries(
               delivery_id,project,receiver_id,proof_bundle_id,snapshot_id,
               profile,state,input_digest,payload_json,private_fragments_json,
               expires_at)
               VALUES(?,?,?,?,?,?,'prepared',?,?,?,?)""",
            (
                delivery_id,
                project,
                receiver,
                proof["proof_bundle_id"],
                int(proof["snapshot"]["id"]),
                effective_profile,
                input_digest,
                json.dumps(output, ensure_ascii=False, separators=(",", ":")),
                json.dumps(
                    private["fragments"],
                    ensure_ascii=False,
                    separators=(",", ":"),
                ),
                expires_at,
            ),
        )
    record_run(project, "evidence_delivery", 0, {
        "delivery_id": delivery_id,
        "receiver_id": receiver,
        "mode": delivery["mode"],
        **output["metrics"],
    })
    return output


def prepare_task(
    project: str,
    task: str,
    receiver_id: str,
    *,
    criteria: list[str] | None = None,
    snapshot_id: int | None = None,
    max_facts: int | None = None,
    profile: str = "compact",
    force_full: bool = False,
) -> dict[str, Any]:
    started = time.perf_counter()
    selected = snapshot_id
    index_result: dict[str, Any] | None = None
    if selected is None:
        root = Path(project_row(project)["root"])
        index_result = index(project, root)
        selected = int(index_result["snapshot"])
    proof = build_proof_bundle(
        project,
        task,
        criteria=criteria,
        snapshot_id=selected,
        max_facts=max_facts,
    )
    output = prepare_delivery(
        project,
        proof,
        receiver_id,
        profile=profile,
        force_full=force_full,
    )
    from .savings import record_prepare_measurement

    output["savings"] = record_prepare_measurement(
        project,
        task,
        output,
        criteria=criteria,
        proof=proof,
        local_runtime_ms=round((time.perf_counter() - started) * 1000),
        index_result=index_result,
    )
    return output


def acknowledge_delivery(
    project: str, delivery_id: str, receiver_id: str
) -> dict[str, Any]:
    receiver = _validate_receiver(receiver_id)
    if not DELIVERY_RE.fullmatch(delivery_id):
        raise ValueError("invalid delivery id")
    now = _utcnow()
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """SELECT * FROM evidence_deliveries
               WHERE delivery_id=? AND project=?""",
            (delivery_id, project),
        ).fetchone()
        if row is None:
            raise ValueError("unknown delivery")
        if row["receiver_id"] != receiver:
            raise ValueError("delivery belongs to a different receiver")
        if row["state"] == "acknowledged":
            known = db.execute(
                """SELECT COUNT(*) AS n FROM receiver_evidence
                   WHERE project=? AND receiver_id=?""",
                (project, receiver),
            ).fetchone()["n"]
            return {
                "schema_version": SCHEMA_VERSION,
                "delivery_id": delivery_id,
                "receiver_id": receiver,
                "state": "acknowledged",
                "idempotent": True,
                "known_fragment_count": int(known),
            }
        if row["state"] != "prepared" or _parse_time(row["expires_at"]) <= now:
            db.execute(
                """UPDATE evidence_deliveries SET state='expired'
                   WHERE delivery_id=? AND state='prepared'""",
                (delivery_id,),
            )
            raise ValueError("delivery expired before acknowledgement")
        fragments = json.loads(row["private_fragments_json"])
        for fragment in fragments:
            db.execute(
                """INSERT INTO receiver_evidence(
                   project,receiver_id,fragment_id,body_hash,path_id,
                   evidence_class,line_start,line_end,redacted_text,
                   content_hash,acknowledged_delivery_id)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(project,receiver_id,fragment_id) DO UPDATE SET
                     body_hash=excluded.body_hash,
                     path_id=excluded.path_id,
                     evidence_class=excluded.evidence_class,
                     line_start=excluded.line_start,
                     line_end=excluded.line_end,
                     redacted_text=excluded.redacted_text,
                     content_hash=excluded.content_hash,
                     acknowledged_delivery_id=excluded.acknowledged_delivery_id,
                     updated_at=CURRENT_TIMESTAMP""",
                (
                    project,
                    receiver,
                    fragment["fragment_id"],
                    fragment["body_hash"],
                    fragment["path_id"],
                    fragment["class"],
                    fragment["line_start"],
                    fragment["line_end"],
                    fragment["text"],
                    fragment["content_hash"],
                    delivery_id,
                ),
            )
        db.execute(
            """UPDATE evidence_deliveries
               SET state='acknowledged',acknowledged_at=?
               WHERE delivery_id=? AND state='prepared'""",
            (_iso(now), delivery_id),
        )
        known = db.execute(
            """SELECT COUNT(*) AS n FROM receiver_evidence
               WHERE project=? AND receiver_id=?""",
            (project, receiver),
        ).fetchone()["n"]
    record_run(project, "delivery_acknowledged", 0, {
        "delivery_id": delivery_id,
        "receiver_id": receiver,
        "fragment_count": len(fragments),
    })
    from .savings import acknowledge_measurement

    acknowledge_measurement(project, delivery_id)
    return {
        "schema_version": SCHEMA_VERSION,
        "schema_compatibility": SCHEMA_COMPATIBILITY,
        "delivery_id": delivery_id,
        "receiver_id": receiver,
        "state": "acknowledged",
        "idempotent": False,
        "acknowledged_fragment_count": len(fragments),
        "known_fragment_count": int(known),
    }


def delivery_status(project: str, receiver_id: str) -> dict[str, Any]:
    receiver = _validate_receiver(receiver_id)
    now = _utcnow()
    with connect() as db:
        db.execute(
            """UPDATE evidence_deliveries SET state='expired'
               WHERE project=? AND receiver_id=? AND state='prepared'
                 AND expires_at<=?""",
            (project, receiver, _iso(now)),
        )
        states = db.execute(
            """SELECT state,COUNT(*) AS n FROM evidence_deliveries
               WHERE project=? AND receiver_id=? GROUP BY state""",
            (project, receiver),
        ).fetchall()
        known = db.execute(
            """SELECT COUNT(*) AS n FROM receiver_evidence
               WHERE project=? AND receiver_id=?""",
            (project, receiver),
        ).fetchone()["n"]
        latest = db.execute(
            """SELECT delivery_id,state,proof_bundle_id,snapshot_id,profile,
                      expires_at,created_at,acknowledged_at
               FROM evidence_deliveries
               WHERE project=? AND receiver_id=?
               ORDER BY created_at DESC LIMIT 10""",
            (project, receiver),
        ).fetchall()
    from .savings import backfill_savings

    backfill_savings(project)
    return {
        "schema_version": SCHEMA_VERSION,
        "schema_compatibility": SCHEMA_COMPATIBILITY,
        "receiver_id": receiver,
        "known_fragment_count": int(known),
        "delivery_states": {
            row["state"]: int(row["n"]) for row in states
        },
        "recent_deliveries": [dict(row) for row in latest],
        "content_included": False,
    }
