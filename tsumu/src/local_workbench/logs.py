"""Bounded, read-only log summarisation for registered projects."""

from __future__ import annotations

import re
import hashlib
import os
from collections import OrderedDict
from pathlib import Path
from typing import Any

from .store import project

_SECRET_FILE = re.compile(
    r"(^|/)(?:\.env(?:\.|$)|[^/]*(?:secret|credential|private[_-]?key)[^/]*)", re.I
)
_SECRET_ASSIGNMENT = re.compile(
    r"""(?ix)
    (\b(?:api[_-]?key|access[_-]?token|auth(?:orization)?|password|passwd|pwd|
       secret|client[_-]?secret|private[_-]?key)\b
       \s*(?:"?\s*[:=]\s*"?|\s+))
    ([^\s,;"'}]+)
    """
)
_BEARER = re.compile(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/=-]+")
_URL_CREDENTIALS = re.compile(r"(://[^/\s:@]+:)[^@/\s]+(@)")

_TIMESTAMP = re.compile(
    r"""(?x)
    \b\d{4}[-/]\d{2}[-/]\d{2}
    (?:[T\s]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?
    |
    \b\d{2}:\d{2}:\d{2}(?:[.,]\d+)?
    """
)
_UUID = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[1-5]?[0-9a-fA-F]{3}-"
    r"[89abAB]?[0-9a-fA-F]{3}-[0-9a-fA-F]{12}\b"
)
_HEX = re.compile(r"\b(?:0x)?[0-9a-fA-F]{12,}\b")
_IP = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_NUMBER = re.compile(r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?![\w.])")
_SPACE = re.compile(r"\s+")

_CLASSES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("timeout", re.compile(r"\b(?:timeout|timed out|deadline exceeded)\b", re.I)),
    ("auth", re.compile(r"\b(?:unauthorized|forbidden|authentication|permission denied|401|403)\b", re.I)),
    ("database", re.compile(r"\b(?:database|sqlite|postgres|mysql|sqlstate|deadlock|constraint)\b", re.I)),
    ("network", re.compile(r"\b(?:network|connection|dns|socket|http|tls|refused|unreachable)\b", re.I)),
    ("error", re.compile(r"\b(?:error|exception|fatal|panic|failed|failure|traceback)\b", re.I)),
    ("warning", re.compile(r"\b(?:warn(?:ing)?|deprecated)\b", re.I)),
)


def redact(text: str) -> str:
    """Remove common credential forms without exposing their values."""
    text = _BEARER.sub(r"\1<REDACTED>", text)
    text = _URL_CREDENTIALS.sub(r"\1<REDACTED>\2", text)
    return _SECRET_ASSIGNMENT.sub(r"\1<REDACTED>", text)


def signature(text: str) -> str:
    """Turn volatile log data into a stable, still-readable signature."""
    value = redact(text).strip()
    value = _TIMESTAMP.sub("<timestamp>", value)
    value = _UUID.sub("<uuid>", value)
    value = _IP.sub("<ip>", value)
    value = _HEX.sub("<hex>", value)
    value = _NUMBER.sub("<num>", value)
    return _SPACE.sub(" ", value)


def classify(text: str) -> str:
    for name, pattern in _CLASSES:
        if pattern.search(text):
            return name
    return "other"


def _safe_log_path(root: Path, relative_path: str) -> Path:
    relative = Path(relative_path)
    if not relative_path or relative.is_absolute() or ".." in relative.parts:
        raise ValueError("log path must be a relative path inside the project")
    if _SECRET_FILE.search(relative.as_posix()):
        raise ValueError("secret files cannot be read as logs")
    candidate = root.joinpath(relative)
    # Reject symlinks at every existing component, even if they point back inside.
    cursor = root
    for part in relative.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError("symlink log paths are not allowed")
    resolved = candidate.resolve(strict=True)
    if not resolved.is_relative_to(root) or not resolved.is_file():
        raise ValueError("log path is outside the registered project or is not a file")
    return resolved


def summarize_log(
    project_name: str,
    relative_path: str,
    *,
    max_bytes: int = 2_000_000,
    max_lines: int = 20_000,
    max_groups: int = 50,
    sample_chars: int = 300,
) -> dict[str, Any]:
    """Aggregate repeated log lines while returning only short, redacted samples."""
    if min(max_bytes, max_lines, max_groups, sample_chars) <= 0:
        raise ValueError("log limits must be positive")
    row = project(project_name)
    root = Path(row["root"]).resolve(strict=True)
    path = _safe_log_path(root, relative_path)

    groups: OrderedDict[str, dict[str, Any]] = OrderedDict()
    bytes_read = lines_read = decoded_chars = 0
    truncated = False
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        before = os.fstat(handle.fileno())
        byte_limit = min(max_bytes, before.st_size)
        while lines_read < max_lines and bytes_read < byte_limit:
            raw = handle.readline(min(64 * 1024, byte_limit - bytes_read + 1))
            if not raw:
                break
            if bytes_read + len(raw) > byte_limit:
                raw = raw[: byte_limit - bytes_read]
                truncated = True
            bytes_read += len(raw)
            digest.update(raw)
            lines_read += 1
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            decoded_chars += len(line)
            key = signature(line) or "<blank>"
            item = groups.get(key)
            if item is None:
                groups[key] = {
                    "signature": key[:sample_chars],
                    "category": classify(line),
                    "count": 1,
                    "first_line": lines_read,
                    "last_line": lines_read,
                    "sample": redact(line)[:sample_chars],
                }
            else:
                item["count"] += 1
                item["last_line"] = lines_read
            if truncated:
                break
        after = os.fstat(handle.fileno())
        if not truncated and (lines_read >= max_lines or bytes_read >= byte_limit):
            truncated = bool(handle.read(1))

    ranked = sorted(groups.values(), key=lambda item: (-item["count"], item["first_line"]))
    omitted_groups = max(0, len(ranked) - max_groups)
    returned = ranked[:max_groups]
    output_chars = sum(len(item["sample"]) + len(item["signature"]) for item in returned)
    counts: dict[str, int] = {}
    for item in groups.values():
        counts[item["category"]] = counts.get(item["category"], 0) + item["count"]
    return {
        "project": project_name,
        "path": relative_path,
        "read_only": True,
        "lines_read": lines_read,
        "bytes_read": bytes_read,
        "source_size_at_start": before.st_size,
        "source_mtime_ns_at_start": before.st_mtime_ns,
        "source_changed_during_read": (
            before.st_size != after.st_size or before.st_mtime_ns != after.st_mtime_ns
        ),
        "read_sha256": digest.hexdigest(),
        "unique_signatures": len(groups),
        "category_counts": dict(sorted(counts.items())),
        "groups": returned,
        "omitted_groups": omitted_groups,
        "truncated": truncated,
        "estimated_tokens_saved": max(0, (decoded_chars - output_chars) // 4),
    }
