"""Anonymous, deterministic observation aggregation for Philip v3."""

from __future__ import annotations

import hashlib
import json
import math
from statistics import median
from typing import Any


SCHEMA_VERSION = "1.0"
MAX_RECORDS = 1000
MAX_MEASUREMENT_VALUE = 1_000_000_000_000_000
MAX_COUNT_VALUE = 1_000_000_000
MAX_AGGREGATE_VALUE = MAX_RECORDS * MAX_MEASUREMENT_VALUE
DATA_ORIGINS = {"synthetic", "anonymous_observed"}
RISKS = {"low", "medium", "high", "critical"}
ROUTES = {"local", "lightweight_agent", "frontier_agent"}
TASK_CLASSES = {
    "routine",
    "testing",
    "implementation",
    "investigation",
    "architecture",
    "security",
    "database",
    "git",
    "external_or_device",
}
_NUMBER_FIELDS = {
    "baseline_tokens",
    "actual_tokens",
    "baseline_elapsed_seconds",
    "actual_elapsed_seconds",
}
_COUNT_FIELDS = {
    "baseline_rework_count",
    "actual_rework_count",
    "baseline_defect_count",
    "actual_defect_count",
    "baseline_approval_count",
    "actual_approval_count",
}
_BOOL_FIELDS = {"tests_passed", "acceptance_criteria_passed"}
_RECORD_FIELDS = {
    "task_class", "risk", "route",
    *_NUMBER_FIELDS, *_COUNT_FIELDS, *_BOOL_FIELDS,
}
BURDENS = ("rework", "defect", "approval")


def observe_task_outcomes(
    records: list[dict[str, Any]],
    *,
    data_origin: str,
) -> dict[str, Any]:
    """Aggregate anonymous scalar outcomes without returning individual rows."""

    if not isinstance(data_origin, str) or data_origin not in DATA_ORIGINS:
        raise ValueError("data_origin must be synthetic or anonymous_observed")
    if not isinstance(records, list) or len(records) > MAX_RECORDS:
        raise ValueError("records must be a list of at most 1000 items")
    normalized = [_validated_record(record) for record in records]
    canonical = sorted(
        json.dumps(item, sort_keys=True, separators=(",", ":"))
        for item in normalized
    )
    material = json.dumps(
        {"data_origin": data_origin, "records": canonical},
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    verified, failed, unknown = _quality_groups(normalized)
    grouped: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for record in normalized:
        key = (record["task_class"], record["risk"], record["route"])
        grouped.setdefault(key, []).append(record)
    profiles = [
        _route_profile(key, group) for key, group in sorted(grouped.items())
    ]
    observation = {
        "schema_version": SCHEMA_VERSION,
        "observation_id": "v3o-" + hashlib.sha256(material).hexdigest()[:24],
        "data_origin": data_origin,
        "task_count": len(normalized),
        "quality": {
            "verified_count": len(verified),
            "failed_count": len(failed),
            "unknown_count": len(unknown),
            "all_tasks_verified": bool(normalized)
            and len(verified) == len(normalized),
        },
        "measured_change": {
            "tokens": _paired_change(
                verified, "baseline_tokens", "actual_tokens"
            ),
            "elapsed_seconds": _paired_change(
                verified,
                "baseline_elapsed_seconds",
                "actual_elapsed_seconds",
            ),
            "burden": {
                burden: _paired_change(
                    verified,
                    f"baseline_{burden}_count",
                    f"actual_{burden}_count",
                )
                for burden in BURDENS
            },
        },
        "route_profiles": profiles,
        "privacy": {
            "anonymous_scalar_fields_only": True,
            "raw_records_returned": False,
            "task_text_stored": False,
        },
        "execution_started": False,
    }
    observation["integrity_digest"] = _observation_integrity(observation)
    require_observation(observation)
    return observation


def require_observation(observation: dict[str, Any]) -> None:
    required = {
        "schema_version", "observation_id", "data_origin", "task_count",
        "quality", "measured_change", "route_profiles", "privacy",
        "execution_started", "integrity_digest",
    }
    if not isinstance(observation, dict) or set(observation) != required:
        raise ValueError("a complete v3 observation is required")
    if observation["schema_version"] != SCHEMA_VERSION:
        raise ValueError("unsupported v3 observation schema")
    if (
        not isinstance(observation["data_origin"], str)
        or observation["data_origin"] not in DATA_ORIGINS
    ):
        raise ValueError("unsupported v3 observation origin")
    if (
        not isinstance(observation["observation_id"], str)
        or len(observation["observation_id"]) != 28
        or not observation["observation_id"].startswith("v3o-")
        or any(
            character not in "0123456789abcdef"
            for character in observation["observation_id"][4:]
        )
    ):
        raise ValueError("invalid v3 observation id")
    task_count = required_count(observation["task_count"], "task_count")
    if task_count > MAX_RECORDS:
        raise ValueError("task_count exceeds the v3 observation limit")
    _require_quality(observation["quality"], task_count)
    _require_measured_change(
        observation["measured_change"],
        observation["quality"]["verified_count"],
    )
    _require_route_profiles(
        observation["route_profiles"],
        task_count,
        observation["quality"],
    )
    if observation["privacy"] != {
        "anonymous_scalar_fields_only": True,
        "raw_records_returned": False,
        "task_text_stored": False,
    }:
        raise ValueError("invalid v3 observation privacy boundary")
    if observation["execution_started"] is not False:
        raise ValueError("v3 observation must not execute work")
    if observation["integrity_digest"] != _observation_integrity(observation):
        raise ValueError("v3 observation integrity check failed")


def optional_number(value: Any, field: str) -> float | int | None:
    if value is None:
        return None
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or value < 0
        or value > MAX_MEASUREMENT_VALUE
        or not math.isfinite(float(value))
    ):
        raise ValueError(
            f"{field} must be finite non-negative numeric within limit or null"
        )
    return value


def optional_count(value: Any, field: str) -> int | None:
    if value is None:
        return None
    return required_count(value, field)


def required_count(value: Any, field: str) -> int:
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or value < 0
        or value > MAX_COUNT_VALUE
    ):
        raise ValueError(
            f"{field} must be a non-negative integer within limit"
        )
    return value


def _validated_record(record: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(record, dict) or set(record) != _RECORD_FIELDS:
        raise ValueError("record must contain exactly anonymous v3 fields")
    if (
        not isinstance(record["task_class"], str)
        or record["task_class"] not in TASK_CLASSES
    ):
        raise ValueError("unknown task_class")
    if not isinstance(record["risk"], str) or record["risk"] not in RISKS:
        raise ValueError("unknown risk")
    if not isinstance(record["route"], str) or record["route"] not in ROUTES:
        raise ValueError("unknown route")
    output = {
        "task_class": record["task_class"],
        "risk": record["risk"],
        "route": record["route"],
    }
    for field in _NUMBER_FIELDS:
        output[field] = optional_number(record[field], field)
    for field in _COUNT_FIELDS:
        output[field] = optional_count(record[field], field)
    for field in _BOOL_FIELDS:
        value = record[field]
        if value is not None and not isinstance(value, bool):
            raise ValueError(f"{field} must be boolean or null")
        output[field] = value
    return output


def _quality_groups(
    records: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    verified = [
        item for item in records
        if item["tests_passed"] is True
        and item["acceptance_criteria_passed"] is True
    ]
    failed = [
        item for item in records
        if item["tests_passed"] is False
        or item["acceptance_criteria_passed"] is False
    ]
    unknown = [item for item in records if item not in verified + failed]
    return verified, failed, unknown


def _route_profile(
    key: tuple[str, str, str],
    group: list[dict[str, Any]],
) -> dict[str, Any]:
    verified, failed, unknown = _quality_groups(group)
    tokens = [
        item["actual_tokens"] for item in verified
        if item["actual_tokens"] is not None
    ]
    elapsed = [
        item["actual_elapsed_seconds"] for item in verified
        if item["actual_elapsed_seconds"] is not None
    ]
    task_class, risk, route = key
    return {
        "task_class": task_class,
        "risk": risk,
        "route": route,
        "sample_count": len(group),
        "quality_verified_count": len(verified),
        "quality_failed_count": len(failed),
        "quality_unknown_count": len(unknown),
        "median_actual_tokens": (
            round(float(median(tokens)), 4) if tokens else None
        ),
        "median_actual_elapsed_seconds": (
            round(float(median(elapsed)), 4) if elapsed else None
        ),
    }


def _paired_change(
    records: list[dict[str, Any]],
    baseline_field: str,
    actual_field: str,
) -> dict[str, Any]:
    pairs = [
        (record[baseline_field], record[actual_field])
        for record in records
        if record[baseline_field] is not None
        and record[actual_field] is not None
    ]
    baseline_total = _finite_total(
        [pair[0] for pair in pairs], baseline_field
    )
    actual_total = _finite_total(
        [pair[1] for pair in pairs], actual_field
    )
    baseline_result = round(float(baseline_total), 4)
    actual_result = round(float(actual_total), 4)
    return {
        "paired_count": len(pairs),
        "baseline_total": baseline_result,
        "actual_total": actual_result,
        "reduction_rate": (
            round(1 - actual_result / baseline_result, 4)
            if pairs and baseline_result > 0 else None
        ),
    }


def _finite_total(values: list[float | int], field: str) -> float:
    try:
        total = math.fsum(float(value) for value in values)
    except OverflowError as exc:
        raise ValueError(f"{field} aggregate must remain finite") from exc
    if not math.isfinite(total):
        raise ValueError(f"{field} aggregate must remain finite")
    return total


def _require_quality(quality: Any, task_count: int) -> None:
    required = {
        "verified_count", "failed_count", "unknown_count",
        "all_tasks_verified",
    }
    if not isinstance(quality, dict) or set(quality) != required:
        raise ValueError("invalid v3 observation quality")
    counts = [
        required_count(quality[field], field)
        for field in ("verified_count", "failed_count", "unknown_count")
    ]
    if sum(counts) != task_count:
        raise ValueError("v3 quality counts must equal task_count")
    expected_all_verified = task_count > 0 and counts == [task_count, 0, 0]
    if (
        not isinstance(quality["all_tasks_verified"], bool)
        or quality["all_tasks_verified"] != expected_all_verified
    ):
        raise ValueError("invalid all_tasks_verified invariant")


def _require_measured_change(change: Any, verified_count: int) -> None:
    if not isinstance(change, dict) or set(change) != {
        "tokens", "elapsed_seconds", "burden",
    }:
        raise ValueError("invalid v3 measured_change")
    _require_change(
        change["tokens"], verified_count, "tokens", MAX_MEASUREMENT_VALUE
    )
    _require_change(
        change["elapsed_seconds"],
        verified_count,
        "elapsed_seconds",
        MAX_MEASUREMENT_VALUE,
    )
    burden = change["burden"]
    if not isinstance(burden, dict) or set(burden) != set(BURDENS):
        raise ValueError("invalid v3 burden change")
    for name in BURDENS:
        _require_change(
            burden[name], verified_count, name, MAX_COUNT_VALUE
        )


def _require_change(
    change: Any,
    verified_count: int,
    field: str,
    maximum_per_pair: int,
) -> None:
    required = {
        "paired_count", "baseline_total", "actual_total", "reduction_rate",
    }
    if not isinstance(change, dict) or set(change) != required:
        raise ValueError(f"invalid v3 {field} change")
    paired_count = required_count(change["paired_count"], "paired_count")
    if paired_count > verified_count:
        raise ValueError(f"{field} paired_count exceeds verified_count")
    baseline = _required_aggregate_number(
        change["baseline_total"], "baseline_total"
    )
    actual = _required_aggregate_number(
        change["actual_total"], "actual_total"
    )
    maximum_total = paired_count * maximum_per_pair
    if baseline > maximum_total or actual > maximum_total:
        raise ValueError(f"invalid v3 {field} aggregate bound")
    reduction = change["reduction_rate"]
    expected = (
        round(1 - actual / baseline, 4)
        if paired_count and baseline > 0 else None
    )
    if reduction is not None and (
        isinstance(reduction, bool)
        or not isinstance(reduction, (int, float))
        or not math.isfinite(float(reduction))
    ):
        raise ValueError(f"invalid v3 {field} reduction_rate")
    if reduction != expected:
        raise ValueError(f"invalid v3 {field} reduction invariant")


def _require_route_profiles(
    profiles: Any,
    task_count: int,
    quality: dict[str, Any],
) -> None:
    if not isinstance(profiles, list):
        raise ValueError("v3 route_profiles must be a list")
    required = {
        "task_class", "risk", "route", "sample_count",
        "quality_verified_count", "quality_failed_count",
        "quality_unknown_count", "median_actual_tokens",
        "median_actual_elapsed_seconds",
    }
    keys = []
    totals = [0, 0, 0, 0]
    for profile in profiles:
        if not isinstance(profile, dict) or set(profile) != required:
            raise ValueError("invalid v3 route profile")
        key = (profile["task_class"], profile["risk"], profile["route"])
        if (
            not all(isinstance(value, str) for value in key)
            or key[0] not in TASK_CLASSES
            or key[1] not in RISKS
            or key[2] not in ROUTES
        ):
            raise ValueError("invalid v3 route profile key")
        keys.append(key)
        sample_count = required_count(profile["sample_count"], "sample_count")
        verified = required_count(
            profile["quality_verified_count"], "quality_verified_count"
        )
        failed = required_count(
            profile["quality_failed_count"], "quality_failed_count"
        )
        unknown = required_count(
            profile["quality_unknown_count"], "quality_unknown_count"
        )
        if sample_count == 0 or verified + failed + unknown != sample_count:
            raise ValueError("invalid v3 route profile counts")
        optional_number(
            profile["median_actual_tokens"], "median_actual_tokens"
        )
        optional_number(
            profile["median_actual_elapsed_seconds"],
            "median_actual_elapsed_seconds",
        )
        if not verified and (
            profile["median_actual_tokens"] is not None
            or profile["median_actual_elapsed_seconds"] is not None
        ):
            raise ValueError("unverified route profile cannot have medians")
        totals[0] += sample_count
        totals[1] += verified
        totals[2] += failed
        totals[3] += unknown
    if keys != sorted(set(keys)):
        raise ValueError("v3 route profiles must be unique and sorted")
    if totals != [
        task_count,
        quality["verified_count"],
        quality["failed_count"],
        quality["unknown_count"],
    ]:
        raise ValueError("v3 route profiles do not match observation totals")


def _observation_integrity(observation: dict[str, Any]) -> str:
    material = {
        key: value for key, value in observation.items()
        if key != "integrity_digest"
    }
    canonical = json.dumps(
        material, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    return "v3i-" + hashlib.sha256(canonical).hexdigest()


def _required_aggregate_number(value: Any, field: str) -> float | int:
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or value < 0
        or value > MAX_AGGREGATE_VALUE
        or not math.isfinite(float(value))
    ):
        raise ValueError(
            f"{field} must be finite non-negative aggregate within limit"
        )
    return value
