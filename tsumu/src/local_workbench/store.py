from __future__ import annotations

import json
import hashlib
import os
import sqlite3
from pathlib import Path
from typing import Any

from .platform_paths import default_state_home

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS projects (
  name TEXT PRIMARY KEY, root TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS files (
  project TEXT NOT NULL, path TEXT NOT NULL, size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL,
  sha256 TEXT NOT NULL, category TEXT NOT NULL, is_text INTEGER NOT NULL,
  symbols_json TEXT NOT NULL DEFAULT '[]', findings_json TEXT NOT NULL DEFAULT '[]',
  snapshot INTEGER NOT NULL, PRIMARY KEY(project, path)
);
CREATE TABLE IF NOT EXISTS deleted_files (
  project TEXT NOT NULL, path TEXT NOT NULL, snapshot INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS project_state (
  project TEXT PRIMARY KEY, snapshot INTEGER NOT NULL DEFAULT 0, last_metrics_json TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS snapshot_stats (
  project TEXT NOT NULL, snapshot INTEGER NOT NULL, total_bytes INTEGER NOT NULL,
  database_bytes INTEGER NOT NULL, large_bytes INTEGER NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(project, snapshot)
);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY, project TEXT NOT NULL, kind TEXT NOT NULL,
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, duration_ms INTEGER NOT NULL,
  summary_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_kind_project_started
  ON runs(kind,project,started_at);
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY,
  project TEXT NOT NULL,
  kind TEXT NOT NULL DEFAULT 'read',
  argv_json TEXT NOT NULL,
  state TEXT NOT NULL,
  priority INTEGER NOT NULL DEFAULT 0,
  risk TEXT NOT NULL DEFAULT 'low',
  snapshot_id INTEGER,
  cache_key TEXT,
  progress REAL NOT NULL DEFAULT 0,
  deadline TEXT,
  retry_count INTEGER NOT NULL DEFAULT 0,
  max_retries INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT,
  started_at TEXT,
  finished_at TEXT,
  result_json TEXT,
  error_json TEXT,
  cancel_requested INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS tasks_state_priority
  ON tasks(state, priority DESC, created_at ASC);
CREATE TABLE IF NOT EXISTS task_dependencies (
  task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  depends_on TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  PRIMARY KEY(task_id, depends_on),
  CHECK(task_id <> depends_on)
);
CREATE INDEX IF NOT EXISTS task_dependencies_parent ON task_dependencies(depends_on);
CREATE TABLE IF NOT EXISTS task_events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
  event TEXT NOT NULL,
  from_state TEXT,
  to_state TEXT,
  payload_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS task_events_task ON task_events(task_id, id);
CREATE TABLE IF NOT EXISTS snapshots (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project TEXT NOT NULL REFERENCES projects(name),
  base_snapshot_id INTEGER REFERENCES snapshots(id),
  build_id TEXT NOT NULL UNIQUE,
  state TEXT NOT NULL CHECK(state IN ('staging','published','failed','superseded')),
  manifest_hash TEXT,
  started_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TEXT,
  total_files INTEGER,
  total_bytes INTEGER,
  database_bytes INTEGER,
  large_bytes INTEGER,
  metrics_json TEXT NOT NULL DEFAULT '{}',
  categories_json TEXT NOT NULL DEFAULT '{}',
  error_json TEXT
);
CREATE INDEX IF NOT EXISTS snapshots_project_state
  ON snapshots(project, state, id DESC);
CREATE TABLE IF NOT EXISTS content_blobs (
  sha256 TEXT PRIMARY KEY,
  content BLOB NOT NULL,
  byte_count INTEGER NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS snapshot_files (
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id) ON DELETE CASCADE,
  path_id TEXT NOT NULL,
  path TEXT NOT NULL,
  size INTEGER NOT NULL,
  mtime_ns INTEGER NOT NULL,
  sha256 TEXT NOT NULL,
  category TEXT NOT NULL,
  is_text INTEGER NOT NULL CHECK(is_text IN (0,1)),
  content_read INTEGER NOT NULL CHECK(content_read IN (0,1)),
  blob_sha256 TEXT REFERENCES content_blobs(sha256),
  symbols_json TEXT NOT NULL DEFAULT '[]',
  findings_json TEXT NOT NULL DEFAULT '[]',
  PRIMARY KEY(snapshot_id, path),
  UNIQUE(snapshot_id, path_id)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS snapshot_files_category
  ON snapshot_files(snapshot_id, category);
CREATE INDEX IF NOT EXISTS snapshot_files_hash
  ON snapshot_files(snapshot_id, sha256);
CREATE TABLE IF NOT EXISTS snapshot_changes (
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id) ON DELETE CASCADE,
  path TEXT NOT NULL,
  change_kind TEXT NOT NULL CHECK(change_kind IN ('added','modified','deleted')),
  PRIMARY KEY(snapshot_id, path)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS context_packs (
  pack_id TEXT PRIMARY KEY,
  project TEXT NOT NULL REFERENCES projects(name),
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
  base_pack_id TEXT REFERENCES context_packs(pack_id),
  question TEXT NOT NULL,
  byte_budget INTEGER NOT NULL,
  estimator_name TEXT NOT NULL,
  estimator_version TEXT NOT NULL,
  cache_key TEXT NOT NULL UNIQUE,
  payload_json TEXT NOT NULL,
  candidate_bytes INTEGER NOT NULL,
  selected_bytes INTEGER NOT NULL,
  transmitted_bytes INTEGER NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS context_sessions (
  session_id TEXT NOT NULL,
  project TEXT NOT NULL REFERENCES projects(name),
  last_pack_id TEXT REFERENCES context_packs(pack_id),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY(session_id, project)
);
CREATE TABLE IF NOT EXISTS session_evidence (
  session_id TEXT NOT NULL,
  project TEXT NOT NULL,
  evidence_key TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  first_pack_id TEXT NOT NULL REFERENCES context_packs(pack_id),
  last_pack_id TEXT NOT NULL REFERENCES context_packs(pack_id),
  reuse_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY(session_id, project, evidence_key),
  FOREIGN KEY(session_id, project) REFERENCES context_sessions(session_id, project)
    ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS session_evidence_pack
  ON session_evidence(project, session_id, last_pack_id);
CREATE TABLE IF NOT EXISTS evidence_handles (
  fact_id TEXT PRIMARY KEY,
  project TEXT NOT NULL REFERENCES projects(name),
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
  path_id TEXT NOT NULL,
  line_start INTEGER NOT NULL,
  line_end INTEGER NOT NULL,
  content_hash TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS evidence_handles_snapshot
  ON evidence_handles(project, snapshot_id);
CREATE TABLE IF NOT EXISTS proof_bundles (
  proof_bundle_id TEXT PRIMARY KEY,
  project TEXT NOT NULL REFERENCES projects(name),
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
  task_digest TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS proof_bundles_project
  ON proof_bundles(project, snapshot_id, created_at DESC);
CREATE TABLE IF NOT EXISTS evidence_deliveries (
  delivery_id TEXT PRIMARY KEY,
  project TEXT NOT NULL REFERENCES projects(name),
  receiver_id TEXT NOT NULL,
  proof_bundle_id TEXT NOT NULL REFERENCES proof_bundles(proof_bundle_id),
  snapshot_id INTEGER NOT NULL REFERENCES snapshots(id),
  profile TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('prepared','acknowledged','expired')),
  input_digest TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  private_fragments_json TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  acknowledged_at TEXT
);
CREATE INDEX IF NOT EXISTS evidence_deliveries_receiver
  ON evidence_deliveries(project, receiver_id, created_at DESC);
CREATE UNIQUE INDEX IF NOT EXISTS evidence_deliveries_prepared
  ON evidence_deliveries(project,receiver_id,input_digest)
  WHERE state='prepared';
CREATE TABLE IF NOT EXISTS receiver_evidence (
  project TEXT NOT NULL REFERENCES projects(name),
  receiver_id TEXT NOT NULL,
  fragment_id TEXT NOT NULL,
  body_hash TEXT NOT NULL,
  path_id TEXT NOT NULL,
  evidence_class TEXT NOT NULL,
  line_start INTEGER NOT NULL,
  line_end INTEGER NOT NULL,
  redacted_text TEXT NOT NULL,
  content_hash TEXT NOT NULL,
  acknowledged_delivery_id TEXT NOT NULL
    REFERENCES evidence_deliveries(delivery_id),
  updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY(project,receiver_id,fragment_id)
);
CREATE INDEX IF NOT EXISTS receiver_evidence_body
  ON receiver_evidence(project,receiver_id,body_hash);
CREATE INDEX IF NOT EXISTS receiver_evidence_location
  ON receiver_evidence(project,receiver_id,path_id,evidence_class,line_start);
CREATE TABLE IF NOT EXISTS savings_measurements (
  measurement_id TEXT PRIMARY KEY,
  project TEXT NOT NULL REFERENCES projects(name),
  source_kind TEXT NOT NULL,
  source_id TEXT NOT NULL,
  delivery_id TEXT REFERENCES evidence_deliveries(delivery_id),
  receiver_id TEXT,
  route TEXT NOT NULL,
  task_class TEXT NOT NULL,
  task_digest TEXT,
  state TEXT NOT NULL,
  started_at TEXT NOT NULL,
  closed_at TEXT,
  expires_at TEXT,
  hard_measured_json TEXT NOT NULL DEFAULT '{}',
  estimated_json TEXT NOT NULL DEFAULT '{}',
  provenance_json TEXT NOT NULL DEFAULT '{}',
  UNIQUE(project,source_kind,source_id)
);
CREATE INDEX IF NOT EXISTS savings_measurements_project
  ON savings_measurements(project,started_at DESC);
CREATE INDEX IF NOT EXISTS savings_measurements_dimensions
  ON savings_measurements(project,task_class,receiver_id,route);
CREATE TABLE IF NOT EXISTS savings_investments (
  project TEXT PRIMARY KEY REFERENCES projects(name),
  development_hours REAL,
  development_cost REAL,
  currency TEXT,
  labor_value_per_hour REAL,
  source TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS improvement_cycles (
  cycle_id TEXT PRIMARY KEY,
  version TEXT NOT NULL UNIQUE,
  codename TEXT NOT NULL,
  state TEXT NOT NULL CHECK(state IN ('active','eligible','closed')),
  development_tokens INTEGER,
  development_seconds REAL,
  token_multiplier REAL NOT NULL DEFAULT 2.0,
  time_multiplier REAL NOT NULL DEFAULT 2.0,
  started_at TEXT NOT NULL,
  last_checked_at TEXT,
  eligible_at TEXT,
  notified_at TEXT,
  notification_acknowledged_at TEXT,
  updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reuse_results (
  fingerprint TEXT PRIMARY KEY,
  kind TEXT NOT NULL,
  conditions_json TEXT NOT NULL,
  summary_json TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status='success'),
  size_bytes INTEGER NOT NULL CHECK(size_bytes>=0),
  contains_sensitive_data INTEGER NOT NULL DEFAULT 0
    CHECK(contains_sensitive_data=0),
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS reuse_results_created
  ON reuse_results(created_at);
CREATE TABLE IF NOT EXISTS storage_maintenance_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  mode TEXT NOT NULL CHECK(mode IN ('apply','scheduled')),
  observed_state_bytes INTEGER NOT NULL CHECK(observed_state_bytes>=0),
  logical_reclaimed_bytes INTEGER NOT NULL DEFAULT 0
    CHECK(logical_reclaimed_bytes>=0),
  deleted_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


class ClosingConnection(sqlite3.Connection):
    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> bool:
        try:
            return bool(super().__exit__(exc_type, exc_value, traceback))
        finally:
            self.close()


def home() -> Path:
    configured = os.environ.get("WORKBENCH_HOME")
    if configured:
        return Path(configured).expanduser().resolve()
    return default_state_home()


def connect() -> sqlite3.Connection:
    root = home()
    if root.is_symlink():
        raise ValueError("WORKBENCH_HOME must not be a symlink")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    root.chmod(0o700)
    db_path = root / "workbench.sqlite3"
    db = sqlite3.connect(db_path, factory=ClosingConnection, timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    columns = {row["name"] for row in db.execute("PRAGMA table_info(project_state)")}
    if "current_snapshot_id" not in columns:
        db.execute("ALTER TABLE project_state ADD COLUMN current_snapshot_id INTEGER")
    task_columns = {row["name"] for row in db.execute("PRAGMA table_info(tasks)")}
    task_additions = {
        "kind": "TEXT NOT NULL DEFAULT 'read'",
        "risk": "TEXT NOT NULL DEFAULT 'low'",
        "snapshot_id": "INTEGER",
        "cache_key": "TEXT",
        "progress": "REAL NOT NULL DEFAULT 0",
        "deadline": "TEXT",
        "retry_count": "INTEGER NOT NULL DEFAULT 0",
        "max_retries": "INTEGER NOT NULL DEFAULT 0",
        "updated_at": "TEXT",
    }
    for column, declaration in task_additions.items():
        if column not in task_columns:
            db.execute(f"ALTER TABLE tasks ADD COLUMN {column} {declaration}")
    cycle_columns = {
        row["name"]
        for row in db.execute(
            "PRAGMA table_info(improvement_cycles)"
        )
    }
    for column in (
        "last_checked_at", "eligible_at", "notified_at",
        "notification_acknowledged_at",
    ):
        if column not in cycle_columns:
            db.execute(
                f"ALTER TABLE improvement_cycles ADD COLUMN {column} TEXT"
            )
    db.execute(
        "CREATE INDEX IF NOT EXISTS tasks_cache_key ON tasks(cache_key, created_at DESC)"
    )
    db.execute("PRAGMA foreign_keys=ON")
    db_path.chmod(0o600)
    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{db_path}{suffix}")
        if sidecar.exists():
            sidecar.chmod(0o600)
    return db


def connect_read_only() -> sqlite3.Connection:
    """Open the existing state database without creating or migrating it."""
    root = home()
    db_path = root / "workbench.sqlite3"
    if not root.is_dir():
        raise FileNotFoundError("Philip state directory does not exist")
    if db_path.is_symlink() or not db_path.is_file():
        raise FileNotFoundError("Philip state database is unavailable")
    db = sqlite3.connect(
        f"{db_path.as_uri()}?mode=ro",
        uri=True,
        factory=ClosingConnection,
        timeout=30,
    )
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA foreign_keys=ON")
    return db


def connect_existing() -> sqlite3.Connection:
    """Open the existing state database for writes without migrating it."""
    root = home()
    db_path = root / "workbench.sqlite3"
    if not root.is_dir():
        raise FileNotFoundError("Philip state directory does not exist")
    if db_path.is_symlink() or not db_path.is_file():
        raise FileNotFoundError("Philip state database is unavailable")
    db = sqlite3.connect(
        f"{db_path.as_uri()}?mode=rw",
        uri=True,
        factory=ClosingConnection,
        timeout=30,
    )
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def add_project(name: str, root: Path) -> dict[str, Any]:
    resolved = root.expanduser().resolve()
    if not resolved.is_dir():
        raise ValueError(f"not a directory: {resolved}")
    state_root = home()
    if state_root == resolved or state_root.is_relative_to(resolved):
        raise ValueError("WORKBENCH_HOME must be outside the registered project")
    with connect() as db:
        db.execute("INSERT INTO projects(name, root) VALUES(?, ?)", (name, str(resolved)))
        db.execute("INSERT INTO project_state(project) VALUES(?)", (name,))
    return {"name": name, "root": str(resolved), "mode": "read-only"}


def current_snapshot_id(project_name: str) -> int:
    with connect() as db:
        row = db.execute(
            "SELECT current_snapshot_id FROM project_state WHERE project=?",
            (project_name,),
        ).fetchone()
    if row is None:
        raise ValueError(f"unknown project: {project_name}")
    if row["current_snapshot_id"] is None:
        migrated = _migrate_legacy_snapshot(project_name)
        if migrated is None:
            raise ValueError(f"project has no published snapshot: {project_name}")
        return migrated
    return int(row["current_snapshot_id"])


def _migrate_legacy_snapshot(project_name: str) -> int | None:
    """Create one immutable metadata snapshot for pre-v2 test/user state."""
    with connect() as db:
        legacy = db.execute(
            "SELECT * FROM files WHERE project=? ORDER BY path", (project_name,)
        ).fetchall()
        if not legacy:
            return None
        current = db.execute(
            "SELECT current_snapshot_id FROM project_state WHERE project=?", (project_name,)
        ).fetchone()
        if current and current["current_snapshot_id"] is not None:
            return int(current["current_snapshot_id"])
        build_id = f"legacy-{project_name}-{hashlib.sha256(str(len(legacy)).encode()).hexdigest()[:12]}"
        cursor = db.execute(
            """INSERT OR IGNORE INTO snapshots(
               project,build_id,state,completed_at,total_files,total_bytes)
               VALUES(?,?,'published',CURRENT_TIMESTAMP,?,?)""",
            (project_name, build_id, len(legacy), sum(row["size"] for row in legacy)),
        )
        snapshot_id = int(cursor.lastrowid) if cursor.lastrowid else int(
            db.execute("SELECT id FROM snapshots WHERE build_id=?", (build_id,)).fetchone()["id"]
        )
        db.executemany(
            """INSERT OR IGNORE INTO snapshot_files(
               snapshot_id,path_id,path,size,mtime_ns,sha256,category,is_text,content_read,
               blob_sha256,symbols_json,findings_json) VALUES(?,?,?,?,?,?,?,?,0,NULL,?,?)""",
            [
                (
                    snapshot_id,
                    hashlib.sha256(f"{project_name}\0{row['path']}".encode()).hexdigest()[:20],
                    row["path"], row["size"], row["mtime_ns"], row["sha256"], row["category"],
                    row["is_text"], row["symbols_json"], row["findings_json"],
                )
                for row in legacy
            ],
        )
        db.execute(
            "UPDATE project_state SET current_snapshot_id=? WHERE project=? AND current_snapshot_id IS NULL",
            (snapshot_id, project_name),
        )
        return snapshot_id


def snapshot_row(project_name: str, snapshot_id: int | None = None) -> sqlite3.Row:
    selected = current_snapshot_id(project_name) if snapshot_id is None else int(snapshot_id)
    with connect() as db:
        row = db.execute(
            "SELECT * FROM snapshots WHERE id=? AND project=? AND state='published'",
            (selected, project_name),
        ).fetchone()
    if row is None:
        raise ValueError(f"unknown published snapshot {selected} for project {project_name}")
    return row


def project(name: str | None) -> sqlite3.Row:
    with connect() as db:
        if name:
            row = db.execute("SELECT * FROM projects WHERE name=?", (name,)).fetchone()
        else:
            rows = db.execute("SELECT * FROM projects ORDER BY name").fetchall()
            if len(rows) != 1:
                raise ValueError("specify --project (zero or multiple projects registered)")
            row = rows[0]
    if row is None:
        raise ValueError(f"unknown project: {name}")
    return row


def record_run(project_name: str, kind: str, duration_ms: int, summary: dict[str, Any]) -> None:
    with connect() as db:
        db.execute(
            "INSERT INTO runs(project, kind, duration_ms, summary_json) VALUES(?,?,?,?)",
            (project_name, kind, duration_ms, json.dumps(summary, ensure_ascii=False)),
        )
