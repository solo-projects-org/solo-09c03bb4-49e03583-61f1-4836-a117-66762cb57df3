"""SQLite connection and schema management."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

DEFAULT_DB_PATH = "data/tracker.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS submissions (
    submission_id  TEXT PRIMARY KEY,
    student_id     TEXT NOT NULL,
    submitted_at   TEXT NOT NULL,
    week_start     TEXT NOT NULL,
    status         TEXT NOT NULL CHECK (status IN ('active', 'revoked')),
    updated_at     TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_submissions_student_status
    ON submissions (student_id, status);

CREATE TABLE IF NOT EXISTS student_state (
    student_id   TEXT PRIMARY KEY,
    first_week   TEXT NOT NULL,
    streak_weeks INTEGER NOT NULL CHECK (streak_weeks >= 1)
);

CREATE INDEX IF NOT EXISTS idx_student_state_first_week
    ON student_state (first_week);

-- 汇总：每个首交周的入组人数
CREATE TABLE IF NOT EXISTS cohort_summary (
    first_week    TEXT PRIMARY KEY,
    student_count INTEGER NOT NULL CHECK (student_count >= 0)
);

-- 汇总：首交周 + 连续周数 -> 连续交满该周数的人数
CREATE TABLE IF NOT EXISTS continuity_summary (
    first_week    TEXT NOT NULL,
    weeks         INTEGER NOT NULL CHECK (weeks >= 1),
    student_count INTEGER NOT NULL CHECK (student_count >= 0),
    PRIMARY KEY (first_week, weeks)
);
"""


def resolve_db_path(db_path: str | None = None) -> str:
    return db_path or os.environ.get("APP_DB_PATH", DEFAULT_DB_PATH)


def connect(db_path: str) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        db_path,
        timeout=30.0,
        isolation_level=None,  # explicit BEGIN/COMMIT below
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: str) -> None:
    conn = connect(db_path)
    try:
        # WAL is persistent in the database file, so set it once here rather
        # than on every request connection (which would need a write lock).
        conn.execute("PRAGMA journal_mode = WAL")
        conn.executescript(SCHEMA)
    finally:
        conn.close()
