"""Persistence independent DTOs returned to the Web boundary."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProjectView:
    id: str
    name: str
    subject_type: str
    location: str = ""
    alias_status: str = "unverified"
    alias_text: str = ""


@dataclass(frozen=True, slots=True)
class QuestionView:
    id: str
    text: str
    version: int = 1
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class EvidenceView:
    question_text: str
    status: str
    reason: str = ""
    content: str = ""
    source_url: str = ""


@dataclass(frozen=True, slots=True)
class RunView:
    id: str
    project_id: str
    status: str
    initiated_at: str = ""
    finished_at: str = ""
    planned_count: int = 0
    completed_count: int = 0
    items: tuple[EvidenceView, ...] = ()
    is_mock: bool = True

    @property
    def terminal(self) -> bool:
        return self.status in {"SUCCESS", "PARTIAL_SUCCESS", "FAILED", "CANCELLED"}

