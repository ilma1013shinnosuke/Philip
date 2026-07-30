"""Pure report shaping for the Philip savings ledger."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from .savings_measurement import TIME_ESTIMATOR, TOKEN_ESTIMATOR
from .savings_primitives import _json, _nonnegative_int, _parse_time

CONFIRMED_STATES = {"acknowledged", "finished"}


def sum_known(values: list[Any]) -> int | float | None:
    present = [value for value in values if value is not None]
    return sum(present) if present else None


def counterfactual(
    rows: list[Any],
    *,
    since: datetime | None = None,
) -> dict[str, Any] | None:
    groups: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
    for row in rows:
        if since is not None:
            started = _parse_time(row["started_at"])
            if started is None or started < since:
                continue
        record = _json(row["summary_json"])
        digest = record.get("task_contract_digest")
        route = record.get("route")
        if not digest or not route:
            continue
        key = (str(row["project"]), str(digest))
        groups.setdefault(key, {}).setdefault(str(route), record)
    comparisons = []
    for (project_name, digest), routes in groups.items():
        if "without_tsumu" not in routes or len(routes) < 2:
            continue
        values = {
            route: {
                "total_input_tokens": record.get("total_input_tokens"),
                "total_output_tokens": record.get("total_output_tokens"),
                "elapsed_seconds": record.get("elapsed_seconds"),
            }
            for route, record in sorted(routes.items())
        }
        target_route = next(
            (
                candidate
                for candidate in (
                    "philip_v14", "philip_v13", "philip_v1",
                    "tsumu_v04", "tsumu_v03",
                )
                if candidate in values
            ),
            sorted(
                route for route in values if route != "without_tsumu"
            )[-1],
        )
        baseline = values["without_tsumu"]
        target = values[target_route]
        baseline_record = routes["without_tsumu"]
        target_record = routes[target_route]
        target_passed = (
            target_record.get("tests_passed") is True
            and target_record.get("acceptance_criteria_passed") is True
        )
        baseline_quality = target_quality = None
        try:
            if baseline_record.get("quality_score") is not None:
                baseline_quality = float(baseline_record["quality_score"])
            if target_record.get("quality_score") is not None:
                target_quality = float(target_record["quality_score"])
        except (TypeError, ValueError):
            baseline_quality = target_quality = None
        quality_not_lower = (
            target_quality >= baseline_quality
            if baseline_quality is not None and target_quality is not None
            else True
        )
        quality_verified = target_passed and quality_not_lower
        elapsed_saved = (
            float(baseline["elapsed_seconds"]) - float(target["elapsed_seconds"])
            if baseline["elapsed_seconds"] is not None
            and target["elapsed_seconds"] is not None else None
        )
        baseline_tokens = (
            int(baseline["total_input_tokens"])
            + int(baseline["total_output_tokens"])
            if baseline["total_input_tokens"] is not None
            and baseline["total_output_tokens"] is not None else None
        )
        target_tokens = (
            int(target["total_input_tokens"])
            + int(target["total_output_tokens"])
            if target["total_input_tokens"] is not None
            and target["total_output_tokens"] is not None else None
        )
        comparisons.append({
            "project": project_name,
            "task_contract_digest": digest,
            "route_count": len(values),
            "routes": values,
            "baseline_route": "without_tsumu",
            "target_route": target_route,
            "actual_elapsed_seconds_saved": elapsed_saved,
            "actual_input_tokens_saved": (
                int(baseline["total_input_tokens"])
                - int(target["total_input_tokens"])
                if baseline["total_input_tokens"] is not None
                and target["total_input_tokens"] is not None else None
            ),
            "actual_output_tokens_saved": (
                int(baseline["total_output_tokens"])
                - int(target["total_output_tokens"])
                if baseline["total_output_tokens"] is not None
                and target["total_output_tokens"] is not None else None
            ),
            "actual_tokens_saved": (
                baseline_tokens - target_tokens
                if baseline_tokens is not None and target_tokens is not None
                else None
            ),
            "quality_verified": quality_verified,
            "quality_verification": {
                "tests_passed": target_record.get("tests_passed"),
                "acceptance_criteria_passed":
                    target_record.get("acceptance_criteria_passed"),
                "baseline_quality_score": baseline_quality,
                "target_quality_score": target_quality,
                "quality_not_lower": quality_not_lower,
            },
            "source": "same_task_contract_actual_experiments",
        })
    if not comparisons:
        return None
    return {
        "comparison_count": len(comparisons),
        "comparisons": comparisons,
        "actual_elapsed_seconds_saved": sum_known([
            item["actual_elapsed_seconds_saved"] for item in comparisons
        ]),
        "actual_input_tokens_saved": sum_known([
            item["actual_input_tokens_saved"] for item in comparisons
        ]),
        "actual_output_tokens_saved": sum_known([
            item["actual_output_tokens_saved"] for item in comparisons
        ]),
        "actual_tokens_saved": sum_known([
            item["actual_tokens_saved"] for item in comparisons
        ]),
        "quality_verified_comparison_count": sum(
            item["quality_verified"] for item in comparisons
        ),
        "verified_actual_elapsed_seconds_saved": sum_known([
            item["actual_elapsed_seconds_saved"]
            for item in comparisons if item["quality_verified"]
        ]),
        "verified_actual_tokens_saved": sum_known([
            item["actual_tokens_saved"]
            for item in comparisons if item["quality_verified"]
        ]),
        "estimated_values_included": False,
    }


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    delivery_rows = [
        row for row in rows if row["source_kind"] == "delivery"
    ]
    confirmed = [
        row for row in delivery_rows if row["state"] in CONFIRMED_STATES
    ]
    historical_context = [
        row for row in rows if row["source_kind"] == "context_pack"
    ]
    index_rows = [
        row for row in rows if row["source_kind"] == "run:index"
    ]
    states: dict[str, int] = {}
    sources: dict[str, int] = {}
    for row in rows:
        states[row["state"]] = states.get(row["state"], 0) + 1
        sources[row["source_kind"]] = sources.get(row["source_kind"], 0) + 1

    def hard_values(selected: list[dict[str, Any]], field: str) -> list[Any]:
        return [row["hard"].get(field) for row in selected]

    candidate = sum_known(hard_values(confirmed, "candidate_bytes")) or 0
    full = sum_known(hard_values(confirmed, "full_bytes")) or 0
    transmitted = sum_known(
        hard_values(confirmed, "transmitted_bytes")
    ) or 0
    suppressed = max(0, full - transmitted)
    estimated_tokens = sum_known([
        row["estimated"].get("estimated_saved_input_tokens")
        for row in confirmed
    ])
    estimate_rows = [*confirmed, *index_rows]
    time_ranges = [
        row["estimated"].get("estimated_total_avoidance_seconds_range")
        for row in estimate_rows
    ]
    time_ranges = [
        value for value in time_ranges
        if isinstance(value, list) and len(value) == 2
    ]
    external_rows = [row["hard"].get("external") or {} for row in confirmed]
    workflow_rows = [row["hard"].get("workflow") or {} for row in confirmed]
    quality_rows = [row["hard"].get("quality") or {} for row in confirmed]
    evidence_coverage: dict[str, int] = {}
    for quality in quality_rows:
        value = quality.get("evidence_coverage")
        if value is not None:
            evidence_coverage[str(value)] = (
                evidence_coverage.get(str(value), 0) + 1
            )
    quality_scores = [
        item.get("quality_score") for item in external_rows
        if item.get("quality_score") is not None
    ]
    historical_candidate = sum_known(
        hard_values(historical_context, "candidate_bytes")
    ) or 0
    historical_transmitted = sum_known(
        hard_values(historical_context, "transmitted_bytes")
    ) or 0
    repository_reread_bytes = sum_known([
        _nonnegative_int(
            row["hard"].get("repository_reread_bytes_avoided")
        )
        for row in index_rows
    ])
    basis_counts: dict[str, int] = {}
    for row in estimate_rows:
        for basis in row["estimated"].get("basis") or []:
            basis_counts[basis] = basis_counts.get(basis, 0) + 1
    return {
        "measurement_count": len(rows),
        "delivery_measurement_count": len(delivery_rows),
        "confirmed_delivery_count": len(confirmed),
        "states": states,
        "source_counts": sources,
        "coverage": {
            "confirmed_delivery_ratio": (
                round(len(confirmed) / len(delivery_rows), 4)
                if delivery_rows else None
            ),
            "external_token_measurements": sum(
                item.get("total_input_tokens") is not None
                or item.get("total_output_tokens") is not None
                for item in external_rows
            ),
            "external_elapsed_measurements": sum(
                item.get("task_elapsed_seconds") is not None
                for item in external_rows
            ),
            "tests_measurements": sum(
                item.get("tests_passed") is not None
                for item in quality_rows
            ),
            "criteria_measurements": sum(
                item.get("acceptance_criteria_passed") is not None
                for item in quality_rows
            ),
            "historical_generated_unconfirmed": len(historical_context),
        },
        "hard_measured": {
            "candidate_bytes": int(candidate),
            "full_bytes": int(full),
            "transmitted_bytes": int(transmitted),
            "suppressed_bytes": int(suppressed),
            "reduction_rate": (
                round(suppressed / full, 4) if full else None
            ),
            "delivery_reuse": {
                "full_fragment_count": int(
                    sum_known(hard_values(
                        confirmed, "full_fragment_count"
                    )) or 0
                ),
                "patch_fragment_count": int(
                    sum_known(hard_values(
                        confirmed, "patch_fragment_count"
                    )) or 0
                ),
                "reference_fragment_count": int(
                    sum_known(hard_values(
                        confirmed, "reference_fragment_count"
                    )) or 0
                ),
                "prepare_attempt_count": int(
                    sum_known(hard_values(
                        confirmed, "prepare_attempt_count"
                    )) or 0
                ),
                "delivery_cache_hit_count": int(
                    sum_known(hard_values(
                        confirmed, "delivery_cache_hit_count"
                    )) or 0
                ),
            },
            "snapshot_reuse": {
                "index_run_count": len(index_rows),
                "reused_run_count": sum(
                    bool((row["hard"].get("snapshot") or {}).get("reused"))
                    for row in index_rows
                ),
                "cache_hits": int(sum_known([
                    (row["hard"].get("snapshot") or {}).get("cache_hits")
                    for row in index_rows
                ]) or 0),
                "publication_avoided": int(sum_known([
                    (row["hard"].get("snapshot") or {}).get(
                        "publication_avoided"
                    )
                    for row in index_rows
                ]) or 0),
                "repository_reread_bytes_avoided": (
                    int(repository_reread_bytes)
                    if repository_reread_bytes is not None else None
                ),
            },
            "local_runtime_ms": sum_known(
                hard_values(confirmed, "local_runtime_ms")
            ),
            "prepare_to_close_wall_seconds": sum_known(
                hard_values(confirmed, "prepare_to_close_wall_seconds")
            ),
            "external_task_elapsed_seconds": sum_known([
                item.get("task_elapsed_seconds") for item in external_rows
            ]),
            "total_input_tokens": sum_known([
                item.get("total_input_tokens") for item in external_rows
            ]),
            "total_output_tokens": sum_known([
                item.get("total_output_tokens") for item in external_rows
            ]),
            "request_count": sum_known([
                item.get("request_count") for item in workflow_rows
            ]),
            "followup_count": sum_known([
                item.get("followup_count") for item in workflow_rows
            ]),
            "rework_count": sum_known([
                item.get("rework_count") for item in workflow_rows
            ]),
            "final_review_findings": sum_known([
                item.get("final_review_findings") for item in external_rows
            ]),
            "quality_score_average": (
                round(sum(quality_scores) / len(quality_scores), 4)
                if quality_scores else None
            ),
            "evidence_coverage_counts": evidence_coverage,
            "quality_gate_passed_count": sum(
                item.get("quality_gate_passed") is True
                for item in quality_rows
            ),
            "quality_gate_failed_count": sum(
                item.get("quality_gate_passed") is False
                for item in quality_rows
            ),
            "tests_passed_count": sum(
                item.get("tests_passed") is True for item in quality_rows
            ),
            "tests_failed_count": sum(
                item.get("tests_passed") is False for item in quality_rows
            ),
            "criteria_passed_count": sum(
                item.get("acceptance_criteria_passed") is True
                for item in quality_rows
            ),
            "criteria_failed_count": sum(
                item.get("acceptance_criteria_passed") is False
                for item in quality_rows
            ),
            "historical_generated": {
                "context_pack_count": len(historical_context),
                "candidate_bytes": int(historical_candidate),
                "transmitted_bytes": int(historical_transmitted),
                "confirmation": None,
            },
        },
        "estimated": {
            "token_estimator": TOKEN_ESTIMATOR,
            "estimated_saved_input_tokens": (
                int(estimated_tokens)
                if estimated_tokens is not None else None
            ),
            "time_estimator": TIME_ESTIMATOR,
            "estimated_time_saved_seconds_range": (
                [
                    round(sum(value[0] for value in time_ranges), 3),
                    round(sum(value[1] for value in time_ranges), 3),
                ]
                if time_ranges else None
            ),
            "basis_counts": basis_counts,
            "actual_ab_time_comparison_used": False,
        },
    }


def measurement_breakdown(
    aggregate: dict[str, Any],
    counterfactual: dict[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    """Return mutually exclusive report labels without guessing values."""
    observed = aggregate["hard_measured"]
    estimated = aggregate["estimated"]
    reread_bytes = (
        observed.get("snapshot_reuse") or {}
    ).get("repository_reread_bytes_avoided")
    transmitted = observed.get("transmitted_bytes")
    potential_tokens = (
        (int(reread_bytes) + TOKEN_ESTIMATOR["bytes_per_token"] - 1)
        // TOKEN_ESTIMATOR["bytes_per_token"]
        if reread_bytes is not None else None
    )
    concentration = (
        round(
            max(
                0.0,
                1 - min(int(transmitted), int(reread_bytes))
                / int(reread_bytes),
            ),
            4,
        )
        if reread_bytes not in (None, 0) and transmitted not in (None, 0)
        else None
    )
    baseline_available = bool(
        counterfactual and counterfactual.get("comparison_count")
    )
    quality_comparisons = (
        int(counterfactual.get("quality_verified_comparison_count") or 0)
        if baseline_available else 0
    )
    verified_tokens = (
        counterfactual.get("verified_actual_tokens_saved")
        if baseline_available else None
    )
    verified_seconds = (
        counterfactual.get("verified_actual_elapsed_seconds_saved")
        if baseline_available else None
    )
    verified_gate_eligible = bool(
        quality_comparisons > 0
        and verified_tokens is not None
        and verified_seconds is not None
    )
    return {
        "observed": {
            "measurement_class": "observed",
            "candidate_bytes": observed.get("candidate_bytes"),
            "full_bytes": observed.get("full_bytes"),
            "transmitted_bytes": observed.get("transmitted_bytes"),
            "suppressed_bytes": observed.get("suppressed_bytes"),
            "delivery_reduction_rate": observed.get("reduction_rate"),
            "local_runtime_ms": observed.get("local_runtime_ms"),
            "actual_input_tokens": observed.get("total_input_tokens"),
            "actual_output_tokens": observed.get("total_output_tokens"),
            "actual_task_elapsed_seconds": observed.get(
                "external_task_elapsed_seconds"
            ),
            "gate_eligible": False,
        },
        "estimated": {
            "measurement_class": "estimated",
            "estimated_delivery_input_tokens_saved": estimated.get(
                "estimated_saved_input_tokens"
            ),
            "estimated_time_saved_seconds_range": estimated.get(
                "estimated_time_saved_seconds_range"
            ),
            "token_estimator": estimated.get("token_estimator"),
            "time_estimator": estimated.get("time_estimator"),
            "gate_eligible": False,
        },
        "potential": {
            "measurement_class": "potential",
            "baseline": "full_repository_resend",
            "repository_reread_bytes_avoided": reread_bytes,
            "potential_repository_reread_tokens_avoided": potential_tokens,
            "context_concentration_rate": concentration,
            "actual_token_reduction": None,
            "actual_time_reduction_seconds": None,
            "gate_eligible": False,
        },
        "verified": {
            "measurement_class": "verified",
            "without_philip_baseline_available": baseline_available,
            "quality_verified_comparison_count": quality_comparisons,
            "actual_token_reduction": verified_tokens,
            "actual_time_reduction_seconds": verified_seconds,
            "actual_reduction_status": (
                "verified" if verified_gate_eligible
                else "quality_not_verified" if baseline_available
                else "unverified"
            ),
            "gate_eligible": verified_gate_eligible,
        },
    }
