from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.application import ProjectService, RunService
from app.config import Settings
from app.models import Entity, EntityAlias, MonitorScopeVersion, Project, Run, RunItem
from app.persistence import create_engine_for, session_factory_for, read_session


class OrmApplicationIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="geo-orm-")
        self.addCleanup(self.temp_dir.cleanup)
        self.db_path = Path(self.temp_dir.name) / "v0.sqlite3"
        cfg = Config(str(Path(__file__).parents[2] / "alembic.ini"))
        cfg.set_main_option("sqlalchemy.url", "sqlite:///" + self.db_path.as_posix())
        command.upgrade(cfg, "head")
        self.engine = create_engine_for(Settings(database_url="sqlite:///" + self.db_path.as_posix()))
        self.addCleanup(self.engine.dispose)
        self.factory = session_factory_for(self.engine)
        self.projects = ProjectService(self.factory)
        self.runs = RunService(self.factory)

    def test_project_question_history_and_scope_version(self) -> None:
        project = self.projects.create_project(
            name="慈溪架子鼓教学",
            subject_type="teacher",
            location="浙江省宁波市慈溪市",
            alias_status="verified",
            alias_text="慈溪鼓老师",
            formal_identifier="teacher-local-1",
            institution_name="示例琴行",
        )
        question = self.projects.create_question(project_id=project.id, text="慈溪成人架子鼓课程推荐")
        updated = self.projects.update_question(project_id=project.id, question_id=question.id, text="慈溪少儿架子鼓老师推荐")
        self.assertEqual(updated.version, 2)
        disabled = self.projects.set_question_enabled(project_id=project.id, question_id=question.id, enabled=False)
        self.assertFalse(disabled.enabled)
        self.projects.update_project(project.id, location="慈溪市浒山街道")
        self.projects.update_project(project.id, name="展示项目名", subject_name="独立教师名", alias_status="verified", alias_text="新别名")
        self.projects.update_project(project.id, alias_status="verified", alias_text="新别名")
        with read_session(self.factory) as session:
            self.assertEqual(session.scalar(select(MonitorScopeVersion).where(MonitorScopeVersion.project_id == project.id).order_by(MonitorScopeVersion.version_no.desc())).version_no, 4)
            stored_project = session.get(Project, project.id)
            stored_entity = session.get(Entity, stored_project.service_entity_id)
            self.assertEqual(stored_project.name, "展示项目名")
            self.assertEqual(stored_entity.display_name, "独立教师名")
            aliases = list(session.scalars(select(EntityAlias).where(EntityAlias.project_id == project.id)))
            self.assertEqual(sum(alias.verification_status == "CONFIRMED" for alias in aliases), 1)
        self.assertEqual(self.projects.get_project(project.id).location, "慈溪市浒山街道")

    def test_run_requires_questions_and_is_idempotent_with_snapshot(self) -> None:
        project = self.projects.create_project(name="空项目", alias_status="none")
        with self.assertRaises(ValueError):
            self.runs.create_run(project_id=project.id, idempotency_key="empty")
        question = self.projects.create_question(project_id=project.id, text="本地架子鼓老师推荐")
        run = self.runs.create_run(project_id=project.id, idempotency_key="same-key")
        duplicate = self.runs.create_run(project_id=project.id, idempotency_key="same-key")
        self.assertEqual(duplicate.id, run.id)
        self.assertEqual(run.planned_count, 1)
        self.projects.update_question(project_id=project.id, question_id=question.id, text="后来修改的问题")
        with read_session(self.factory) as session:
            stored = session.get(Run, run.id)
            item = session.scalar(select(RunItem).where(RunItem.run_id == run.id))
            self.assertEqual(item.question_text_snapshot, "本地架子鼓老师推荐")
            with self.assertRaises(IntegrityError):
                stored.planned_question_count = 99
                session.flush()


if __name__ == "__main__":
    unittest.main()
