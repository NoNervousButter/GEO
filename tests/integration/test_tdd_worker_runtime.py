"""TDD checks for the public worker startup command."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from alembic import command
from alembic.config import Config

from app.application import build_services
from app.config import Settings
from app.persistence import create_engine_for, session_factory_for


ROOT = Path(__file__).resolve().parents[2]


class WorkerRuntimeStartupTests(unittest.TestCase):
    def test_normal_web_start_rejects_missing_runtime_without_creating_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="geo-web-runtime-") as temp:
            data_dir = Path(temp) / "application-data"
            database_path = data_dir / "geo.sqlite3"
            env = os.environ.copy()
            env.update(
                {
                    "GEO_DATA_DIR": str(data_dir),
                    "GEO_DATABASE_URL": f"sqlite:///{database_path.as_posix()}",
                    "GEO_SECRET_FILE": str(data_dir / "local-secret"),
                    "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
                }
            )

            result = subprocess.run(
                [sys.executable, "scripts/run_web.py"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("not initialized", result.stderr.lower())
            self.assertFalse(data_dir.exists())
            self.assertFalse(database_path.exists())

    def test_web_initialization_rejects_existing_unmarked_directory_without_claiming_it(self) -> None:
        with tempfile.TemporaryDirectory(prefix="geo-web-unmarked-") as temp:
            data_dir = Path(temp) / "application-data"
            data_dir.mkdir()
            sentinel = data_dir / "keep.txt"
            sentinel.write_text("existing user file", encoding="utf-8")
            marker = data_dir / ".geo-v0-data"
            env = os.environ.copy()
            env.update(
                {
                    "GEO_DATA_DIR": str(data_dir),
                    "GEO_DATABASE_URL": f"sqlite:///{(data_dir / 'geo.sqlite3').as_posix()}",
                    "GEO_SECRET_FILE": str(data_dir / "local-secret"),
                    "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
                }
            )

            result = subprocess.run(
                [sys.executable, "scripts/run_web.py", "--init-secret"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unmarked", result.stderr.lower())
            self.assertFalse(marker.exists())
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "existing user file")
            self.assertFalse((data_dir / "local-secret").exists())

    def test_uninitialized_data_dir_is_rejected_without_creating_runtime_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="geo-worker-runtime-") as temp:
            data_dir = Path(temp) / "application-data"
            database_path = data_dir / "geo.sqlite3"
            env = os.environ.copy()
            env.update(
                {
                    "GEO_DATA_DIR": str(data_dir),
                    "GEO_DATABASE_URL": f"sqlite:///{database_path.as_posix()}",
                    "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
                }
            )

            result = subprocess.run(
                [sys.executable, "-m", "scripts.run_worker", "--once"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=10,
            )

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("not initialized", result.stderr.lower())
            self.assertFalse(data_dir.exists())
            self.assertFalse(database_path.exists())

    def test_long_request_reaches_unknown_failure_before_adapter_finishes(self) -> None:
        with tempfile.TemporaryDirectory(prefix="geo-worker-deadline-") as temp:
            data_dir = Path(temp)
            database_path = data_dir / "geo.sqlite3"
            settings = Settings(
                database_url=f"sqlite:///{database_path.as_posix()}",
                data_dir=data_dir,
                secret_file=data_dir / "secret",
            )
            config = Config(str(ROOT / "alembic.ini"))
            config.set_main_option("sqlalchemy.url", settings.database_url)
            command.upgrade(config, "head")
            engine = create_engine_for(settings)
            try:
                services = build_services(session_factory_for(engine))
                project = services.create_project(
                    name="截止测试项目",
                    subject_type="teacher",
                    location="慈溪",
                    alias_status="none",
                )
                services.create_question(project_id=project.id, text="长请求问题")
                run = services.create_run(project_id=project.id, idempotency_key="deadline")

                env = os.environ.copy()
                env.update(
                    {
                        "GEO_DATA_DIR": str(data_dir),
                        "GEO_DATABASE_URL": settings.database_url,
                        "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
                    }
                )
                result = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "scripts.run_worker",
                        "--once",
                        "--mock-delay-seconds",
                        "0.2",
                        "--request-timeout-seconds",
                        "0.05",
                    ],
                    cwd=ROOT,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=5,
                )

                self.assertEqual(result.returncode, 0, result.stderr)
                completed = services.get_run(run.id)
                self.assertIsNotNone(completed)
                self.assertEqual(completed.status, "FAILED")
                self.assertEqual(completed.completed_count, 1)
                self.assertEqual(completed.items[0].status, "FAILED")
                self.assertIn("deadline", completed.items[0].reason.lower())
            finally:
                engine.dispose()

    def test_long_request_keeps_lease_alive_until_formal_completion(self) -> None:
        with tempfile.TemporaryDirectory(prefix="geo-worker-heartbeat-") as temp:
            data_dir = Path(temp)
            database_path = data_dir / "geo.sqlite3"
            settings = Settings(
                database_url=f"sqlite:///{database_path.as_posix()}",
                data_dir=data_dir,
                secret_file=data_dir / "secret",
            )
            config = Config(str(ROOT / "alembic.ini"))
            config.set_main_option("sqlalchemy.url", settings.database_url)
            command.upgrade(config, "head")
            engine = create_engine_for(settings)
            try:
                services = build_services(session_factory_for(engine))
                project = services.create_project(
                    name="心跳测试项目",
                    subject_type="teacher",
                    location="慈溪",
                    alias_status="none",
                )
                services.create_question(project_id=project.id, text="长请求心跳问题")
                run = services.create_run(project_id=project.id, idempotency_key="heartbeat")

                env = os.environ.copy()
                env.update(
                    {
                        "GEO_DATA_DIR": str(data_dir),
                        "GEO_DATABASE_URL": settings.database_url,
                        "GEO_WORKER_LEASE": "1",
                        "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
                    }
                )
                result = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "scripts.run_worker",
                        "--once",
                        "--mock-delay-seconds",
                        "1.4",
                        "--request-timeout-seconds",
                        "3",
                    ],
                    cwd=ROOT,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=6,
                )

                self.assertEqual(result.returncode, 0, result.stderr)
                completed = services.get_run(run.id)
                self.assertIsNotNone(completed)
                self.assertEqual(completed.status, "SUCCESS")
                self.assertEqual(completed.items[0].status, "CAPTURED_REVIEWABLE")
            finally:
                engine.dispose()

    def test_run_deadline_preserves_completed_evidence_and_aggregates_partial_success(self) -> None:
        with tempfile.TemporaryDirectory(prefix="geo-worker-run-deadline-") as temp:
            data_dir = Path(temp)
            database_path = data_dir / "geo.sqlite3"
            settings = Settings(
                database_url=f"sqlite:///{database_path.as_posix()}",
                data_dir=data_dir,
                secret_file=data_dir / "secret",
            )
            config = Config(str(ROOT / "alembic.ini"))
            config.set_main_option("sqlalchemy.url", settings.database_url)
            command.upgrade(config, "head")
            engine = create_engine_for(settings)
            try:
                services = build_services(session_factory_for(engine))
                project = services.create_project(
                    name="运行截止聚合项目",
                    subject_type="teacher",
                    location="慈溪",
                    alias_status="none",
                )
                first = services.create_question(project_id=project.id, text="先完成的问题")
                second = services.create_question(project_id=project.id, text="超过运行截止的问题")
                run = services.create_run(project_id=project.id, idempotency_key="run-deadline")

                env = os.environ.copy()
                env.update(
                    {
                        "GEO_DATA_DIR": str(data_dir),
                        "GEO_DATABASE_URL": settings.database_url,
                        "GEO_WORKER_LEASE": "2",
                        "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
                    }
                )
                result = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "scripts.run_worker",
                        "--once",
                        "--mock-delay-seconds",
                        "1.2",
                        "--mock-delay-question-id",
                        second.id,
                        "--request-timeout-seconds",
                        "3",
                        "--run-timeout-seconds",
                        "0.4",
                    ],
                    cwd=ROOT,
                    env=env,
                    capture_output=True,
                    text=True,
                    timeout=6,
                )

                self.assertEqual(result.returncode, 0, result.stderr)
                completed = services.get_run(run.id)
                self.assertIsNotNone(completed)
                self.assertEqual(completed.status, "PARTIAL_SUCCESS")
                self.assertEqual(completed.completed_count, 2)
                self.assertEqual([item.status for item in completed.items], [
                    "CAPTURED_REVIEWABLE",
                    "FAILED",
                ])
                self.assertTrue(completed.items[0].content)
                self.assertIn("deadline", completed.items[1].reason.lower())
                self.assertEqual(completed.items[0].question_text, "先完成的问题")
                self.assertEqual(completed.items[1].question_text, "超过运行截止的问题")
            finally:
                engine.dispose()


if __name__ == "__main__":
    unittest.main()
