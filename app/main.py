"""FastAPI application: batch ingest and cohort/continuity queries."""

from __future__ import annotations

import sqlite3
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Query, Request

from .db import connect, init_db, resolve_db_path
from .schemas import BatchRequest, BatchResponse, CohortItem, StatsResponse
from .service import SubmissionConflict, apply_batch
from .weeks import parse_week_start


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.db_path = resolve_db_path()
    init_db(app.state.db_path)
    yield


app = FastAPI(
    title="Practical Assignment Continuity Tracker",
    version="1.0.0",
    lifespan=lifespan,
)


def get_conn(request: Request) -> sqlite3.Connection:
    conn = connect(request.app.state.db_path)
    try:
        yield conn
    finally:
        conn.close()


Conn = Annotated[sqlite3.Connection, Depends(get_conn)]


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/submissions/batch", response_model=BatchResponse)
def ingest_batch(payload: BatchRequest, conn: Conn) -> BatchResponse:
    now = datetime.now(timezone.utc).isoformat(timespec="microseconds")
    try:
        result = apply_batch(conn, payload.submissions, now)
    except SubmissionConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return BatchResponse(
        received=result.received,
        applied=result.applied,
        unchanged=result.unchanged,
        affected_students=result.affected_students,
    )


def _require_monday(value: str) -> str:
    try:
        return parse_week_start(value).isoformat()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/stats", response_model=StatsResponse)
def stats(
    conn: Conn,
    first_week: Annotated[str, Query(description="UTC Monday, YYYY-MM-DD")],
    weeks: Annotated[int, Query(ge=1, description="连续周数")],
) -> StatsResponse:
    """Cohort size and how many of them submitted for at least ``weeks`` weeks.

    Reads only the summary tables written by the ingest transaction.
    """
    week_key = _require_monday(first_week)

    cohort_row = conn.execute(
        "SELECT student_count FROM cohort_summary WHERE first_week = ?", (week_key,)
    ).fetchone()
    cohort_size = cohort_row["student_count"] if cohort_row else 0

    continuous_row = conn.execute(
        """
        SELECT COALESCE(SUM(student_count), 0) AS n
        FROM continuity_summary
        WHERE first_week = ? AND weeks >= ?
        """,
        (week_key, weeks),
    ).fetchone()

    return StatsResponse(
        first_week=week_key,
        weeks=weeks,
        cohort_size=cohort_size,
        continuous_count=continuous_row["n"],
    )


@app.get("/cohorts", response_model=list[CohortItem])
def cohorts(conn: Conn) -> list[CohortItem]:
    rows = conn.execute(
        "SELECT first_week, student_count FROM cohort_summary ORDER BY first_week"
    ).fetchall()
    return [
        CohortItem(first_week=row["first_week"], cohort_size=row["student_count"])
        for row in rows
    ]
