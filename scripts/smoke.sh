#!/usr/bin/env bash
# Live smoke run against a running instance (docker compose up or uvicorn).
# Usage: BASE_URL=http://localhost:8000 ./scripts/smoke.sh
set -euo pipefail
BASE_URL="${BASE_URL:-http://localhost:8000}"

echo "== health =="
curl -sS "$BASE_URL/health"; echo

echo "== 1. alice: Mar 2 + Mar 16 (gap at Mar 9), bob: Mar 2 =="
curl -sS -X POST "$BASE_URL/submissions/batch" \
  -H 'Content-Type: application/json' \
  -d '{
        "submissions": [
          {"submission_id": "a-w1", "student_id": "alice", "submitted_at": "2026-03-02T09:00:00Z"},
          {"submission_id": "a-w3", "student_id": "alice", "submitted_at": "2026-03-16T09:00:00Z"},
          {"submission_id": "b-w1", "student_id": "bob",   "submitted_at": "2026-03-02T09:00:00Z"}
        ]
      }'; echo

echo "== stats: cohort Mar 2, streak>=1 / >=2 =="
curl -sS "$BASE_URL/stats?first_week=2026-03-02&weeks=1"; echo
curl -sS "$BASE_URL/stats?first_week=2026-03-02&weeks=2"; echo

echo "== 2. backfill alice's Mar 9 gap =="
curl -sS -X POST "$BASE_URL/submissions/batch" \
  -H 'Content-Type: application/json' \
  -d '{"submissions": [{"submission_id": "a-w2", "student_id": "alice", "submitted_at": "2026-03-09T09:00:00Z"}]}'; echo

echo "== stats after backfill: streak>=3 =="
curl -sS "$BASE_URL/stats?first_week=2026-03-02&weeks=3"; echo

echo "== 3. alice's first week moves earlier to Feb 23 =="
curl -sS -X POST "$BASE_URL/submissions/batch" \
  -H 'Content-Type: application/json' \
  -d '{"submissions": [{"submission_id": "a-w0", "student_id": "alice", "submitted_at": "2026-02-23T09:00:00Z"}]}'; echo

echo "== old cohort Mar 2 (alice removed) =="
curl -sS "$BASE_URL/stats?first_week=2026-03-02&weeks=1"; echo
echo "== new cohort Feb 23 =="
curl -sS "$BASE_URL/stats?first_week=2026-02-23&weeks=1"; echo
curl -sS "$BASE_URL/stats?first_week=2026-02-23&weeks=4"; echo

echo "== cohorts =="
curl -sS "$BASE_URL/cohorts"; echo
