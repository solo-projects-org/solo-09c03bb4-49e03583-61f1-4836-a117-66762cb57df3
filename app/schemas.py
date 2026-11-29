"""Request/response models for the submission tracking API."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class SubmissionItem(BaseModel):
    """One reported submission.

    ``submitted_at`` must carry a UTC offset (``Z`` or ``+08:00``); it is
    normalised to UTC before being stored.  A ``revoked`` item cancels an
    existing submission, so its timestamp is not required.
    """

    model_config = ConfigDict(extra="forbid")

    submission_id: str = Field(min_length=1, max_length=200)
    student_id: str = Field(min_length=1, max_length=200)
    submitted_at: datetime | None = None
    status: Literal["active", "revoked"] = "active"

    @field_validator("submission_id", "student_id")
    @classmethod
    def _not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value

    @field_validator("submitted_at")
    @classmethod
    def _aware_datetime(cls, value: datetime | None) -> datetime | None:
        if value is not None and (
            value.tzinfo is None or value.utcoffset() is None
        ):
            raise ValueError("submitted_at must include a UTC offset (e.g. Z)")
        return value

    @model_validator(mode="after")
    def _active_needs_timestamp(self) -> "SubmissionItem":
        if self.status == "active" and self.submitted_at is None:
            raise ValueError("submitted_at is required for active submissions")
        return self


class BatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    submissions: list[SubmissionItem] = Field(min_length=1, max_length=10000)


class BatchResponse(BaseModel):
    received: int
    applied: int
    unchanged: int
    affected_students: list[str]


class StatsResponse(BaseModel):
    first_week: str
    weeks: int
    cohort_size: int
    continuous_count: int


class CohortItem(BaseModel):
    first_week: str
    cohort_size: int
