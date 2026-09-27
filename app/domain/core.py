"""Pure values shared by the application and collection worker."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class RunStatus(StrEnum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    PARTIAL_SUCCESS = "PARTIAL_SUCCESS"
    FAILED = "FAILED"


class CollectionStatus(StrEnum):
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    CAPTURED_REVIEWABLE = "CAPTURED_REVIEWABLE"
    CAPTURED_UNREVIEWABLE = "CAPTURED_UNREVIEWABLE"
    FAILED = "FAILED"
    NOT_EXECUTED = "NOT_EXECUTED"


@dataclass(frozen=True, slots=True)
class QuestionPlan:
    question_id: str
    question_version_id: str
    text: str
    ordinal: int

