"""Persistence independent DTOs returned to the Web boundary."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ProjectView:
    id: str
    name: str
    subject_type: str
    subject_name: str = ""
    formal_identifier: str = ""
    location: str = ""
    alias_status: str = "unverified"
    alias_text: str = ""
    organization_name: str = ""
    institution_identifier: str = ""
    relationship: str = ""
    relationship_verification_status: str = ""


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
    question_id: str = ""
    question_version: int = 1
    collected_at: str = ""
    error_code: str = ""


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
    snapshot: dict[str, object] | None = None
    is_mock: bool = True

    @property
    def terminal(self) -> bool:
        return self.status in {"SUCCESS", "PARTIAL_SUCCESS", "FAILED", "CANCELLED"}

