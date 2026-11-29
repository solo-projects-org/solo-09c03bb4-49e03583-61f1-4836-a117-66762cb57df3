"""UTC week helpers.

A week is identified by the UTC date of its Monday.  All timestamps are
normalised to UTC before the week is derived, so ``2026-03-01T23:59:59Z``
(Sunday) belongs to the week of 2026-02-23, while ``2026-03-02T00:00:00Z``
belongs to the week of 2026-03-02.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone


def to_utc(value: datetime) -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")
    return value.astimezone(timezone.utc)


def canonical_timestamp(value: datetime) -> str:
    """Stable storage/comparison form: UTC, microsecond precision, ``Z``."""
    return to_utc(value).isoformat(timespec="microseconds").replace("+00:00", "Z")


def utc_week_start(value: datetime) -> date:
    """Monday (UTC) of the week containing ``value``."""
    d = to_utc(value).date()
    return d - timedelta(days=d.weekday())


def parse_week_start(value: str) -> date:
    """Parse an API week parameter and require it to be a Monday."""
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError("first_week must be an ISO date (YYYY-MM-DD)") from exc
    if parsed.weekday() != 0:
        raise ValueError("first_week must be a UTC Monday (YYYY-MM-DD)")
    return parsed


def consecutive_weeks(weeks: list[date]) -> tuple[date | None, int]:
    """First week and length of the unbroken run starting at that week.

    ``weeks`` may contain duplicates and need not be sorted.  The streak is
    always recomputed over the full set of active weeks, which is what makes
    back-filling a gap join the later weeks to the earlier run.
    """
    if not weeks:
        return None, 0
    ordered = sorted(set(weeks))
    first = ordered[0]
    streak = 1
    expected = first + timedelta(days=7)
    for week in ordered[1:]:
        if week == expected:
            streak += 1
            expected += timedelta(days=7)
        elif week > expected:
            break
        # weeks < expected can only be duplicates and were removed above
    return first, streak
