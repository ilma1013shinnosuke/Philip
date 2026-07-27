"""A process-local, immutable view of one published snapshot.

The public storage model remains SQLite-backed.  This view only removes
repeated row queries, blob connections, and UTF-8 decoding while one local
operation evaluates several evidence queries against the same snapshot.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .store import connect, current_snapshot_id


@dataclass
class SnapshotView:
    project: str
    snapshot_id: int
    rows: list[dict[str, Any]]
    by_path_id: dict[str, dict[str, Any]]
    by_path: dict[str, dict[str, Any]]
    _text_cache: dict[str, str | None] = field(default_factory=dict)

    @classmethod
    def load(
        cls, project: str, snapshot_id: int | None = None
    ) -> "SnapshotView":
        selected = (
            current_snapshot_id(project)
            if snapshot_id is None else int(snapshot_id)
        )
        with connect() as db:
            valid = db.execute(
                """SELECT 1 FROM snapshots
                   WHERE id=? AND project=? AND state='published'""",
                (selected, project),
            ).fetchone()
            if valid is None:
                raise ValueError(
                    f"unknown published snapshot {selected} for project {project}"
                )
            records = db.execute(
                """SELECT sf.*,cb.content AS _blob_content
                   FROM snapshot_files sf
                   LEFT JOIN content_blobs cb ON cb.sha256=sf.blob_sha256
                   WHERE sf.snapshot_id=? ORDER BY sf.path""",
                (selected,),
            ).fetchall()
        rows = [dict(record) for record in records]
        return cls(
            project=project,
            snapshot_id=selected,
            rows=rows,
            by_path_id={row["path_id"]: row for row in rows},
            by_path={row["path"]: row for row in rows},
        )

    def text(self, row_or_path_id: dict[str, Any] | str) -> str | None:
        row = (
            self.by_path_id.get(row_or_path_id)
            if isinstance(row_or_path_id, str)
            else row_or_path_id
        )
        if row is None:
            return None
        path_id = row["path_id"]
        if path_id in self._text_cache:
            return self._text_cache[path_id]
        content = row.get("_blob_content")
        if not row["is_text"] or content is None:
            text = None
        else:
            try:
                text = bytes(content).decode("utf-8")
            except UnicodeError:
                text = None
        self._text_cache[path_id] = text
        return text
