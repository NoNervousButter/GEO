"""SQLAlchemy mappings for the V0 tables used by the first vertical slice."""

from __future__ import annotations

from sqlalchemy import ForeignKey, ForeignKeyConstraint, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.persistence import Base


class Operator(Base):
    __tablename__ = "operators"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    display_name: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class Entity(Base):
    __tablename__ = "entities"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    entity_type: Mapped[str] = mapped_column(String, nullable=False)
    display_name: Mapped[str] = mapped_column(String, nullable=False)
    formal_identifier: Mapped[str | None] = mapped_column(String)
    business_context: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)


class Project(Base):
    __tablename__ = "projects"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    operator_id: Mapped[str] = mapped_column(ForeignKey("operators.id"), nullable=False)
    service_entity_id: Mapped[str] = mapped_column(ForeignKey("entities.id"), nullable=False)
    name: Mapped[str] = mapped_column(String, nullable=False)
    alias_review_status: Mapped[str] = mapped_column(String, nullable=False)
    alias_reviewed_at: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)


class EntityAlias(Base):
    __tablename__ = "entity_aliases"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    entity_id: Mapped[str] = mapped_column(ForeignKey("entities.id"), nullable=False)
    alias_text: Mapped[str] = mapped_column(String, nullable=False)
    verification_status: Mapped[str] = mapped_column(String, nullable=False)
    verified_by: Mapped[str | None] = mapped_column(ForeignKey("operators.id"))
    verified_at: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class EntityRelationship(Base):
    __tablename__ = "entity_relationships"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    from_entity_id: Mapped[str] = mapped_column(ForeignKey("entities.id"), nullable=False)
    to_entity_id: Mapped[str] = mapped_column(ForeignKey("entities.id"), nullable=False)
    relationship_type: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    verification_status: Mapped[str] = mapped_column(String, nullable=False)
    verified_at: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class MonitorScopeVersion(Base):
    __tablename__ = "monitor_scope_versions"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    provider_key: Mapped[str] = mapped_column(String, nullable=False)
    access_scope_key: Mapped[str] = mapped_column(String, nullable=False)
    language_tag: Mapped[str | None] = mapped_column(String)
    region_code: Mapped[str | None] = mapped_column(String)
    identity_context_json: Mapped[str] = mapped_column(Text, nullable=False)
    other_settings_json: Mapped[str] = mapped_column(Text, nullable=False)
    verification_status: Mapped[str] = mapped_column(String, nullable=False)
    verified_at: Mapped[str | None] = mapped_column(String)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class Question(Base):
    __tablename__ = "questions"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    enabled: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[str] = mapped_column(String, nullable=False)


class QuestionVersion(Base):
    __tablename__ = "question_versions"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    question_id: Mapped[str] = mapped_column(ForeignKey("questions.id"), nullable=False)
    version_no: Mapped[int] = mapped_column(Integer, nullable=False)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = mapped_column(ForeignKey("operators.id"), nullable=False)
    created_at: Mapped[str] = mapped_column(String, nullable=False)


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id"), nullable=False)
    initiated_by: Mapped[str] = mapped_column(ForeignKey("operators.id"), nullable=False)
    scope_version_id: Mapped[str] = mapped_column(String, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    initiated_at: Mapped[str] = mapped_column(String, nullable=False)
    started_at: Mapped[str | None] = mapped_column(String)
    finished_at: Mapped[str | None] = mapped_column(String)
    lease_token: Mapped[str | None] = mapped_column(String)
    lease_expires_at: Mapped[str | None] = mapped_column(String)
    heartbeat_at: Mapped[str | None] = mapped_column(String)
    project_snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    service_entity_snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    scope_snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    planned_question_count: Mapped[int] = mapped_column(Integer, nullable=False)
    failure_summary: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        ForeignKeyConstraint(["project_id", "scope_version_id"], ["monitor_scope_versions.project_id", "monitor_scope_versions.id"]),
    )


class RunItem(Base):
    __tablename__ = "run_items"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), nullable=False)
    question_id: Mapped[str] = mapped_column(ForeignKey("questions.id"), nullable=False)
    question_version_id: Mapped[str] = mapped_column(String, nullable=False)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    question_text_snapshot: Mapped[str] = mapped_column(Text, nullable=False)
    collection_status: Mapped[str] = mapped_column(String, nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    collected_at: Mapped[str | None] = mapped_column(String)
    terminal_at: Mapped[str | None] = mapped_column(String)
    error_code: Mapped[str | None] = mapped_column(String)
    error_message: Mapped[str | None] = mapped_column(Text)
    __table_args__ = (
        ForeignKeyConstraint(["question_id", "question_version_id"], ["question_versions.question_id", "question_versions.id"]),
    )


class RequestAttempt(Base):
    __tablename__ = "request_attempts"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    run_item_id: Mapped[str] = mapped_column(ForeignKey("run_items.id"), nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False)
    started_at: Mapped[str] = mapped_column(String, nullable=False)
    finished_at: Mapped[str | None] = mapped_column(String)
    provider_request_id: Mapped[str | None] = mapped_column(String)
    error_category: Mapped[str | None] = mapped_column(String)
    error_code: Mapped[str | None] = mapped_column(String)
    error_message: Mapped[str | None] = mapped_column(Text)
    response_metadata_json: Mapped[str] = mapped_column(Text, nullable=False)
    usage_json: Mapped[str | None] = mapped_column(Text)
    observed_cost_micros: Mapped[int | None] = mapped_column(Integer)


class EvidenceArtifact(Base):
    __tablename__ = "evidence_artifacts"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    run_item_id: Mapped[str] = mapped_column(ForeignKey("run_items.id"), nullable=False)
    attempt_id: Mapped[str] = mapped_column(String, nullable=False)
    is_primary: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    storage_mode: Mapped[str] = mapped_column(String, nullable=False)
    media_type: Mapped[str | None] = mapped_column(String)
    content_text: Mapped[str | None] = mapped_column(Text)
    locator: Mapped[str | None] = mapped_column(Text)
    content_sha256: Mapped[str | None] = mapped_column(String)
    byte_size: Mapped[int | None] = mapped_column(Integer)
    captured_at: Mapped[str] = mapped_column(String, nullable=False)
    reviewability_at_capture: Mapped[str] = mapped_column(String, nullable=False)
    current_availability: Mapped[str] = mapped_column(String, nullable=False)
    expires_at: Mapped[str | None] = mapped_column(String)
    unavailable_at: Mapped[str | None] = mapped_column(String)
    limitation_note: Mapped[str | None] = mapped_column(Text)
    retention_policy_snapshot_json: Mapped[str] = mapped_column(Text, nullable=False)
    __table_args__ = (
        ForeignKeyConstraint(["run_item_id", "attempt_id"], ["request_attempts.run_item_id", "request_attempts.id"]),
    )
