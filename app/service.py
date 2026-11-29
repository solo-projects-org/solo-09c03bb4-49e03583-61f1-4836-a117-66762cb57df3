"""Batch ingest, streak recomputation and summary maintenance.

All writes for one batch run in a single SQLite transaction: either every
submission change *and* every affected summary row is committed, or nothing
is.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Iterable

from .schemas import SubmissionItem
from .weeks import canonical_timestamp, consecutive_weeks, utc_week_start


class SubmissionConflict(Exception):
    """A submission id was re-used for a different student."""


@dataclass
class ApplyResult:
    received: int
    applied: int
    unchanged: int
    affected_students: list[str]


def _normalise_batch(items: Iterable[SubmissionItem]) -> list[SubmissionItem]:
    """Collapse duplicate ids; the last occurrence wins.

    A duplicate id that points at two different students is rejected before
    anything is written, because it would make ownership ambiguous.
    """
    latest: dict[str, SubmissionItem] = {}
    owner: dict[str, str] = {}
    for item in items:
        previous_owner = owner.get(item.submission_id)
        if previous_owner is not None and previous_owner != item.student_id:
            raise SubmissionConflict(
                f"submission_id {item.submission_id!r} refers to more than one student"
            )
        owner[item.submission_id] = item.student_id
        latest[item.submission_id] = item
    return list(latest.values())


def _active_weeks(conn, student_id: str) -> list[date]:
    rows = conn.execute(
        "SELECT week_start FROM submissions WHERE student_id = ? AND status = 'active'",
        (student_id,),
    ).fetchall()
    return [date.fromisoformat(row["week_start"]) for row in rows]


def _refresh_student_state(conn, student_id: str) -> tuple[date | None, date | None]:
    """Recompute one student's first week / streak.  Returns (old, new)."""
    row = conn.execute(
        "SELECT first_week FROM student_state WHERE student_id = ?", (student_id,)
    ).fetchone()
    old_first = date.fromisoformat(row["first_week"]) if row else None

    first, streak = consecutive_weeks(_active_weeks(conn, student_id))

    if first is None:
        conn.execute("DELETE FROM student_state WHERE student_id = ?", (student_id,))
    else:
        conn.execute(
            """
            INSERT INTO student_state (student_id, first_week, streak_weeks)
            VALUES (?, ?, ?)
            ON CONFLICT (student_id) DO UPDATE SET
                first_week = excluded.first_week,
                streak_weeks = excluded.streak_weeks
            """,
            (student_id, first.isoformat(), streak),
        )
    return old_first, first


def _refresh_summaries(conn, first_weeks: set[date]) -> None:
    if not first_weeks:
        return
    values = sorted(week.isoformat() for week in first_weeks)
    placeholders = ",".join("?" for _ in values)

    conn.execute(
        f"DELETE FROM cohort_summary WHERE first_week IN ({placeholders})", values
    )
    conn.execute(
        f"""
        INSERT INTO cohort_summary (first_week, student_count)
        SELECT first_week, COUNT(*)
        FROM student_state
        WHERE first_week IN ({placeholders})
        GROUP BY first_week
        """,
        values,
    )

    conn.execute(
        f"DELETE FROM continuity_summary WHERE first_week IN ({placeholders})", values
    )
    conn.execute(
        f"""
        INSERT INTO continuity_summary (first_week, weeks, student_count)
        SELECT first_week, streak_weeks, COUNT(*)
        FROM student_state
        WHERE first_week IN ({placeholders})
        GROUP BY first_week, streak_weeks
        """,
        values,
    )


def _fetch_existing(conn, submission_id: str):
    return conn.execute(
        """
        SELECT submission_id, student_id, submitted_at, week_start, status
        FROM submissions WHERE submission_id = ?
        """,
        (submission_id,),
    ).fetchone()


def _write_submission(conn, item: SubmissionItem, now: str) -> bool:
    """Insert/update one submission.  Returns True if a row changed."""
    existing = _fetch_existing(conn, item.submission_id)

    if existing is not None and existing["student_id"] != item.student_id:
        raise SubmissionConflict(
            f"submission_id {item.submission_id!r} belongs to another student"
        )

    incoming_ts = (
        canonical_timestamp(item.submitted_at)
        if item.submitted_at is not None
        else None
    )
    incoming_week = (
        utc_week_start(item.submitted_at).isoformat()
        if item.submitted_at is not None
        else None
    )

    if existing is None:
        if item.status == "revoked":
            # Revoking something never submitted is a no-op; in particular it
            # must not pre-cancel a future submission with this id.
            return False
        conn.execute(
            """
            INSERT INTO submissions
                (submission_id, student_id, submitted_at, week_start, status, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                item.submission_id,
                item.student_id,
                incoming_ts,
                incoming_week,
                item.status,
                now,
            ),
        )
        return True

    # A revoke without a timestamp keeps the timestamp already on record.
    new_ts = incoming_ts if incoming_ts is not None else existing["submitted_at"]
    new_week = incoming_week if incoming_week is not None else existing["week_start"]

    same = (
        existing["status"] == item.status
        and existing["submitted_at"] == new_ts
        and existing["week_start"] == new_week
    )
    if same:
        return False

    conn.execute(
        """
        UPDATE submissions
        SET submitted_at = ?, week_start = ?, status = ?, updated_at = ?
        WHERE submission_id = ?
        """,
        (new_ts, new_week, item.status, now, item.submission_id),
    )
    return True


def apply_batch(conn, items: list[SubmissionItem], now: str) -> ApplyResult:
    batch = _normalise_batch(items)
    applied = 0
    unchanged = 0

    conn.execute("BEGIN IMMEDIATE")
    try:
        touched_students: set[str] = set()
        for item in batch:
            if _write_submission(conn, item, now):
                applied += 1
            else:
                unchanged += 1
            touched_students.add(item.student_id)

        old_and_new: set[date] = set()
        for student_id in sorted(touched_students):
            old_first, new_first = _refresh_student_state(conn, student_id)
            if old_first is not None:
                old_and_new.add(old_first)
            if new_first is not None:
                old_and_new.add(new_first)

        _refresh_summaries(conn, old_and_new)
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise

    return ApplyResult(
        received=len(items),
        applied=applied,
        unchanged=unchanged,
        affected_students=sorted(touched_students),
    )
