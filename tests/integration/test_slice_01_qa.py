"""Independent QA for the first formal SQLAlchemy/Alembic/Web slice.

The tests intentionally use the formal persistence and application-service
boundaries.  They do not import or call the legacy ``app.model`` helpers.
Worker process coverage is added once the worker launch contract is frozen.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from html.parser import HTMLParser
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select

from app.application import build_services
from app.config import Settings
from app.models import EvidenceArtifact, RequestAttempt, Run, RunItem
from app.persistence import create_engine_for, read_session, session_factory_for, write_session
from app.worker import StaleLeaseError, Worker
from app.adapters.acquisition import MockAdapter
from app.web import AuthSettings, create_app


ROOT = Path(__file__).resolve().parents[2]


class _RenderedProjectCard(HTMLParser):
    """Observe rendered card text and executable markup at the HTML boundary."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.project_names: list[str] = []
        self._in_project_name = False
        self.project_name_executable_tags: list[str] = []
        self.project_name_executable_attributes: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if self._in_project_name:
            if tag.lower() in {"script", "iframe", "object", "embed"}:
                self.project_name_executable_tags.append(tag.lower())
            self.project_name_executable_attributes.extend(
                name
                for name, value in attrs
                if name.lower().startswith("on")
                or (value and value.lower().lstrip().startswith("javascript:"))
            )
        if tag.lower() == "h3":
            self._in_project_name = True

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "h3":
            self._in_project_name = False

    def handle_data(self, data: str) -> None:
        if self._in_project_name:
            self.project_names.append(data)


class Slice01FormalBoundaryTests(unittest.TestCase):
    """Each test starts from an empty migrated database."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="geo-slice-01-qa-")
        self.addCleanup(self.temp_dir.cleanup)
        self.db_path = Path(self.temp_dir.name) / "slice.sqlite3"
        self.settings = Settings(
            database_url=f"sqlite:///{self.db_path.as_posix()}",
            data_dir=Path(self.temp_dir.name),
            secret_file=Path(self.temp_dir.name) / "secret",
        )
        self.engine = create_engine_for(self.settings)
        self.addCleanup(self.engine.dispose)
        self._upgrade_empty_database()
        self.factory = session_factory_for(self.engine)
        self.services = build_services(self.factory)

    def _upgrade_empty_database(self) -> None:
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("sqlalchemy.url", self.settings.database_url)
        command.upgrade(config, "head")

    def _project_with_question(self, *, alias_status: str = "none"):
        project = self.services.create_project(
            name="慈溪架子鼓教学",
            subject_type="teacher",
            location="浙江省宁波市慈溪市",
            alias_status=alias_status,
        )
        question = self.services.create_question(
            project_id=project.id,
            text="慈溪架子鼓老师推荐",
        )
        return project, question

    @staticmethod
    def _csrf(response) -> str:
        match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
        if not match:
            raise AssertionError("CSRF token missing from rendered form")
        return match.group(1)

    def _worker_env(self, *, lease_seconds: int = 1) -> dict[str, str]:
        env = os.environ.copy()
        env["GEO_DATABASE_URL"] = self.settings.database_url
        env["GEO_DATA_DIR"] = str(self.settings.data_dir)
        env["GEO_WORKER_LEASE"] = str(lease_seconds)
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        return env

    def _custom_worker_code(
        self,
        *,
        outcomes: dict[str, str] | None = None,
        delay_seconds: float = 0.0,
        lease_seconds: int = 1,
    ) -> str:
        outcomes_literal = json.dumps(outcomes or {}, ensure_ascii=False)
        return f"""
from app.config import Settings
from app.persistence import create_engine_for, session_factory_for
from app.adapters.acquisition import MockAdapter
from app.worker import Worker
settings = Settings.from_env()
engine = create_engine_for(settings)
try:
    Worker(
        session_factory_for(engine),
        MockAdapter(outcomes={outcomes_literal}, delay_seconds={delay_seconds!r}),
        lease_seconds={lease_seconds},
    ).run_once()
finally:
    engine.dispose()
"""

    def _run_worker_process(self, *, code: str | None = None, once: bool = True) -> subprocess.CompletedProcess[str]:
        command = [sys.executable]
        if code is None:
            command.extend(["-m", "scripts.run_worker"])
            if once:
                command.append("--once")
        else:
            command.extend(["-c", code])
        return subprocess.run(
            command,
            cwd=ROOT,
            env=self._worker_env(),
            capture_output=True,
            text=True,
            timeout=20,
        )

    @staticmethod
    def _close_process(process: subprocess.Popen[str]) -> None:
        if process.poll() is None:
            process.kill()
        try:
            process.wait(timeout=5)
        finally:
            for stream in (process.stdout, process.stderr):
                if stream is not None:
                    stream.close()

    def test_empty_alembic_database_and_formal_service_create_snapshot(self) -> None:
        tables = set(inspect(self.engine).get_table_names())
        self.assertIn("alembic_version", tables)
        self.assertIn("runs", tables)
        self.assertIn("run_items", tables)
        self.assertIn("evidence_artifacts", tables)

        project, question = self._project_with_question()
        run = self.services.create_run(project_id=project.id, idempotency_key="slice-01-run")
        self.assertTrue(run.id.startswith("run_"))
        self.assertEqual(run.status, "QUEUED")
        self.assertEqual(run.planned_count, 1)

        with read_session(self.factory) as session:
            stored_run = session.get(Run, run.id)
            self.assertIsNotNone(stored_run)
            self.assertEqual(stored_run.project_id, project.id)
            self.assertEqual(stored_run.scope_snapshot_json.find("mock-local") >= 0, True)
            items = list(session.scalars(select(RunItem).where(RunItem.run_id == run.id)))
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].question_id, question.id)
            self.assertEqual(items[0].question_text_snapshot, question.text)

    def test_run_requires_confirmed_project_configuration_and_enabled_question(self) -> None:
        pending_project = self.services.create_project(
            name="待核对项目",
            subject_type="teacher",
            location="慈溪",
            alias_status="unverified",
        )
        with self.assertRaises(ValueError):
            self.services.create_run(project_id=pending_project.id, idempotency_key="pending-config")

        confirmed_project = self.services.create_project(
            name="无别名项目",
            subject_type="teacher",
            location="慈溪",
            alias_status="none",
        )
        with self.assertRaises(ValueError):
            self.services.create_run(project_id=confirmed_project.id, idempotency_key="no-question")

        self.services.create_question(project_id=confirmed_project.id, text="成人架子鼓课程")
        run = self.services.create_run(project_id=confirmed_project.id, idempotency_key="ready")
        self.assertEqual(run.planned_count, 1)

    def test_same_idempotency_key_concurrent_formal_services_returns_one_run(self) -> None:
        project, _question = self._project_with_question()

        def submit() -> str:
            return self.services.create_run(
                project_id=project.id,
                idempotency_key="same-concurrent-action",
            ).id

        with ThreadPoolExecutor(max_workers=2) as executor:
            futures = [executor.submit(submit) for _ in range(2)]
            outcomes = [future.result() for future in futures]

        self.assertEqual(outcomes[0], outcomes[1])
        with read_session(self.factory) as session:
            self.assertEqual(
                session.scalar(
                    select(Run).where(
                        Run.project_id == project.id,
                        Run.idempotency_key == "same-concurrent-action",
                    )
                ).id,
                outcomes[0],
            )
            self.assertEqual(
                len(
                    list(
                        session.scalars(
                            select(Run).where(Run.project_id == project.id)
                        )
                    )
                ),
                1,
            )

    def test_web_uses_formal_services_and_rejects_bad_csrf(self) -> None:
        app = create_app(
            self.services,
            AuthSettings(
                verify_operator=lambda password: "operator_local" if password == "test-password" else None,
            ),
        )
        with TestClient(app) as client:
            login = client.get("/login")
            self.assertEqual(login.status_code, 200)
            self.assertEqual(
                client.post("/login", data={"password": "test-password"}).status_code,
                403,
            )
            accepted = client.post(
                "/login",
                data={"password": "test-password", "csrf_token": self._csrf(login)},
                follow_redirects=False,
            )
            self.assertEqual(accepted.status_code, 303)
            dashboard = client.get("/")
            self.assertEqual(dashboard.status_code, 200)

            malicious_name = '<script>alert("x")</script>'
            rejected = client.post(
                "/projects",
                data={"name": malicious_name, "subject_name": "教师", "csrf_token": "wrong"},
            )
            self.assertEqual(rejected.status_code, 403)
            self.assertEqual(self.services.list_projects(), [])

            created = client.post(
                "/projects",
                data={
                    "name": malicious_name,
                    "subject_name": "示例教师",
                    "subject_type": "teacher",
                    "location": "浙江省宁波市慈溪市",
                    "alias_status": "none",
                    "csrf_token": self._csrf(dashboard),
                },
                follow_redirects=False,
            )
            self.assertEqual(created.status_code, 303)
            page = client.get("/")
            rendered = _RenderedProjectCard()
            rendered.feed(page.text)
            self.assertEqual("".join(rendered.project_names), malicious_name)
            self.assertEqual(rendered.project_name_executable_tags, [])
            self.assertEqual(rendered.project_name_executable_attributes, [])

    def test_actual_worker_process_completes_formal_run(self) -> None:
        project, _question = self._project_with_question()
        run = self.services.create_run(project_id=project.id, idempotency_key="worker-success")
        result = self._run_worker_process()
        self.assertEqual(result.returncode, 0, result.stderr)
        completed = self.services.get_run(run.id)
        self.assertIsNotNone(completed)
        self.assertEqual(completed.status, "SUCCESS")
        self.assertEqual(completed.completed_count, completed.planned_count)
        self.assertEqual(len(completed.items), 1)
        self.assertEqual(completed.items[0].status, "CAPTURED_REVIEWABLE")
        with read_session(self.factory) as session:
            evidence = session.scalar(
                select(EvidenceArtifact)
                .join(RunItem, RunItem.id == EvidenceArtifact.run_item_id)
                .where(RunItem.run_id == run.id)
            )
            self.assertIsNotNone(evidence)
            self.assertEqual(
                evidence.content_sha256,
                hashlib.sha256(evidence.content_text.encode("utf-8")).hexdigest(),
            )

    def test_actual_worker_process_preserves_partial_failure(self) -> None:
        project, first_question = self._project_with_question()
        second_question = self.services.create_question(project_id=project.id, text="慈溪成人架子鼓课程")
        run = self.services.create_run(project_id=project.id, idempotency_key="worker-partial")
        result = self._run_worker_process(
            code=self._custom_worker_code(
                outcomes={first_question.id: "failure"},
                lease_seconds=1,
            )
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        completed = self.services.get_run(run.id)
        self.assertIsNotNone(completed)
        self.assertEqual(completed.status, "PARTIAL_SUCCESS")
        self.assertEqual(completed.planned_count, 2)
        self.assertEqual(completed.completed_count, 2)
        self.assertEqual(
            {item.status for item in completed.items},
            {"FAILED", "CAPTURED_REVIEWABLE"},
        )
        self.assertEqual(second_question.enabled, True)

    def test_worker_restart_closes_unknown_request_and_pending_item(self) -> None:
        project, first_question = self._project_with_question()
        self.services.create_question(project_id=project.id, text="慈溪成人架子鼓课程")
        run = self.services.create_run(project_id=project.id, idempotency_key="worker-restart")
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                self._custom_worker_code(delay_seconds=10.0, lease_seconds=1),
            ],
            cwd=ROOT,
            env=self._worker_env(lease_seconds=1),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(self._close_process, process)
        deadline = time.monotonic() + 8
        running_item = None
        while time.monotonic() < deadline:
            with read_session(self.factory) as session:
                running_item = session.scalar(
                    select(RunItem).where(
                        RunItem.run_id == run.id,
                        RunItem.collection_status == "RUNNING",
                    )
                )
                if running_item is not None:
                    attempt = session.scalar(
                        select(RequestAttempt).where(
                            RequestAttempt.run_item_id == running_item.id,
                            RequestAttempt.status == "STARTED",
                        )
                    )
                    if attempt is not None:
                        break
            time.sleep(0.05)
        self.assertIsNotNone(running_item, "worker did not persist an in-flight item")
        self._close_process(process)
        time.sleep(1.2)

        recovered = self._run_worker_process()
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        with read_session(self.factory) as session:
            items = list(
                session.scalars(
                    select(RunItem).where(RunItem.run_id == run.id).order_by(RunItem.ordinal)
                )
            )
            attempts = list(
                session.scalars(
                    select(RequestAttempt).where(RequestAttempt.run_item_id == items[0].id)
                )
            )
            stored_run = session.get(Run, run.id)
        self.assertEqual([item.collection_status for item in items], ["FAILED", "NOT_EXECUTED"])
        self.assertEqual(attempts[0].status, "ABANDONED")
        self.assertEqual(stored_run.status, "FAILED")
        self.assertEqual(first_question.id, items[0].question_id)

    def test_expired_lease_cannot_claim_or_write_with_old_token(self) -> None:
        project, _question = self._project_with_question()
        run = self.services.create_run(project_id=project.id, idempotency_key="expired-lease")
        worker = Worker(self.factory, MockAdapter(), lease_seconds=1)
        claimed = worker._claim_run()
        self.assertIsNotNone(claimed)
        run_id, lease_token = claimed
        self.assertEqual(run_id, run.id)
        with write_session(self.factory) as session:
            stored = session.get(Run, run.id)
            stored.lease_expires_at = "2000-01-01T00:00:00.000Z"
        with self.assertRaises(StaleLeaseError):
            worker._claim_item(run.id, lease_token)


if __name__ == "__main__":
    unittest.main(verbosity=2)
