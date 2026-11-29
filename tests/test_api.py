import sqlite3

import pytest
from fastapi.testclient import TestClient

from app.db import init_db
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "test.db"
    monkeypatch.setenv("APP_DB_PATH", str(db_path))
    with TestClient(app) as c:
        c.db_path = str(db_path)
        yield c


def post(client, submissions):
    return client.post("/submissions/batch", json={"submissions": submissions})


def active(sid, student, ts):
    return {"submission_id": sid, "student_id": student, "submitted_at": ts}


def revoke(sid, student, ts=None):
    item = {"submission_id": sid, "student_id": student, "status": "revoked"}
    if ts:
        item["submitted_at"] = ts
    return item


def stats(client, first_week, weeks):
    r = client.get("/stats", params={"first_week": first_week, "weeks": weeks})
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- ingest rules


def test_identical_resubmission_counts_once(client):
    batch = [active("s1", "alice", "2026-03-02T09:00:00Z")]
    assert post(client, batch).json()["applied"] == 1

    r = post(client, batch)
    assert r.status_code == 200
    body = r.json()
    assert body["applied"] == 0 and body["unchanged"] == 1

    assert stats(client, "2026-03-02", 1)["cohort_size"] == 1
    assert stats(client, "2026-03-02", 2)["continuous_count"] == 0


def test_reschedule_moves_submission_between_weeks(client):
    post(client, [active("s1", "alice", "2026-03-02T09:00:00Z")])
    # same id, new date in the following week
    r = post(client, [active("s1", "alice", "2026-03-10T09:00:00Z")])
    assert r.json()["applied"] == 1

    assert stats(client, "2026-03-02", 1)["cohort_size"] == 0
    assert stats(client, "2026-03-09", 1)["cohort_size"] == 1
    assert stats(client, "2026-03-09", 2)["continuous_count"] == 0


def test_two_submissions_same_week_is_one_week(client):
    post(
        client,
        [
            active("s1", "alice", "2026-03-02T01:00:00Z"),
            active("s2", "alice", "2026-03-04T23:00:00Z"),
        ],
    )
    assert stats(client, "2026-03-02", 1)["continuous_count"] == 1
    assert stats(client, "2026-03-02", 2)["continuous_count"] == 0


def test_utc_week_boundary(client):
    post(
        client,
        [
            active("sun", "alice", "2026-03-01T23:59:59Z"),  # week of Feb 23
            active("mon", "bob", "2026-03-02T00:00:00Z"),  # week of Mar 2
        ],
    )
    assert stats(client, "2026-02-23", 1)["cohort_size"] == 1
    assert stats(client, "2026-03-02", 1)["cohort_size"] == 1


def test_offset_timestamp_normalised_to_utc(client):
    # 2026-03-02 07:30 +08:00 == 2026-03-01 23:30 UTC (week of Feb 23)
    post(client, [active("s1", "alice", "2026-03-02T07:30:00+08:00")])
    assert stats(client, "2026-02-23", 1)["cohort_size"] == 1


def test_revoke_existing_submission(client):
    post(client, [active("s1", "alice", "2026-03-02T09:00:00Z")])
    r = post(client, [revoke("s1", "alice")])
    assert r.json()["applied"] == 1
    assert stats(client, "2026-03-02", 1)["cohort_size"] == 0
    assert client.get("/cohorts").json() == []


def test_revoke_unknown_id_is_noop(client):
    r = post(client, [revoke("ghost", "alice")])
    assert r.status_code == 200
    assert r.json()["applied"] == 0
    # a later active report with that id is still accepted
    r = post(client, [active("ghost", "alice", "2026-03-02T09:00:00Z")])
    assert r.json()["applied"] == 1


def test_same_id_other_student_rejected(client):
    post(client, [active("s1", "alice", "2026-03-02T09:00:00Z")])
    r = post(client, [active("s1", "bob", "2026-03-02T09:00:00Z")])
    assert r.status_code == 409


def test_batch_with_conflicting_owner_rejected_before_write(client):
    r = post(
        client,
        [
            active("s1", "alice", "2026-03-02T09:00:00Z"),
            active("s1", "bob", "2026-03-02T09:00:00Z"),
        ],
    )
    assert r.status_code == 409
    assert client.get("/cohorts").json() == []


# ------------------------------------------------------- continuity / backfill


def test_gap_breaks_streak_and_backfill_joins_later_weeks(client):
    post(
        client,
        [
            active("w1", "alice", "2026-03-02T09:00:00Z"),  # Mar 2
            active("w3", "alice", "2026-03-16T09:00:00Z"),  # Mar 16
            active("w4", "alice", "2026-03-23T09:00:00Z"),  # Mar 23
        ],
    )
    # gap at Mar 9 -> only the first week counts
    assert stats(client, "2026-03-02", 1)["continuous_count"] == 1
    assert stats(client, "2026-03-02", 2)["continuous_count"] == 0

    post(client, [active("w2", "alice", "2026-03-09T09:00:00Z")])

    # backfill joins the later weeks, whole run now counts
    for weeks in (1, 2, 3, 4):
        assert stats(client, "2026-03-02", weeks)["continuous_count"] == 1
    assert stats(client, "2026-03-02", 5)["continuous_count"] == 0


def test_revoking_gap_again_shortens_streak(client):
    post(
        client,
        [
            active("w1", "alice", "2026-03-02T09:00:00Z"),
            active("w2", "alice", "2026-03-09T09:00:00Z"),
            active("w3", "alice", "2026-03-16T09:00:00Z"),
        ],
    )
    assert stats(client, "2026-03-02", 3)["continuous_count"] == 1

    post(client, [revoke("w2", "alice")])
    assert stats(client, "2026-03-02", 1)["continuous_count"] == 1
    assert stats(client, "2026-03-02", 2)["continuous_count"] == 0


# ----------------------------------------------------------- first-week change


def test_first_week_change_moves_student_between_cohorts(client):
    post(
        client,
        [
            active("a1", "alice", "2026-03-02T09:00:00Z"),
            active("a2", "alice", "2026-03-09T09:00:00Z"),
            active("b1", "bob", "2026-03-02T09:00:00Z"),
        ],
    )
    assert stats(client, "2026-03-02", 1)["cohort_size"] == 2
    assert stats(client, "2026-03-02", 2)["continuous_count"] == 1

    # alice's earliest submission moves a week earlier
    post(client, [active("a0", "alice", "2026-02-23T09:00:00Z")])

    assert stats(client, "2026-03-02", 1)["cohort_size"] == 1
    assert stats(client, "2026-03-02", 2)["continuous_count"] == 0

    # new cohort: first week Feb 23, streak 4 (Feb23, Mar2, Mar9)
    assert stats(client, "2026-02-23", 1)["cohort_size"] == 1
    assert stats(client, "2026-02-23", 3)["continuous_count"] == 1
    assert stats(client, "2026-02-23", 4)["continuous_count"] == 0


def test_later_first_week_after_revoke(client):
    post(
        client,
        [
            active("a0", "alice", "2026-02-23T09:00:00Z"),
            active("a1", "alice", "2026-03-02T09:00:00Z"),
            active("a2", "alice", "2026-03-09T09:00:00Z"),
        ],
    )
    assert stats(client, "2026-02-23", 3)["continuous_count"] == 1

    post(client, [revoke("a0", "alice")])
    assert stats(client, "2026-02-23", 1)["cohort_size"] == 0
    assert stats(client, "2026-03-02", 1)["cohort_size"] == 1
    assert stats(client, "2026-03-02", 2)["continuous_count"] == 1


def test_untouched_students_keep_their_summary(client):
    post(
        client,
        [
            active("a1", "alice", "2026-03-02T09:00:00Z"),
            active("b1", "bob", "2026-03-02T09:00:00Z"),
        ],
    )
    post(client, [active("b2", "bob", "2026-03-09T09:00:00Z")])
    # alice is untouched and remains a 1-week streak in the cohort
    assert stats(client, "2026-03-02", 1)["cohort_size"] == 2
    assert stats(client, "2026-03-02", 1)["continuous_count"] == 2
    assert stats(client, "2026-03-02", 2)["continuous_count"] == 1


# ------------------------------------------------------------- atomicity


def test_failed_batch_leaves_everything_unchanged(client):
    post(client, [active("base", "carol", "2026-03-02T09:00:00Z")])
    before_stats = stats(client, "2026-03-02", 1)
    before_cohorts = client.get("/cohorts").json()

    # alice's new submission is written first, then the conflict on "base"
    # (owned by carol) raises -> the whole batch must roll back.
    r = post(
        client,
        [
            active("new", "alice", "2026-03-02T09:00:00Z"),
            active("base", "bob", "2026-03-02T09:00:00Z"),
        ],
    )
    assert r.status_code == 409

    assert client.get("/cohorts").json() == before_cohorts
    assert stats(client, "2026-03-02", 1) == before_stats

    conn = sqlite3.connect(client.db_path)
    rows = conn.execute(
        "SELECT submission_id FROM submissions WHERE submission_id = 'new'"
    ).fetchall()
    conn.close()
    assert rows == []


# ------------------------------------------------------------- validation


def test_naive_timestamp_rejected(client):
    r = post(client, [active("s1", "alice", "2026-03-02T09:00:00")])
    assert r.status_code == 422


def test_non_monday_week_rejected(client):
    r = client.get("/stats", params={"first_week": "2026-03-03", "weeks": 1})
    assert r.status_code == 422


def test_weeks_must_be_positive(client):
    r = client.get("/stats", params={"first_week": "2026-03-02", "weeks": 0})
    assert r.status_code == 422


def test_empty_batch_rejected(client):
    r = client.post("/submissions/batch", json={"submissions": []})
    assert r.status_code == 422


# ------------------------------------------------------------- extra edges


def test_duplicate_ids_in_one_batch_last_wins(client):
    r = post(
        client,
        [
            active("s1", "alice", "2026-03-02T09:00:00Z"),
            active("s1", "alice", "2026-03-10T09:00:00Z"),
        ],
    )
    assert r.json()["applied"] == 1
    assert stats(client, "2026-03-02", 1)["cohort_size"] == 0
    assert stats(client, "2026-03-09", 1)["cohort_size"] == 1


def test_revoke_with_new_timestamp_keeps_week(client):
    post(client, [active("s1", "alice", "2026-03-02T09:00:00Z")])
    post(client, [revoke("s1", "alice", "2026-03-04T12:00:00Z")])
    assert stats(client, "2026-03-02", 1)["cohort_size"] == 0
    # revoking again is a no-op and stays revoked
    r = post(client, [revoke("s1", "alice")])
    assert r.json()["applied"] == 0
    assert stats(client, "2026-03-02", 1)["cohort_size"] == 0


def test_student_with_two_separate_runs_uses_first_week_run(client):
    # Mar 2, Mar 9, then a gap, then Mar 30, Apr 6
    post(
        client,
        [
            active("r1", "alice", "2026-03-02T09:00:00Z"),
            active("r2", "alice", "2026-03-09T09:00:00Z"),
            active("r3", "alice", "2026-03-30T09:00:00Z"),
            active("r4", "alice", "2026-04-06T09:00:00Z"),
        ],
    )
    assert stats(client, "2026-03-02", 2)["continuous_count"] == 1
    assert stats(client, "2026-03-02", 3)["continuous_count"] == 0
    assert stats(client, "2026-03-02", 1)["cohort_size"] == 1


def test_cohort_size_counts_students_not_submissions(client):
    post(
        client,
        [
            active("a1", "alice", "2026-03-02T09:00:00Z"),
            active("a2", "alice", "2026-03-03T09:00:00Z"),
            active("b1", "bob", "2026-03-04T09:00:00Z"),
        ],
    )
    body = stats(client, "2026-03-02", 1)
    assert body["cohort_size"] == 2
    assert body["continuous_count"] == 2


def test_unknown_cohort_returns_zero(client):
    body = stats(client, "2026-05-04", 1)
    assert body == {
        "first_week": "2026-05-04",
        "weeks": 1,
        "cohort_size": 0,
        "continuous_count": 0,
    }


def test_invalid_json_shape_rejected(client):
    r = client.post("/submissions/batch", json={"submissions": [{"student_id": "x"}]})
    assert r.status_code == 422
    r = client.post("/submissions/batch", json={"submissions": [], "extra": 1})
    assert r.status_code == 422
