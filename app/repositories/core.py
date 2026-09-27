"""Small SQLAlchemy repositories used by the application services.

Repositories deliberately do not commit.  The application service owns the
transaction boundary so a project or a run is persisted as one aggregate
operation.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Entity,
    MonitorScopeVersion,
    Operator,
    Project,
    Question,
    QuestionVersion,
    Run,
    RunItem,
)


class ProjectRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, project_id: str) -> Project | None:
        return self.session.get(Project, project_id)

    def list(self) -> list[Project]:
        return list(self.session.scalars(select(Project).order_by(Project.created_at, Project.id)))

    def get_operator(self, operator_id: str) -> Operator | None:
        return self.session.get(Operator, operator_id)

    def get_entity(self, entity_id: str) -> Entity | None:
        return self.session.get(Entity, entity_id)

    def get_scope(self, project_id: str, scope_id: str | None = None) -> MonitorScopeVersion | None:
        if scope_id:
            return self.session.scalar(
                select(MonitorScopeVersion).where(
                    MonitorScopeVersion.project_id == project_id,
                    MonitorScopeVersion.id == scope_id,
                )
            )
        return self.session.scalar(
            select(MonitorScopeVersion)
            .where(MonitorScopeVersion.project_id == project_id)
            .order_by(MonitorScopeVersion.version_no.desc())
        )

    def list_questions(self, project_id: str, *, enabled_only: bool = False) -> list[Question]:
        query = select(Question).where(Question.project_id == project_id)
        if enabled_only:
            query = query.where(Question.enabled == 1)
        return list(self.session.scalars(query.order_by(Question.created_at, Question.id)))

    def latest_question_version(self, question_id: str) -> QuestionVersion | None:
        return self.session.scalar(
            select(QuestionVersion)
            .where(QuestionVersion.question_id == question_id)
            .order_by(QuestionVersion.version_no.desc())
        )


class RunRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, run_id: str) -> Run | None:
        return self.session.get(Run, run_id)

    def get_by_idempotency(self, project_id: str, idempotency_key: str) -> Run | None:
        return self.session.scalar(
            select(Run).where(
                Run.project_id == project_id,
                Run.idempotency_key == idempotency_key,
            )
        )

    def list_for_project(self, project_id: str) -> list[Run]:
        return list(
            self.session.scalars(
                select(Run)
                .where(Run.project_id == project_id)
                .order_by(Run.initiated_at.desc(), Run.id.desc())
            )
        )

    def items(self, run_id: str) -> list[RunItem]:
        return list(
            self.session.scalars(
                select(RunItem).where(RunItem.run_id == run_id).order_by(RunItem.ordinal)
            )
        )

