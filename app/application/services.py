"""Application use cases for the first formal SQLAlchemy vertical slice."""

from __future__ import annotations

import json
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.domain import CollectionStatus, new_id, utc_now
from app.models import (
    Entity,
    EntityAlias,
    EntityRelationship,
    EvidenceArtifact,
    MonitorScopeVersion,
    Operator,
    Project,
    Question,
    QuestionVersion,
    RequestAttempt,
    Run,
    RunItem,
)
from app.persistence import read_session, write_session
from app.repositories import ProjectRepository, RunRepository

from .views import EvidenceView, ProjectView, QuestionView, RunView


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class ProjectService:
    """Create and query the project configuration aggregate."""

    def __init__(
        self,
        factory: sessionmaker[Session],
        *,
        operator_id: str = "operator_local",
        provider_key: str = "mock-provider",
    ) -> None:
        self.factory = factory
        self.operator_id = operator_id
        self.provider_key = provider_key

    def create_project(
        self,
        *,
        name: str,
        subject_type: str = "teacher",
        location: str = "",
        alias_status: str = "unverified",
        alias_text: str = "",
        subject_name: str | None = None,
        formal_identifier: str | None = None,
        institution_name: str | None = None,
        institution_identifier: str | None = None,
        organization_name: str | None = None,
        relationship: str | None = None,
    ) -> ProjectView:
        name = name.strip()
        institution_name = institution_name or organization_name
        if not name:
            raise ValueError("project name is required")
        entity_type = {"teacher": "PERSON", "institution": "ORGANIZATION"}.get(subject_type)
        if entity_type is None:
            raise ValueError("subject_type must be teacher or institution")
        status_map = {"unverified": "PENDING", "none": "CONFIRMED_NONE", "verified": "CONFIRMED_WITH_ALIASES"}
        db_alias_status = status_map.get(alias_status)
        if db_alias_status is None:
            raise ValueError("alias_status is invalid")
        alias_text = alias_text.strip()
        if db_alias_status == "CONFIRMED_WITH_ALIASES" and not alias_text:
            raise ValueError("verified alias is required")
        now = utc_now()
        with write_session(self.factory) as session:
            operator = session.get(Operator, self.operator_id)
            if operator is None:
                operator = Operator(id=self.operator_id, display_name="本地操作者", created_at=now)
                session.add(operator)
            entity = Entity(
                id=new_id("entity"),
                entity_type=entity_type,
                display_name=(subject_name.strip() if subject_name else name),
                formal_identifier=formal_identifier.strip() if formal_identifier else None,
                business_context=_json({"location": location.strip()}) if location.strip() else None,
                created_at=now,
                updated_at=now,
            )
            project = Project(
                id=new_id("project"),
                operator_id=self.operator_id,
                service_entity_id=entity.id,
                name=name,
                alias_review_status=db_alias_status,
                alias_reviewed_at=now if db_alias_status != "PENDING" else None,
                created_at=now,
                updated_at=now,
            )
            scope = MonitorScopeVersion(
                id=new_id("scope"),
                project_id=project.id,
                version_no=1,
                provider_key=self.provider_key,
                access_scope_key="mock-local",
                language_tag="zh-CN",
                region_code="CN-ZJ-NB-CIXI",
                identity_context_json=_json({"signed_in": False}),
                other_settings_json=_json({"mode": "mock", "location": location.strip(), "alias_review_status": db_alias_status, "active_alias": alias_text or None}),
                verification_status="VERIFIED",
                verified_at=now,
                created_at=now,
            )
            # Without ORM relationships SQLAlchemy cannot infer this insert
            # ordering from foreign keys.  Flush the parents before the scope
            # and alias rows so SQLite's FK checks remain enabled.
            session.add_all([operator, entity, project])
            session.flush()
            session.add(scope)
            if institution_name and entity_type == "PERSON":
                institution = Entity(
                    id=new_id("entity"),
                    entity_type="ORGANIZATION",
                    display_name=institution_name.strip(),
                    formal_identifier=institution_identifier.strip() if institution_identifier else None,
                    business_context=None,
                    created_at=now,
                    updated_at=now,
                )
                session.add(institution)
                session.flush()
                session.add(
                    EntityRelationship(
                        id=new_id("relationship"),
                        project_id=project.id,
                        from_entity_id=entity.id,
                        to_entity_id=institution.id,
                        relationship_type=relationship.strip() if relationship and relationship.strip() else "TEACHES_AT",
                        description=None,
                        verification_status="PENDING",
                        verified_at=None,
                        created_at=now,
                    )
                )
            if alias_text:
                session.add(
                    EntityAlias(
                        id=new_id("alias"),
                        project_id=project.id,
                        entity_id=entity.id,
                        alias_text=alias_text,
                        verification_status="CONFIRMED" if db_alias_status == "CONFIRMED_WITH_ALIASES" else "PENDING",
                        verified_by=self.operator_id if db_alias_status == "CONFIRMED_WITH_ALIASES" else None,
                        verified_at=now if db_alias_status == "CONFIRMED_WITH_ALIASES" else None,
                        created_at=now,
                    )
                )
            session.flush()
            return self._project_view(session, project)

    def update_project(
        self,
        project_id: str,
        *,
        name: str | None = None,
        subject_name: str | None = None,
        formal_identifier: str | None = None,
        location: str | None = None,
        institution_name: str | None = None,
        institution_identifier: str | None = None,
        relationship: str | None = None,
        alias_status: str | None = None,
        alias_text: str | None = None,
    ) -> ProjectView:
        """Edit current configuration while recording a new scope snapshot."""
        now = utc_now()
        with write_session(self.factory) as session:
            project = session.get(Project, project_id)
            if project is None:
                raise KeyError(project_id)
            entity = session.get(Entity, project.service_entity_id)
            if entity is None:
                raise ValueError("project entity is missing")
            if name is not None:
                if not name.strip():
                    raise ValueError("project name is required")
                project.name = name.strip()
            if subject_name is not None:
                if not subject_name.strip():
                    raise ValueError("subject name is required")
                entity.display_name = subject_name.strip()
            if formal_identifier is not None:
                entity.formal_identifier = formal_identifier.strip() or None
            if location is not None:
                context = json.loads(entity.business_context or "{}")
                context["location"] = location.strip()
                entity.business_context = _json(context)
            if any(value is not None for value in (institution_name, institution_identifier, relationship)):
                relation = session.scalar(
                    select(EntityRelationship)
                    .where(
                        EntityRelationship.project_id == project.id,
                        EntityRelationship.from_entity_id == entity.id,
                        EntityRelationship.verification_status != "REJECTED",
                    )
                    .order_by(EntityRelationship.created_at.desc(), EntityRelationship.id.desc())
                )
                institution = session.get(Entity, relation.to_entity_id) if relation else None
                clear_relation = relation is not None and (
                    (institution_name is not None and not institution_name.strip())
                    or (relationship is not None and not relationship.strip() and institution_name is not None)
                )
                if clear_relation:
                    relation.verification_status = "REJECTED"
                    relation.verified_at = now
                elif institution_name is not None and institution_name.strip():
                    if relation is None:
                        institution = Entity(
                            id=new_id("entity"),
                            entity_type="ORGANIZATION",
                            display_name=institution_name.strip(),
                            formal_identifier=(institution_identifier or "").strip() or None,
                            business_context=None,
                            created_at=now,
                            updated_at=now,
                        )
                        session.add(institution)
                        session.flush()
                        relation = EntityRelationship(
                            id=new_id("relationship"),
                            project_id=project.id,
                            from_entity_id=entity.id,
                            to_entity_id=institution.id,
                            relationship_type=(relationship.strip() if relationship and relationship.strip() else "TEACHES_AT"),
                            description=None,
                            verification_status="PENDING",
                            verified_at=None,
                            created_at=now,
                        )
                        session.add(relation)
                    else:
                        if institution is None:
                            raise ValueError("project institution is missing")
                        institution.display_name = institution_name.strip()
                        institution.updated_at = now
                        if institution_identifier is not None:
                            institution.formal_identifier = institution_identifier.strip() or None
                        if relationship is not None and relationship.strip():
                            relation.relationship_type = relationship.strip()
                elif relation is not None:
                    if institution_identifier is not None and institution is not None:
                        institution.formal_identifier = institution_identifier.strip() or None
                    if relationship is not None and relationship.strip():
                        relation.relationship_type = relationship.strip()
            if alias_status is not None:
                status_map = {"unverified": "PENDING", "none": "CONFIRMED_NONE", "verified": "CONFIRMED_WITH_ALIASES"}
                mapped = status_map.get(alias_status)
                if mapped is None:
                    raise ValueError("alias_status is invalid")
                text = "" if mapped == "CONFIRMED_NONE" else (alias_text or "").strip()
                if mapped == "CONFIRMED_WITH_ALIASES" and not text:
                    raise ValueError("verified alias is required")
                project.alias_review_status = mapped
                project.alias_reviewed_at = now if mapped != "PENDING" else None
                aliases = list(session.scalars(select(EntityAlias).where(EntityAlias.project_id == project.id)))
                for old_alias in aliases:
                    old_alias.verification_status = "REJECTED"
                    old_alias.verified_by = self.operator_id
                    old_alias.verified_at = now
                if text:
                    matching = next((item for item in aliases if item.alias_text == text), None)
                    if matching:
                        matching.verification_status = "CONFIRMED" if mapped == "CONFIRMED_WITH_ALIASES" else "PENDING"
                        matching.verified_by = self.operator_id if mapped == "CONFIRMED_WITH_ALIASES" else None
                        matching.verified_at = now if mapped == "CONFIRMED_WITH_ALIASES" else None
                    else:
                        session.add(EntityAlias(
                            id=new_id("alias"), project_id=project.id, entity_id=entity.id,
                            alias_text=text, verification_status="CONFIRMED" if mapped == "CONFIRMED_WITH_ALIASES" else "PENDING",
                            verified_by=self.operator_id if mapped == "CONFIRMED_WITH_ALIASES" else None,
                            verified_at=now if mapped == "CONFIRMED_WITH_ALIASES" else None, created_at=now,
                        ))
            project.updated_at = now
            current = ProjectRepository(session).get_scope(project.id)
            if current is not None:
                settings = json.loads(current.other_settings_json)
                if location is not None:
                    settings["location"] = location.strip()
                if alias_status is not None:
                    settings["alias_review_status"] = project.alias_review_status
                    settings["active_alias"] = alias_text.strip() if alias_text else None
                session.add(MonitorScopeVersion(
                    id=new_id("scope"), project_id=project.id, version_no=current.version_no + 1,
                    provider_key=current.provider_key, access_scope_key=current.access_scope_key,
                    language_tag=current.language_tag, region_code=current.region_code,
                    identity_context_json=current.identity_context_json, other_settings_json=_json(settings),
                    verification_status=current.verification_status, verified_at=current.verified_at, created_at=now,
                ))
            session.flush()
            return self._project_view(session, project)

    def get_project(self, project_id: str) -> ProjectView | None:
        with read_session(self.factory) as session:
            project = session.get(Project, project_id)
            return self._project_view(session, project) if project else None

    def list_projects(self) -> list[ProjectView]:
        with read_session(self.factory) as session:
            return [self._project_view(session, item) for item in ProjectRepository(session).list()]

    def create_question(self, *, project_id: str, text: str) -> QuestionView:
        text = text.strip()
        if not text:
            raise ValueError("question text is required")
        now = utc_now()
        with write_session(self.factory) as session:
            project = session.get(Project, project_id)
            if project is None:
                raise KeyError(project_id)
            question = Question(id=new_id("question"), project_id=project_id, enabled=1, created_at=now, updated_at=now)
            version = QuestionVersion(
                id=new_id("question_version"),
                question_id=question.id,
                version_no=1,
                question_text=text,
                created_by=self.operator_id,
                created_at=now,
            )
            session.add_all([question, version])
            session.flush()
            return QuestionView(id=question.id, text=text, version=1, enabled=True)

    def list_questions(self, project_id: str) -> list[QuestionView]:
        with read_session(self.factory) as session:
            repo = ProjectRepository(session)
            result: list[QuestionView] = []
            for question in repo.list_questions(project_id):
                version = repo.latest_question_version(question.id)
                if version:
                    result.append(QuestionView(question.id, version.question_text, version.version_no, bool(question.enabled)))
            return result

    def update_question(self, *, project_id: str, question_id: str, text: str) -> QuestionView:
        text = text.strip()
        if not text:
            raise ValueError("question text is required")
        now = utc_now()
        with write_session(self.factory) as session:
            question = session.scalar(select(Question).where(Question.id == question_id, Question.project_id == project_id))
            if question is None:
                raise KeyError(question_id)
            latest = session.scalar(
                select(QuestionVersion).where(QuestionVersion.question_id == question_id).order_by(QuestionVersion.version_no.desc())
            )
            version_no = (latest.version_no if latest else 0) + 1
            session.add(QuestionVersion(
                id=new_id("question_version"), question_id=question_id, version_no=version_no,
                question_text=text, created_by=self.operator_id, created_at=now,
            ))
            question.updated_at = now
            session.flush()
            return QuestionView(question_id, text, version_no, bool(question.enabled))

    def set_question_enabled(self, *, project_id: str, question_id: str, enabled: bool) -> QuestionView:
        now = utc_now()
        with write_session(self.factory) as session:
            question = session.scalar(select(Question).where(Question.id == question_id, Question.project_id == project_id))
            if question is None:
                raise KeyError(question_id)
            question.enabled = 1 if enabled else 0
            question.updated_at = now
            latest = session.scalar(select(QuestionVersion).where(QuestionVersion.question_id == question_id).order_by(QuestionVersion.version_no.desc()))
            if latest is None:
                raise ValueError("question version is missing")
            return QuestionView(question_id, latest.question_text, latest.version_no, bool(question.enabled))

    @staticmethod
    def _project_view(session: Session, project: Project) -> ProjectView:
        entity = session.get(Entity, project.service_entity_id)
        location = ""
        if entity and entity.business_context:
            try:
                location = str(json.loads(entity.business_context).get("location", ""))
            except (TypeError, ValueError):
                location = ""
        alias = session.scalar(
            select(EntityAlias)
            .where(EntityAlias.project_id == project.id, EntityAlias.verification_status != "REJECTED")
            .order_by(EntityAlias.created_at.desc(), EntityAlias.id.desc())
        )
        alias_status = {
            "PENDING": "unverified",
            "CONFIRMED_NONE": "none",
            "CONFIRMED_WITH_ALIASES": "verified",
        }.get(project.alias_review_status, "unverified")
        subject_type = "teacher" if entity and entity.entity_type == "PERSON" else "institution"
        organization_name = ""
        institution_identifier = ""
        relationship = ""
        relationship_verification_status = ""
        if entity:
            relation = session.scalar(
                select(EntityRelationship)
                .where(
                    EntityRelationship.project_id == project.id,
                    EntityRelationship.from_entity_id == entity.id,
                    EntityRelationship.verification_status != "REJECTED",
                )
                .order_by(EntityRelationship.created_at.desc(), EntityRelationship.id.desc())
            )
            if relation:
                institution = session.get(Entity, relation.to_entity_id)
                if institution:
                    organization_name = institution.display_name
                    institution_identifier = institution.formal_identifier or ""
                relationship = relation.relationship_type
                relationship_verification_status = relation.verification_status
        return ProjectView(
            id=project.id,
            name=project.name,
            subject_type=subject_type,
            subject_name=entity.display_name if entity else "",
            formal_identifier=entity.formal_identifier if entity and entity.formal_identifier else "",
            location=location,
            alias_status=alias_status,
            alias_text=alias.alias_text if alias else "",
            organization_name=organization_name,
            institution_identifier=institution_identifier,
            relationship=relationship,
            relationship_verification_status=relationship_verification_status,
        )


class RunService:
    """Build immutable run plans and expose run/evidence read models."""

    def __init__(self, factory: sessionmaker[Session]) -> None:
        self.factory = factory

    def create_run(self, *, project_id: str, idempotency_key: str) -> RunView:
        idempotency_key = idempotency_key.strip()
        if not idempotency_key:
            raise ValueError("idempotency_key is required")
        now = utc_now()
        with write_session(self.factory) as session:
            repo = ProjectRepository(session)
            project = repo.get(project_id)
            if project is None:
                raise KeyError(project_id)
            if project.alias_review_status == "PENDING":
                raise ValueError("project configuration requires alias review")
            existing = RunRepository(session).get_by_idempotency(project_id, idempotency_key)
            if existing:
                return self._run_view(session, existing)
            scope = repo.get_scope(project_id)
            entity = session.get(Entity, project.service_entity_id)
            questions = repo.list_questions(project_id, enabled_only=True)
            if scope is None or entity is None:
                raise ValueError("project configuration is incomplete")
            plans = []
            for ordinal, question in enumerate(questions, start=1):
                version = repo.latest_question_version(question.id)
                if version is not None:
                    plans.append((ordinal, question, version))
            if not plans:
                raise ValueError("at least one enabled question is required")
            project_snapshot = {
                "id": project.id,
                "name": project.name,
                "operator_id": project.operator_id,
                "aliases": [
                    alias.alias_text
                    for alias in session.scalars(
                        select(EntityAlias).where(
                            EntityAlias.project_id == project.id,
                            EntityAlias.verification_status == "CONFIRMED",
                        )
                    )
                ],
            }
            entity_snapshot = {
                "id": entity.id,
                "entity_type": entity.entity_type,
                "display_name": entity.display_name,
                "formal_identifier": entity.formal_identifier,
                "business_context": entity.business_context,
            }
            relation = session.scalar(
                select(EntityRelationship)
                .where(
                    EntityRelationship.project_id == project.id,
                    EntityRelationship.from_entity_id == entity.id,
                    EntityRelationship.verification_status != "REJECTED",
                )
                .order_by(EntityRelationship.created_at.desc(), EntityRelationship.id.desc())
            )
            if relation is not None:
                institution = session.get(Entity, relation.to_entity_id)
                entity_snapshot["institution"] = (
                    {
                        "id": institution.id,
                        "entity_type": institution.entity_type,
                        "display_name": institution.display_name,
                        "formal_identifier": institution.formal_identifier,
                        "business_context": institution.business_context,
                    }
                    if institution is not None
                    else None
                )
                entity_snapshot["relationship"] = {
                    "id": relation.id,
                    "type": relation.relationship_type,
                    "verification_status": relation.verification_status,
                }
            scope_snapshot = {
                "id": scope.id,
                "version_no": scope.version_no,
                "provider_key": scope.provider_key,
                "access_scope_key": scope.access_scope_key,
                "language_tag": scope.language_tag,
                "region_code": scope.region_code,
                "identity_context": json.loads(scope.identity_context_json),
                "other_settings": json.loads(scope.other_settings_json),
            }
            run = Run(
                id=new_id("run"),
                project_id=project_id,
                initiated_by=project.operator_id,
                scope_version_id=scope.id,
                idempotency_key=idempotency_key,
                status="QUEUED",
                initiated_at=now,
                started_at=None,
                finished_at=None,
                lease_token=None,
                lease_expires_at=None,
                heartbeat_at=None,
                project_snapshot_json=_json(project_snapshot),
                service_entity_snapshot_json=_json(entity_snapshot),
                scope_snapshot_json=_json(scope_snapshot),
                planned_question_count=len(plans),
                failure_summary=None,
            )
            session.add(run)
            for ordinal, question, version in plans:
                session.add(
                    RunItem(
                        id=new_id("run_item"),
                        run_id=run.id,
                        question_id=question.id,
                        question_version_id=version.id,
                        ordinal=ordinal,
                        question_text_snapshot=version.question_text,
                        collection_status=CollectionStatus.PENDING,
                        attempt_count=0,
                        collected_at=None,
                        terminal_at=None,
                        error_code=None,
                        error_message=None,
                    )
                )
            try:
                session.flush()
            except IntegrityError as exc:
                # The partial unique index protects the active-run invariant;
                # callers receive a domain error rather than a SQL detail.
                raise ValueError("another active run already exists") from exc
            return self._run_view(session, run)

    def get_run(self, run_id: str) -> RunView | None:
        with read_session(self.factory) as session:
            run = session.get(Run, run_id)
            return self._run_view(session, run) if run else None

    def list_runs(self, project_id: str) -> list[RunView]:
        with read_session(self.factory) as session:
            return [self._run_view(session, run) for run in RunRepository(session).list_for_project(project_id)]

    @staticmethod
    def _run_view(session: Session, run: Run | None) -> RunView:
        if run is None:
            raise KeyError("run")
        items = list(session.scalars(select(RunItem).where(RunItem.run_id == run.id).order_by(RunItem.ordinal)))
        evidence_views: list[EvidenceView] = []
        completed = 0
        for item in items:
            if item.collection_status in {
                CollectionStatus.CAPTURED_REVIEWABLE,
                CollectionStatus.CAPTURED_UNREVIEWABLE,
                CollectionStatus.FAILED,
                CollectionStatus.NOT_EXECUTED,
            }:
                completed += 1
            evidence = session.scalar(
                select(EvidenceArtifact)
                .where(EvidenceArtifact.run_item_id == item.id, EvidenceArtifact.is_primary == 1)
                .order_by(EvidenceArtifact.captured_at.desc())
            )
            evidence_views.append(
                EvidenceView(
                    question_text=item.question_text_snapshot,
                    status=item.collection_status,
                    reason=item.error_message or (evidence.limitation_note if evidence else ""),
                    content=evidence.content_text if evidence and evidence.content_text else "",
                    source_url=evidence.locator if evidence and evidence.locator else "",
                    question_id=item.question_id,
                    question_version=(
                        session.scalar(select(QuestionVersion.version_no).where(QuestionVersion.id == item.question_version_id))
                        or 1
                    ),
                    collected_at=item.collected_at or "",
                    error_code=item.error_code or "",
                )
            )
        try:
            snapshot = {
                "project": json.loads(run.project_snapshot_json),
                "service_entity": json.loads(run.service_entity_snapshot_json),
                "scope": json.loads(run.scope_snapshot_json),
            }
        except (TypeError, ValueError):
            snapshot = None
        return RunView(
            id=run.id,
            project_id=run.project_id,
            status=run.status,
            initiated_at=run.initiated_at,
            finished_at=run.finished_at or "",
            planned_count=run.planned_question_count,
            completed_count=completed,
            items=tuple(evidence_views),
            snapshot=snapshot,
            is_mock=True,
        )


@dataclass
class ApplicationServices:
    projects: ProjectService
    runs: RunService

    def list_projects(self):
        return self.projects.list_projects()

    def get_project(self, project_id: str):
        return self.projects.get_project(project_id)

    def list_questions(self, project_id: str):
        return self.projects.list_questions(project_id)

    def list_runs(self, project_id: str):
        return self.runs.list_runs(project_id)

    def get_run(self, run_id: str):
        return self.runs.get_run(run_id)

    def create_project(self, **kwargs):
        return self.projects.create_project(**kwargs)

    def create_question(self, **kwargs):
        return self.projects.create_question(**kwargs)

    def update_project(self, project_id: str, **kwargs):
        return self.projects.update_project(project_id, **kwargs)

    def update_question(self, **kwargs):
        return self.projects.update_question(**kwargs)

    def set_question_enabled(self, **kwargs):
        return self.projects.set_question_enabled(**kwargs)

    def create_run(self, **kwargs):
        return self.runs.create_run(**kwargs)


def build_services(factory: sessionmaker[Session], *, operator_id: str = "operator_local") -> ApplicationServices:
    projects = ProjectService(factory, operator_id=operator_id)
    return ApplicationServices(projects=projects, runs=RunService(factory))
