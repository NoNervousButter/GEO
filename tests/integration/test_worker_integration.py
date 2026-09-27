from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import select

from app.adapters.acquisition import MockAdapter
from app.application import ProjectService, RunService
from app.config import Settings
from app.models import RequestAttempt, Run, RunItem
from app.persistence import create_engine_for, session_factory_for, read_session, write_session
from app.worker import Worker


class WorkerIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="geo-worker-")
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
        self.project = self.projects.create_project(name="worker test", alias_status="none")
        self.q1 = self.projects.create_question(project_id=self.project.id, text="问题一")
        self.q2 = self.projects.create_question(project_id=self.project.id, text="问题二")

    def test_mock_worker_writes_attempt_evidence_and_success(self) -> None:
        run = self.runs.create_run(project_id=self.project.id, idempotency_key="success")
        self.assertTrue(Worker(self.factory, MockAdapter()).run_once())
        view = self.runs.get_run(run.id)
        self.assertEqual(view.status, "SUCCESS")
        self.assertEqual(view.completed_count, 2)
        self.assertTrue(all(item.content for item in view.items))
        with read_session(self.factory) as session:
            self.assertEqual(len(session.scalars(select(RequestAttempt)).all()), 2)

    def test_unreviewable_and_failure_produce_partial_or_failed_terminal_state(self) -> None:
        run = self.runs.create_run(project_id=self.project.id, idempotency_key="mixed")
        outcomes = {self.q1.id: "unreviewable", self.q2.id: "failure"}
        self.assertTrue(Worker(self.factory, MockAdapter(outcomes=outcomes)).run_once())
        view = self.runs.get_run(run.id)
        self.assertEqual(view.status, "FAILED")
        self.assertEqual({item.status for item in view.items}, {"CAPTURED_UNREVIEWABLE", "FAILED"})
        self.assertTrue(any(item.reason for item in view.items))

    def test_expired_worker_marks_unknown_failed_and_pending_not_executed(self) -> None:
        run = self.runs.create_run(project_id=self.project.id, idempotency_key="recovery")
        with write_session(self.factory) as session:
            stored = session.get(Run, run.id)
            stored.status = "RUNNING"
            stored.started_at = "2026-09-26T00:00:00.000Z"
            stored.lease_token = "old-lease"
            stored.lease_expires_at = "2020-01-01T00:00:00.000Z"
            items = list(session.scalars(select(RunItem).where(RunItem.run_id == run.id).order_by(RunItem.ordinal)))
            items[0].collection_status = "RUNNING"
            items[0].attempt_count = 1
            session.add(RequestAttempt(
                id="attempt-old", run_item_id=items[0].id, attempt_no=1, status="STARTED",
                started_at="2026-09-26T00:00:00.000Z", finished_at=None, provider_request_id=None,
                error_category=None, error_code=None, error_message=None, response_metadata_json="{}",
                usage_json=None, observed_cost_micros=None,
            ))
        self.assertTrue(Worker(self.factory, MockAdapter()).run_once())
        view = self.runs.get_run(run.id)
        self.assertEqual(view.status, "FAILED")
        self.assertEqual([item.status for item in view.items], ["FAILED", "NOT_EXECUTED"])
        with read_session(self.factory) as session:
            self.assertEqual(session.get(RequestAttempt, "attempt-old").status, "ABANDONED")


if __name__ == "__main__":
    unittest.main()

