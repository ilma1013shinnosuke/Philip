"""Persistent, bounded DAG execution for local Philip processing only.

This coordinator never represents or starts Codex conversations, AI agents, or
models.  Its states describe only local index/search/check/report commands.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Any, Sequence

from .store import connect
from .resources import resource_snapshot

TASK_STATES = frozenset({
    "queued", "running", "waiting_approval", "partial", "succeeded", "failed",
    "cancelled", "stale", "superseded", "interrupted", "blocked",
    "waiting_resources", "expired",
})
TERMINAL_STATES = frozenset({
    "succeeded", "failed", "cancelled", "stale", "superseded",
    "interrupted", "blocked", "expired", "partial",
})
FAILED_DEPENDENCY_STATES = TERMINAL_STATES - {"succeeded", "superseded"}
DEFAULT_OUTPUT_LIMIT = 256_000

_ALLOWED: tuple[tuple[str, ...], ...] = (
    ("project", "status"), ("context", "build"), ("context", "changed"),
    ("search",), ("inspect",), ("test",), ("security", "scan"), ("git", "review"),
    ("storage", "report"), ("homecore", "adapters"), ("homecore", "health"),
    ("stocks", "dataset", "status"), ("stocks", "backtest"),
    ("analysis", "graph"), ("analysis", "affected"), ("analysis", "consistency"),
    ("logs", "summarize"),
    ("metrics", "report"), ("savings", "report"),
    ("memory", "list"), ("memory", "search"),
    ("facts", "build"), ("proof", "build"), ("proof", "get"),
    ("prepare",),
    ("evidence", "get"),
    ("capsule", "get"), ("answer", "local"),
    ("delta", "structural"), ("delta", "verification"),
    ("session", "status"),
    ("memory", "get"), ("recipe", "list"), ("recipe", "get"), ("recipe", "plan"),
)
_SNAPSHOT_COMMANDS = (
    ("context", "build"), ("search",), ("inspect",), ("analysis", "graph"),
    ("analysis", "affected"), ("analysis", "consistency"),
    ("security", "scan"), ("storage", "report"), ("homecore", "adapters"),
    ("homecore", "health"), ("stocks", "dataset", "status"),
    ("facts", "build"), ("proof", "build"), ("prepare",), ("evidence", "get"),
    ("answer", "local"), ("delta", "structural"),
)
# These commands can cause or refresh an index and therefore serialize by project.
_INDEX_PREFIXES = (
    ("project", "status"), ("context", "changed"), ("prepare",),
)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_argv(argv: Sequence[str]) -> list[str]:
    clean = [str(value) for value in argv]
    if clean and clean[0] == "tsumu":
        clean = clean[1:]
    if not clean or any(not value or "\x00" in value for value in clean):
        raise ValueError("task argv must contain non-empty strings")
    if not any(tuple(clean[:len(prefix)]) == prefix for prefix in _ALLOWED):
        raise ValueError("command is not in the read-only task allowlist")
    if {
        "--approve-local-generation", "--approve-isolated-execution", "--json",
    }.intersection(clean):
        raise ValueError("task argv contains a forbidden option")
    return clean


def _project_from(argv: Sequence[str], explicit: str | None) -> str:
    if explicit:
        return explicit
    try:
        return argv[argv.index("--project") + 1]
    except (ValueError, IndexError):
        raise ValueError("task requires an explicit project") from None


def _decode(value: str | None) -> Any:
    return json.loads(value) if value else None


def _row(row: Any, include_result: bool = False) -> dict[str, Any]:
    data = {
        "id": row["id"], "task_id": row["id"], "project": row["project"],
        "kind": row["kind"], "argv": _decode(row["argv_json"]), "state": row["state"],
        "priority": row["priority"], "risk": row["risk"], "snapshot_id": row["snapshot_id"],
        "cache_key": row["cache_key"], "progress": row["progress"], "deadline": row["deadline"],
        "retry_count": row["retry_count"], "max_retries": row["max_retries"],
        "created_at": row["created_at"], "started_at": row["started_at"],
        "finished_at": row["finished_at"], "cancel_requested": bool(row["cancel_requested"]),
    }
    if include_result:
        data["result"], data["error"] = _decode(row["result_json"]), _decode(row["error_json"])
    return data


class TaskCoordinator:
    """Execute a persistent dependency DAG with at most four worker threads."""

    def __init__(
        self, max_workers: int = 4, output_limit: int = DEFAULT_OUTPUT_LIMIT,
        *, recover_interrupted: bool = True,
    ):
        if not 1 <= max_workers <= 4:
            raise ValueError("max_workers must be between 1 and 4")
        if output_limit < 1024:
            raise ValueError("output_limit must be at least 1024 bytes")
        self.output_limit = output_limit
        self.max_workers = max_workers
        self._pool = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="tsumu")
        self._lock = threading.RLock()
        self._project_locks: dict[str, threading.Lock] = {}
        self._futures: dict[str, Future[None]] = {}
        if recover_interrupted:
            with connect() as db:
                stamp = _now()
                old = db.execute("SELECT id FROM tasks WHERE state='running'").fetchall()
                db.execute(
                    "UPDATE tasks SET state='interrupted',finished_at=?,updated_at=? WHERE state='running'",
                    (stamp, stamp),
                )
                for row in old:
                    self._event(db, row["id"], "restart", "running", "interrupted")
        self._schedule_ready()

    def submit(
        self, argv: Sequence[str], project: str | None = None, priority: int = 0, *,
        kind: str = "read", risk: str = "low", cache_key: str | None = None,
        dependencies: Sequence[str] = (), deadline: str | None = None,
        max_retries: int = 0, snapshot_id: int | None = None,
    ) -> dict[str, Any]:
        clean = _validate_argv(argv)
        project_name = _project_from(clean, project)
        if "--project" not in clean:
            clean.extend(("--project", project_name))
        with connect() as db:
            # Serialize cache lookup + insert across coordinator instances.
            db.execute("BEGIN IMMEDIATE")
            if cache_key:
                existing = db.execute(
                    "SELECT * FROM tasks WHERE cache_key=? AND state NOT IN "
                    "('failed','cancelled','stale','interrupted','blocked','expired') "
                    "ORDER BY created_at DESC LIMIT 1", (cache_key,),
                ).fetchone()
                if existing:
                    return _row(existing)
            for dependency in dependencies:
                if db.execute("SELECT 1 FROM tasks WHERE id=?", (dependency,)).fetchone() is None:
                    raise ValueError(f"unknown dependency: {dependency}")
            if snapshot_id is None and "--snapshot" in clean:
                try:
                    snapshot_id = int(clean[clean.index("--snapshot") + 1])
                except (ValueError, IndexError):
                    raise ValueError("--snapshot requires an integer") from None
            if snapshot_id is None:
                state = db.execute(
                    "SELECT current_snapshot_id FROM project_state WHERE project=?", (project_name,)
                ).fetchone()
                snapshot_id = state["current_snapshot_id"] if state else None
            if snapshot_id is not None and "--snapshot" not in clean and any(
                tuple(clean[:len(prefix)]) == prefix for prefix in _SNAPSHOT_COMMANDS
            ):
                clean.extend(("--snapshot", str(snapshot_id)))
            task_id, stamp = uuid.uuid4().hex, _now()
            db.execute(
                """INSERT INTO tasks(
                   id,project,kind,argv_json,state,priority,risk,snapshot_id,cache_key,
                   progress,deadline,max_retries,created_at,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?,0,?,?,?,?)""",
                (task_id, project_name, kind, json.dumps(clean), "queued", int(priority),
                 risk, snapshot_id, cache_key, deadline, max(0, int(max_retries)), stamp, stamp),
            )
            db.executemany(
                "INSERT INTO task_dependencies(task_id,depends_on) VALUES(?,?)",
                [(task_id, dependency) for dependency in dependencies],
            )
            self._event(db, task_id, "submitted", None, "queued")
        self._schedule_ready()
        return self.status(task_id)

    def list(self, state: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if state is not None and state not in TASK_STATES:
            raise ValueError(f"unknown task state: {state}")
        query, params = "SELECT * FROM tasks", []
        if state:
            query += " WHERE state=?"
            params.append(state)
        query += " ORDER BY priority DESC, created_at DESC LIMIT ?"
        params.append(max(1, min(int(limit), 1000)))
        with connect() as db:
            return [_row(row) for row in db.execute(query, params).fetchall()]

    def status(self, task_id: str) -> dict[str, Any]:
        return self._get(task_id, False)

    def result(self, task_id: str) -> dict[str, Any]:
        return self._get(task_id, True)

    def _get(self, task_id: str, result: bool) -> dict[str, Any]:
        with connect() as db:
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if row is None:
            raise ValueError(f"unknown task: {task_id}")
        return _row(row, result)

    def cancel(self, task_id: str) -> dict[str, Any]:
        with connect() as db:
            row = db.execute("SELECT state FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise ValueError(f"unknown task: {task_id}")
            stamp = _now()
            if row["state"] == "queued":
                changed = db.execute(
                    "UPDATE tasks SET state='cancelled',cancel_requested=1,finished_at=?,updated_at=? "
                    "WHERE id=? AND state='queued'", (stamp, stamp, task_id),
                ).rowcount
                if changed:
                    self._event(db, task_id, "cancelled", "queued", "cancelled")
            elif row["state"] == "running":
                db.execute("UPDATE tasks SET cancel_requested=1,updated_at=? WHERE id=?", (stamp, task_id))
                self._event(db, task_id, "cancel_requested", "running", "running")
        self._schedule_ready()
        return self.status(task_id)

    def resume(self, task_id: str) -> dict[str, Any]:
        with connect() as db:
            row = db.execute("SELECT state FROM tasks WHERE id=?", (task_id,)).fetchone()
            if row is None:
                raise ValueError(f"unknown task: {task_id}")
            if row["state"] not in {"interrupted", "partial", "stale"}:
                raise ValueError("only interrupted, partial, or stale tasks can be resumed")
            stamp = _now()
            changed = db.execute(
                """UPDATE tasks SET state='queued',cancel_requested=0,finished_at=NULL,
                   result_json=NULL,error_json=NULL,updated_at=?
                   WHERE id=? AND state=?""",
                (stamp, task_id, row["state"]),
            ).rowcount
            if changed:
                self._event(db, task_id, "resumed", row["state"], "queued")
        self._schedule_ready()
        return self.status(task_id)

    def wait(self, task_id: str, timeout: float | None = None, poll_interval: float = .05) -> dict[str, Any]:
        deadline = None if timeout is None else time.monotonic() + max(0, timeout)
        while True:
            result = self.result(task_id)
            if result["state"] in TERMINAL_STATES:
                return result
            if deadline is not None and time.monotonic() >= deadline:
                return result
            time.sleep(max(.01, min(poll_interval, .5)))

    def close(self, wait: bool = True) -> None:
        self._pool.shutdown(wait=wait, cancel_futures=False)

    def __enter__(self) -> "TaskCoordinator":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    @staticmethod
    def _event(db: Any, task_id: str, event: str, old: str | None, new: str | None,
               payload: dict[str, Any] | None = None) -> None:
        db.execute(
            "INSERT INTO task_events(task_id,event,from_state,to_state,payload_json,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (task_id, event, old, new, json.dumps(payload or {}), _now()),
        )

    def _schedule_ready(self) -> None:
        with self._lock, connect() as db:
            stamp = _now()
            db.execute(
                "UPDATE tasks SET state='expired',finished_at=?,updated_at=? "
                "WHERE state='queued' AND deadline IS NOT NULL AND deadline<=?",
                (stamp, stamp, stamp),
            )
            queued = db.execute(
                "SELECT * FROM tasks WHERE state='queued' ORDER BY priority DESC,created_at"
            ).fetchall()
            available = min(
                self.max_workers, resource_snapshot()["recommended_workers"]
            ) - len(self._futures)
            for row in queued:
                if available <= 0:
                    break
                deps = db.execute(
                    "SELECT t.state FROM task_dependencies d JOIN tasks t ON t.id=d.depends_on "
                    "WHERE d.task_id=?", (row["id"],),
                ).fetchall()
                states = {dep["state"] for dep in deps}
                if states & FAILED_DEPENDENCY_STATES:
                    changed = db.execute(
                        "UPDATE tasks SET state='blocked',finished_at=?,updated_at=? "
                        "WHERE id=? AND state='queued'", (stamp, stamp, row["id"]),
                    ).rowcount
                    if changed:
                        self._event(db, row["id"], "dependency_failed", "queued", "blocked")
                elif all(state in {"succeeded", "superseded"} for state in states):
                    if row["id"] not in self._futures:
                        future = self._pool.submit(self._run, row["id"])
                        self._futures[row["id"]] = future
                        available -= 1
                        future.add_done_callback(lambda _f, tid=row["id"]: self._done(tid))

    def _done(self, task_id: str) -> None:
        with self._lock:
            self._futures.pop(task_id, None)
        self._schedule_ready()

    def _run(self, task_id: str) -> None:
        with connect() as db:
            stamp = _now()
            changed = db.execute(
                "UPDATE tasks SET state='running',started_at=COALESCE(started_at,?),updated_at=? "
                "WHERE id=? AND state='queued' AND cancel_requested=0",
                (stamp, stamp, task_id),
            ).rowcount
            row = db.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            if changed:
                self._event(db, task_id, "started", "queued", "running")
        if not changed or row is None:
            return
        argv, project_name = _decode(row["argv_json"]), row["project"]
        indexed = row["kind"] == "index" or any(
            tuple(argv[:len(prefix)]) == prefix for prefix in _INDEX_PREFIXES
        ) or row["snapshot_id"] is None
        lock = self._project_locks.setdefault(project_name, threading.Lock()) if indexed else None
        try:
            if lock:
                with lock:
                    payload = self._execute(argv)
            else:
                payload = self._execute(argv)
            encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
            byte_count = len(encoded.encode("utf-8"))
            if byte_count > self.output_limit:
                payload = {"schema_version": "1.0", "ok": True, "truncated": True,
                           "summary": {"bytes": byte_count, "limit": self.output_limit}}
                final_state = "partial"
            else:
                data = payload.get("data", {}) if isinstance(payload, dict) else {}
                final_state = "superseded" if data.get("state") == "superseded" else "succeeded"
            self._finish(task_id, final_state, payload, None)
        except Exception as exc:
            error = {"type": type(exc).__name__, "message": str(exc)[:2000]}
            with connect() as db:
                current = db.execute(
                    "SELECT retry_count,max_retries,cancel_requested FROM tasks WHERE id=?", (task_id,)
                ).fetchone()
                if current and not current["cancel_requested"] and current["retry_count"] < current["max_retries"]:
                    db.execute(
                        "UPDATE tasks SET state='queued',retry_count=retry_count+1,updated_at=? "
                        "WHERE id=? AND state='running'", (_now(), task_id),
                    )
                    self._event(db, task_id, "retry", "running", "queued", error)
                    return
            self._finish(task_id, "failed", None, error)

    @staticmethod
    def _execute(argv: list[str]) -> Any:
        from .cli import execute, parser
        return execute(parser().parse_args(argv))

    def _finish(self, task_id: str, state: str, payload: Any, error: Any) -> None:
        with connect() as db:
            row = db.execute("SELECT cancel_requested FROM tasks WHERE id=?", (task_id,)).fetchone()
            final = "cancelled" if row and row["cancel_requested"] else state
            stamp = _now()
            changed = db.execute(
                "UPDATE tasks SET state=?,progress=?,result_json=?,error_json=?,finished_at=?,updated_at=? "
                "WHERE id=? AND state='running'",
                (final, 0 if final == "cancelled" else 1,
                 None if final == "cancelled" else json.dumps(payload, ensure_ascii=False) if payload is not None else None,
                 json.dumps(error) if error is not None else None, stamp, stamp, task_id),
            ).rowcount
            if changed:
                self._event(db, task_id, "finished", "running", final)
