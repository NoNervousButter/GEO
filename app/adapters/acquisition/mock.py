"""Deterministic, offline acquisition adapter used by the V0 worker tests."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Mapping, Protocol


@dataclass(frozen=True, slots=True)
class CollectionResult:
    reviewable: bool
    content: str = ""
    locator: str = ""
    limitation_note: str = ""
    provider_request_id: str = ""
    response_metadata: dict[str, object] | None = None
    usage: dict[str, object] | None = None


class AcquisitionAdapter(Protocol):
    def collect(self, *, scope: Mapping[str, object], question_id: str, question_text: str) -> CollectionResult: ...


class MockAdapter:
    """Synthetic adapter; it never reads credentials or opens a network socket.

    ``outcomes`` maps question IDs to ``reviewable``, ``unreviewable`` or
    ``failure``.  It exists to exercise terminal and recovery paths, not as a
    product feature or an approximation of a platform response.
    """

    def __init__(
        self,
        *,
        outcomes: Mapping[str, str] | None = None,
        delay_seconds: float = 0.0,
        delay_by_question: Mapping[str, float] | None = None,
        default_outcome: str = "reviewable",
    ) -> None:
        if delay_seconds < 0:
            raise ValueError("delay_seconds must be non-negative")
        if any(delay < 0 for delay in (delay_by_question or {}).values()):
            raise ValueError("question delay must be non-negative")
        if default_outcome not in {"reviewable", "unreviewable", "failure"}:
            raise ValueError("invalid default outcome")
        self.outcomes = dict(outcomes or {})
        self.delay_seconds = delay_seconds
        self.delay_by_question = dict(delay_by_question or {})
        self.default_outcome = default_outcome

    def collect(self, *, scope: Mapping[str, object], question_id: str, question_text: str) -> CollectionResult:
        del scope
        delay = self.delay_by_question.get(question_id, self.delay_seconds)
        if delay:
            time.sleep(delay)
        outcome = self.outcomes.get(question_id, self.default_outcome)
        if outcome == "failure":
            raise RuntimeError("mock acquisition failure")
        if outcome == "unreviewable":
            return CollectionResult(
                reviewable=False,
                content="",
                limitation_note="mock result intentionally has no reviewable evidence",
                provider_request_id=f"mock-{question_id}",
                response_metadata={"adapter": "mock", "mode": "unreviewable"},
            )
        if outcome != "reviewable":
            raise ValueError(f"unknown mock outcome: {outcome}")
        return CollectionResult(
            reviewable=True,
            content=f"Mock answer for: {question_text}",
            locator="mock://local-answer",
            provider_request_id=f"mock-{question_id}",
            response_metadata={"adapter": "mock", "mode": "reviewable"},
            usage={"requests": 1},
        )


__all__ = ["AcquisitionAdapter", "CollectionResult", "MockAdapter"]

