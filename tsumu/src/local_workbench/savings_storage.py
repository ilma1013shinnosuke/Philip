"""Database access boundary for the savings ledger."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Iterator

from .store import connect


@contextmanager
def transaction(*, immediate: bool = False) -> Iterator[Any]:
    with connect() as db:
        if immediate:
            db.execute("BEGIN IMMEDIATE")
        yield db


def expire_open(db: Any, project: str, now: str) -> None:
    db.execute(
        """UPDATE savings_measurements
           SET state='expired',closed_at=COALESCE(closed_at,expires_at)
           WHERE project=? AND state='open'
             AND datetime(expires_at)<=datetime(?)""",
        (project, now),
    )


def delivery_measurement(db: Any, project: str, delivery_id: str) -> Any:
    return db.execute(
        """SELECT * FROM savings_measurements
           WHERE project=? AND source_kind='delivery' AND source_id=?""",
        (project, delivery_id),
    ).fetchone()


def update_prepare(
    db: Any, measurement_id: str, hard_json: str, estimated_json: str
) -> None:
    db.execute(
        """UPDATE savings_measurements
           SET hard_measured_json=?,estimated_json=?
           WHERE measurement_id=?""",
        (hard_json, estimated_json, measurement_id),
    )


def insert_prepare(db: Any, values: tuple[Any, ...]) -> None:
    db.execute(
        """INSERT INTO savings_measurements(
           measurement_id,project,source_kind,source_id,delivery_id,
           receiver_id,route,task_class,task_digest,state,started_at,
           expires_at,hard_measured_json,estimated_json,provenance_json)
           VALUES(?,?,'delivery',?,?,?,?,?,?,?,?,?,?,?,?)""",
        values,
    )


def measurement_for_finish(
    db: Any, project: str, identifier: str
) -> Any:
    return db.execute(
        """SELECT * FROM savings_measurements
           WHERE project=? AND (measurement_id=? OR delivery_id=?)""",
        (project, identifier, identifier),
    ).fetchone()


def update_finished(
    db: Any,
    measurement_id: str,
    state: str,
    closed_at: str,
    hard_json: str,
    provenance_json: str,
) -> None:
    db.execute(
        """UPDATE savings_measurements
           SET state=?,closed_at=?,hard_measured_json=?,provenance_json=?
           WHERE measurement_id=?""",
        (state, closed_at, hard_json, provenance_json, measurement_id),
    )


def insert_backfill(db: Any, values: tuple[Any, ...]) -> bool:
    cursor = db.execute(
        """INSERT OR IGNORE INTO savings_measurements(
           measurement_id,project,source_kind,source_id,delivery_id,receiver_id,
           route,task_class,task_digest,state,started_at,closed_at,expires_at,
           hard_measured_json,estimated_json,provenance_json)
           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        values,
    )
    return bool(cursor.rowcount)


def expire_prepared_deliveries(db: Any, project: str, now: str) -> None:
    db.execute(
        """UPDATE evidence_deliveries SET state='expired'
           WHERE project=? AND state='prepared'
             AND datetime(expires_at)<=datetime(?)""",
        (project, now),
    )


def deliveries_for_backfill(db: Any, project: str) -> list[Any]:
    return db.execute(
        """SELECT d.*,p.task_digest,p.payload_json AS proof_payload
           FROM evidence_deliveries d
           LEFT JOIN proof_bundles p
             ON p.proof_bundle_id=d.proof_bundle_id
           LEFT JOIN savings_measurements sm
             ON sm.project=d.project
            AND sm.source_kind='delivery'
            AND sm.source_id=d.delivery_id
           WHERE d.project=?
             AND (
               sm.measurement_id IS NULL
               OR (
                 sm.state='open'
                 AND d.state IN ('acknowledged','expired')
               )
             )
           ORDER BY d.created_at""",
        (project,),
    ).fetchall()


def close_backfilled_delivery(
    db: Any, project: str, delivery_id: str, state: str, closed_at: str
) -> None:
    db.execute(
        """UPDATE savings_measurements
           SET state=?,closed_at=COALESCE(closed_at,?)
           WHERE project=? AND source_kind='delivery'
             AND source_id=? AND state='open'""",
        (state, closed_at, project, delivery_id),
    )


def context_packs_for_backfill(db: Any, project: str) -> list[Any]:
    return db.execute(
        """SELECT cp.* FROM context_packs cp
           LEFT JOIN savings_measurements sm
             ON sm.project=cp.project
            AND sm.source_kind='context_pack'
            AND sm.source_id=cp.pack_id
           WHERE cp.project=? AND sm.measurement_id IS NULL
           ORDER BY cp.created_at""",
        (project,),
    ).fetchall()


def runs_for_backfill(db: Any, project: str) -> list[Any]:
    return db.execute(
        """SELECT r.id,r.kind,r.started_at,r.duration_ms,r.summary_json
           FROM runs r
           LEFT JOIN savings_measurements sm
             ON sm.project=r.project
            AND sm.source_kind=('run:' || r.kind)
            AND sm.source_id=CAST(r.id AS TEXT)
           WHERE r.project=? AND r.kind IN
             ('index','context_followup','verification')
             AND sm.measurement_id IS NULL
           ORDER BY r.id""",
        (project,),
    ).fetchall()


def project_names() -> list[str]:
    with connect() as db:
        return [
            row["name"]
            for row in db.execute(
                "SELECT name FROM projects ORDER BY name"
            ).fetchall()
        ]


def upsert_investment(values: tuple[Any, ...]) -> None:
    with connect() as db:
        db.execute(
            """INSERT INTO savings_investments(
               project,development_hours,development_cost,currency,
               labor_value_per_hour,source,updated_at)
               VALUES(?,?,?,?,?,?,?)
               ON CONFLICT(project) DO UPDATE SET
                 development_hours=excluded.development_hours,
                 development_cost=excluded.development_cost,
                 currency=excluded.currency,
                 labor_value_per_hour=excluded.labor_value_per_hour,
                 source=excluded.source,
                 updated_at=excluded.updated_at""",
            values,
        )


def experiment_runs(project: str | None) -> list[Any]:
    with connect() as db:
        if project is None:
            return db.execute(
                """SELECT project,started_at,summary_json FROM runs
                   WHERE kind='experiment' ORDER BY id DESC"""
            ).fetchall()
        return db.execute(
            """SELECT project,started_at,summary_json FROM runs
               WHERE project=? AND kind='experiment' ORDER BY id DESC""",
            (project,),
        ).fetchall()


def current_cycle_exists(db: Any, cycle_id: str) -> bool:
    return db.execute(
        "SELECT 1 FROM improvement_cycles WHERE cycle_id=?", (cycle_id,)
    ).fetchone() is not None


def active_cycle_exists(db: Any) -> bool:
    return db.execute(
        """SELECT 1 FROM improvement_cycles
           WHERE state IN ('active','eligible')
           ORDER BY updated_at DESC LIMIT 1"""
    ).fetchone() is not None


def configure_cycle(values: tuple[Any, ...]) -> None:
    with connect() as db:
        db.execute(
            """INSERT INTO improvement_cycles(
               cycle_id,version,codename,state,development_tokens,
               development_seconds,token_multiplier,time_multiplier,
               started_at,updated_at)
               VALUES(?,?,?,'active',?,?,?,?,?,?)
               ON CONFLICT(version) DO UPDATE SET
                 codename=excluded.codename,
                 development_tokens=excluded.development_tokens,
                 development_seconds=excluded.development_seconds,
                 token_multiplier=excluded.token_multiplier,
                 time_multiplier=excluded.time_multiplier,
                 state='active',
                 eligible_at=NULL,
                 notified_at=NULL,
                 notification_acknowledged_at=NULL,
                 updated_at=excluded.updated_at""",
            values,
        )


def provisional_rows(started_at: str) -> tuple[list[Any], list[Any]]:
    with connect() as db:
        measurements = db.execute(
            """SELECT source_kind,estimated_json
               FROM savings_measurements
               WHERE datetime(started_at)>=datetime(?)
                 AND (
                   state IN ('acknowledged','finished')
                   OR source_kind='run:index'
                 )""",
            (started_at,),
        ).fetchall()
        runs = db.execute(
            """SELECT summary_json FROM runs
               WHERE kind='index' AND datetime(started_at)>=datetime(?)""",
            (started_at,),
        ).fetchall()
    return measurements, runs


def cycle(version: str | None = None) -> Any:
    with connect() as db:
        if version is None:
            return db.execute(
                """SELECT * FROM improvement_cycles
                   ORDER BY updated_at DESC, started_at DESC LIMIT 1"""
            ).fetchone()
        return db.execute(
            "SELECT * FROM improvement_cycles WHERE version=?", (version,)
        ).fetchone()


def update_cycle_check(
    cycle_id: str, now: str, eligible: bool, sent: bool
) -> None:
    with connect() as db:
        db.execute(
            """UPDATE improvement_cycles
               SET state=CASE WHEN ?=1 THEN 'eligible' ELSE state END,
                   last_checked_at=?,
                   eligible_at=CASE
                     WHEN ?=1 THEN COALESCE(eligible_at,?)
                     ELSE eligible_at END,
                   notified_at=CASE
                     WHEN ?=1 THEN ?
                     ELSE notified_at END,
                   updated_at=?
               WHERE cycle_id=?""",
            (
                int(eligible), now, int(eligible), now,
                int(sent), now, now, cycle_id,
            ),
        )


def acknowledge_cycle_notification(cycle_id: str, now: str) -> None:
    with connect() as db:
        db.execute(
            """UPDATE improvement_cycles
               SET notification_acknowledged_at=?,updated_at=?
               WHERE cycle_id=?""",
            (now, now, cycle_id),
        )


def investment(project: str) -> Any:
    with connect() as db:
        return db.execute(
            "SELECT * FROM savings_investments WHERE project=?", (project,)
        ).fetchone()


def measurements(project: str | None) -> list[Any]:
    with connect() as db:
        if project is None:
            return db.execute(
                "SELECT * FROM savings_measurements ORDER BY started_at"
            ).fetchall()
        return db.execute(
            """SELECT * FROM savings_measurements
               WHERE project=? ORDER BY started_at""",
            (project,),
        ).fetchall()
