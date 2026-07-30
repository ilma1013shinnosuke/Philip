"""Deterministic reuse fingerprints and bounded cache retention policy."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

SCHEMA_VERSION = "1.0"
DEFAULT_TTL_DAYS = 30
DEFAULT_MAX_BYTES = 200 * 1024 * 1024
_REQUIRED = {
    "kind", "commit", "dependencies_hash", "config_hash", "input_hash"
}


def _text(value: Any, field: str, limit: int = 256) -> str:
    if not isinstance(value, str) or not value or len(value) > limit:
        raise ValueError(f"{field} must be a short non-empty string")
    return value


def fingerprint(conditions: dict[str, Any]) -> str:
    if not isinstance(conditions, dict) or set(conditions) != _REQUIRED:
        raise ValueError("reuse conditions must contain exactly required fields")
    normalized = {
        field: _text(conditions[field], field)
        for field in sorted(_REQUIRED)
    }
    digest = hashlib.sha256(json.dumps(
        normalized, sort_keys=True, separators=(",", ":")
    ).encode()).hexdigest()
    return f"rf-{digest[:32]}"


def reuse_decision(
    cached: dict[str, Any] | None,
    conditions: dict[str, Any],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    expected = fingerprint(conditions)
    if cached is None:
        return {
            "reusable": False,
            "fingerprint": expected,
            "reasons": ["cache_miss"],
        }
    reasons = []
    if cached.get("fingerprint") != expected:
        reasons.append("conditions_changed")
    if cached.get("status") != "success":
        reasons.append("previous_result_not_successful")
    if cached.get("contains_sensitive_data") is not False:
        reasons.append("sensitive_data_status_not_safe")
    size = cached.get("size_bytes")
    if isinstance(size, bool) or not isinstance(size, int) or size < 0:
        reasons.append("invalid_cache_size")
    created_at = cached.get("created_at")
    try:
        created = datetime.fromisoformat(
            str(created_at).replace("Z", "+00:00")
        )
        current = now or datetime.now(timezone.utc)
        if current - created > timedelta(days=DEFAULT_TTL_DAYS):
            reasons.append("cache_expired")
    except (TypeError, ValueError):
        reasons.append("invalid_created_at")
    return {
        "reusable": not reasons,
        "fingerprint": expected,
        "reasons": reasons or ["exact_conditions_and_policy_match"],
    }


def retention_plan(
    entries: list[dict[str, Any]],
    *,
    now: datetime | None = None,
    max_bytes: int = DEFAULT_MAX_BYTES,
) -> dict[str, Any]:
    if max_bytes < 0:
        raise ValueError("max_bytes must be non-negative")
    current = now or datetime.now(timezone.utc)
    evaluated = []
    for entry in entries:
        key = _text(entry.get("fingerprint"), "fingerprint")
        size = entry.get("size_bytes")
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise ValueError("size_bytes must be non-negative")
        try:
            created = datetime.fromisoformat(
                str(entry.get("created_at")).replace("Z", "+00:00")
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("created_at must be ISO-8601") from exc
        unsafe = entry.get("contains_sensitive_data") is not False
        expired = current - created > timedelta(days=DEFAULT_TTL_DAYS)
        evaluated.append({
            "fingerprint": key,
            "size_bytes": size,
            "created_at": created,
            "delete": unsafe or expired,
            "reason": (
                "sensitive_or_unknown" if unsafe
                else "expired" if expired else None
            ),
        })
    kept = [item for item in evaluated if not item["delete"]]
    total = sum(item["size_bytes"] for item in kept)
    for item in sorted(
        kept, key=lambda value: (value["created_at"], value["fingerprint"])
    ):
        if total <= max_bytes:
            break
        item["delete"] = True
        item["reason"] = "capacity_limit"
        total -= item["size_bytes"]
    deleted = [item for item in evaluated if item["delete"]]
    return {
        "schema_version": SCHEMA_VERSION,
        "max_bytes": max_bytes,
        "ttl_days": DEFAULT_TTL_DAYS,
        "kept_bytes": total,
        "kept": sorted(
            item["fingerprint"] for item in evaluated if not item["delete"]
        ),
        "delete": [
            {
                "fingerprint": item["fingerprint"],
                "reason": item["reason"],
            }
            for item in sorted(deleted, key=lambda value: value["fingerprint"])
        ],
        "content_included": False,
    }
