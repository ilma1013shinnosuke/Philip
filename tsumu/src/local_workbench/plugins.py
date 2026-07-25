from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .reports import rows

# Domain plugins consume the common read-only index.

_ADAPTER_RULES = {
    "timeout": ("timeout", "deadline"),
    "retry": ("retry", "backoff"),
    "missingness": ("missing", "gap", "absent", "欠損"),
    "quality": ("quality", "valid", "confidence", "品質"),
    "result_confirmation": ("confirm", "verify", "ack", "result", "確認"),
}
_LAYER_PATTERNS = {
    "collection": re.compile(r"(collect|reader|sensor|adapter|ingest)", re.I),
    "storage": re.compile(r"(store|storage|repository|database|history|persist)", re.I),
    "decision": re.compile(r"(decision|rule|judge|policy|planner)", re.I),
    "execution": re.compile(r"(executor|actuator|command|operation|writer)", re.I),
}


def _metadata(row: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]], str]:
    """Return only index metadata; domain checks never open project files."""
    symbols = json.loads(row["symbols_json"] or "[]")
    findings = json.loads(row["findings_json"] or "[]")
    searchable = " ".join(
        [str(row["path"])]
        + [str(item.get("name", "")) for item in symbols]
        + [str(item.get("kind", "")) for item in findings]
    ).lower()
    return symbols, findings, searchable


def _locations(path: str, symbols: list[dict[str, Any]], terms: tuple[str, ...]) -> list[dict[str, Any]]:
    hits = []
    for symbol in symbols:
        if any(term in str(symbol.get("name", "")).lower() for term in terms):
            hits.append({"path": path, "line": int(symbol.get("line", 1))})
    return hits[:5]


def homecore_adapters(project_name: str, snapshot_id: int | None = None) -> dict[str, Any]:
    adapters: dict[str, dict[str, Any]] = {}
    for row in rows(project_name, snapshot_id):
        symbols, _, searchable = _metadata(row)
        adapter_symbols = [
            str(symbol.get("name", "")) for symbol in symbols
            if "adapter" in str(symbol.get("name", "")).lower()
        ]
        keys = adapter_symbols or ([Path(row["path"]).stem] if "adapter" in row["path"].lower() else [])
        for key in keys:
            item = adapters.setdefault(key, {
                "name": key, "files": [], "confirmed_version": None,
                "rules": {rule: {"status": "unverified", "evidence": []} for rule in _ADAPTER_RULES},
                "unverified": [],
            })
            if row["path"] not in item["files"]:
                item["files"].append(row["path"])
            for rule, terms in _ADAPTER_RULES.items():
                evidence = _locations(row["path"], symbols, terms)
                if any(term in searchable for term in terms):
                    item["rules"][rule] = {
                        "status": "observed",
                        "evidence": evidence or [{"path": row["path"]}],
                    }
    output = []
    for item in adapters.values():
        item["files"].sort()
        item["unverified"] = [
            rule for rule, result in item["rules"].items() if result["status"] == "unverified"
        ]
        output.append(item)
    return {
        "adapter_count": len(output), "adapters": sorted(output, key=lambda x: x["name"].lower())[:100],
        "analysis_source": "index_metadata_only", "read_only": True,
    }


def homecore_health(project_name: str, snapshot_id: int | None = None) -> dict[str, Any]:
    layers = {name: False for name in _LAYER_PATTERNS}
    layer_evidence: dict[str, list[dict[str, Any]]] = {name: [] for name in layers}
    boundary_violations = []
    boundary_mentions = {"test": [], "document": []}
    operation_loop_risks = []
    production_reader = production_executor = False
    for row in rows(project_name, snapshot_id):
        symbols, findings, searchable = _metadata(row)
        path = str(row["path"])
        parts = {part.lower() for part in Path(path).parts}
        category = row["category"] if "category" in row.keys() else (
            "test" if "tests" in parts or Path(path).name.startswith("test_")
            else "document" if Path(path).suffix.lower() in {".md", ".rst", ".txt"}
            else "generated" if parts & {"build", "dist", "cache", "generated"}
            else "source"
        )
        production = category == "source" and not parts & {"build", "dist", "cache", "generated"}
        symbol_names = " ".join(str(s.get("name", "")) for s in symbols).lower()
        for layer, pattern in _LAYER_PATTERNS.items():
            if pattern.search(searchable):
                layers[layer] = True
                if len(layer_evidence[layer]) < 5:
                    layer_evidence[layer].append({"path": row["path"]})
        has_reader = bool(re.search(r"(reader|read_|collect|sensor)", searchable))
        has_executor = bool(re.search(r"(executor|execute|actuat|write_|command)", searchable))
        if production:
            production_reader = production_reader or has_reader
            production_executor = production_executor or has_executor
        if has_reader and has_executor and production:
            boundary_violations.append({
                "kind": "reader_executor_same_file", "path": row["path"],
                "classification": "implementation_violation",
                "lines": sorted({
                    int(s.get("line", 1)) for s in symbols
                    if re.search(r"(read|collect|execut|actuat|write|command)", str(s.get("name", "")), re.I)
                })[:10],
            })
        elif has_reader and has_executor and category in boundary_mentions:
            boundary_mentions[category].append({
                "path": row["path"],
                "classification": (
                    "test_boundary_evidence" if category == "test" else "documentation_mention"
                ),
            })
        loop_terms = bool(re.search(r"(loop|repeat|poll|reconcile|control)", symbol_names))
        executes = bool(re.search(r"(execut|actuat|command|operate|write)", searchable))
        risky_finding = next(
            (f for f in findings if f.get("kind") in {"unsafe_exception", "temporary", "todo"}), None
        )
        if production and loop_terms and executes and risky_finding:
            operation_loop_risks.append({
                "kind": "operation_loop_guard_unverified", "path": row["path"],
                "line": int(risky_finding.get("line", 1)),
                "signal": risky_finding.get("kind"),
            })
    separation: bool | str = (
        False if boundary_violations
        else True if production_reader and production_executor
        else "unknown"
    )
    return {
        "four_layers": layers,
        "layer_evidence": layer_evidence,
        "reader_executor_separated": separation,
        "boundary_violations": boundary_violations[:20],
        "boundary_mentions": {
            kind: items[:20] for kind, items in boundary_mentions.items()
        },
        "operation_loop_risks": operation_loop_risks[:20],
        "checks": {
            "device_or_network_mutation": "not_performed",
            "launchd": "not_inspected_in_mvp",
            "freshness": "requires dataset configuration",
        },
        "analysis_source": "index_metadata_only",
        "read_only": True,
    }


def stocks_dataset_status(project_name: str, snapshot_id: int | None = None) -> dict[str, Any]:
    data = rows(project_name, snapshot_id)
    candidates = [r for r in data if re.search(r"(price|ohlc|volume|financial|dividend|split|dataset|market)", r["path"], re.I)]
    categories = {
        name: sum(bool(re.search(pattern, r["path"], re.I)) for r in candidates)
        for name, pattern in {
            "raw": r"(^|/)raw/", "normalized": r"normali[sz]ed", "indicator": r"indicator",
            "prediction": r"predict", "corporate_action": r"(split|dividend|delist)",
        }.items()
    }
    required_metadata = ["source", "retrieved_at", "as_of", "quality", "missingness", "currency"]
    return {
        "candidate_files": len(candidates), "layers": categories,
        "required_metadata": required_metadata, "backtest_guards": [
            "look_ahead_bias", "survivorship_bias", "fees", "slippage", "tax",
            "dataset_version", "code_version", "condition_manifest",
        ],
        "live_trading": "not_implemented_and_separated",
    }
