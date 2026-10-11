"""Independent acceptance checks at the confirmed worker and service seams."""

from __future__ import annotations

import os
import json
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import unittest
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.application import build_services
from app.config import Settings
from app.persistence import create_engine_for, session_factory_for
from app.web import AuthSettings, create_app


ROOT = Path(__file__).resolve().parents[2]


def _csrf(response) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
    if not match:
        raise AssertionError("CSRF token missing from rendered form")
    return match.group(1)


def _run_token(response) -> str:
    match = re.search(r'name="idempotency_key" value="([^"]+)"', response.text)
    if not match:
        raise AssertionError("run action token missing from rendered project page")
    return match.group(1)


class WorkerAcceptanceTests(unittest.TestCase):
    def _runtime(self, prefix: str) -> tuple[tempfile.TemporaryDirectory[str], Settings, object]:
        temp_dir = tempfile.TemporaryDirectory(prefix=prefix)
        self.addCleanup(temp_dir.cleanup)
        data_dir = Path(temp_dir.name)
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
        self.addCleanup(engine.dispose)
        return temp_dir, settings, build_services(session_factory_for(engine))

    @staticmethod
    def _run_worker(
        settings: Settings,
        *arguments: str,
        timeout: float = 8,
        environment: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.update(
            {
                "GEO_DATA_DIR": str(settings.data_dir),
                "GEO_DATABASE_URL": settings.database_url,
                "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
            }
        )
        if environment:
            env.update(environment)
        return subprocess.run(
            [sys.executable, "-m", "scripts.run_worker", "--once", *arguments],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )

    def test_request_deadline_closes_unknown_attempt_through_cli(self) -> None:
        _temp_dir, settings, services = self._runtime("geo-worker-qa-request-deadline-")
        project = services.create_project(
            name="请求截止验收项目",
            subject_type="teacher",
            location="慈溪",
            alias_status="none",
        )
        services.create_question(project_id=project.id, text="请求截止验收问题")
        run = services.create_run(project_id=project.id, idempotency_key="qa-request-deadline")

        result = self._run_worker(
            settings,
            "--mock-delay-seconds",
            "0.25",
            "--request-timeout-seconds",
            "0.05",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        completed = services.get_run(run.id)
        self.assertIsNotNone(completed)
        self.assertEqual(completed.status, "FAILED")
        self.assertEqual(completed.completed_count, 1)
        self.assertEqual(completed.items[0].status, "FAILED")
        self.assertIn("deadline", completed.items[0].reason.lower())

    def test_run_deadline_keeps_prior_evidence_and_reports_partial_success(self) -> None:
        _temp_dir, settings, services = self._runtime("geo-worker-qa-run-deadline-")
        project = services.create_project(
            name="整轮截止验收项目",
            subject_type="teacher",
            location="慈溪",
            alias_status="none",
        )
        services.create_question(project_id=project.id, text="先完成的验收问题")
        services.create_question(project_id=project.id, text="整轮截止的验收问题")
        services.create_question(project_id=project.id, text="未发出的验收问题")
        run = services.create_run(project_id=project.id, idempotency_key="qa-run-deadline")
        planned = services.get_run(run.id)
        self.assertIsNotNone(planned)
        self.assertEqual(len(planned.items), 3)
        slow_item = planned.items[1]

        result = self._run_worker(
            settings,
            "--mock-delay-seconds",
            "0.8",
            "--mock-delay-question-id",
            slow_item.question_id,
            "--request-timeout-seconds",
            "2",
            "--run-timeout-seconds",
            "0.25",
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        completed = services.get_run(run.id)
        self.assertIsNotNone(completed)
        self.assertEqual(completed.status, "PARTIAL_SUCCESS")
        self.assertEqual(completed.completed_count, 3)
        by_text = {item.question_text: item for item in completed.items}
        self.assertEqual(by_text["先完成的验收问题"].status, "CAPTURED_REVIEWABLE")
        self.assertTrue(by_text["先完成的验收问题"].content)
        self.assertEqual(by_text["整轮截止的验收问题"].status, "FAILED")
        self.assertIn("deadline", by_text["整轮截止的验收问题"].reason.lower())
        self.assertEqual(by_text["未发出的验收问题"].status, "NOT_EXECUTED")
        self.assertIn("not sent", by_text["未发出的验收问题"].reason.lower())

    def test_long_request_renews_lease_until_successful_completion(self) -> None:
        _temp_dir, settings, services = self._runtime("geo-worker-qa-heartbeat-")
        project = services.create_project(
            name="续租验收项目",
            subject_type="teacher",
            location="慈溪",
            alias_status="none",
        )
        services.create_question(project_id=project.id, text="长请求续租验收问题")
        run = services.create_run(project_id=project.id, idempotency_key="qa-heartbeat")

        result = self._run_worker(
            settings,
            "--mock-delay-seconds",
            "1.35",
            "--request-timeout-seconds",
            "3",
            environment={"GEO_WORKER_LEASE": "1"},
            timeout=6,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        completed = services.get_run(run.id)
        self.assertIsNotNone(completed)
        self.assertEqual(completed.status, "SUCCESS")
        self.assertEqual(completed.completed_count, 1)
        self.assertEqual(completed.items[0].status, "CAPTURED_REVIEWABLE")
        self.assertTrue(completed.items[0].content)

    def test_uninitialized_worker_rejects_without_creating_runtime_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="geo-worker-qa-uninitialized-") as temp:
            data_dir = Path(temp) / "application-data"
            database_path = data_dir / "geo.sqlite3"
            settings = Settings(
                database_url=f"sqlite:///{database_path.as_posix()}",
                data_dir=data_dir,
                secret_file=data_dir / "secret",
            )

            result = self._run_worker(settings, timeout=5)

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("not initialized", result.stderr.lower())
            self.assertFalse(data_dir.exists())
            self.assertFalse(database_path.exists())


class WebRuntimeAcceptanceTests(unittest.TestCase):
    @staticmethod
    def _settings(temp_root: str, *, host: str = "127.0.0.1") -> Settings:
        data_dir = Path(temp_root) / "application-data"
        database_path = data_dir / "geo.sqlite3"
        return Settings(
            database_url=f"sqlite:///{database_path.as_posix()}",
            data_dir=data_dir,
            secret_file=data_dir / "secret",
            bind_host=host,
            bind_port=WebRuntimeAcceptanceTests._free_port(),
        )

    @staticmethod
    def _free_port() -> int:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.bind(("127.0.0.1", 0))
            return int(sock.getsockname()[1])

    @staticmethod
    def _env(settings: Settings) -> dict[str, str]:
        env = os.environ.copy()
        env.update(
            {
                "GEO_DATA_DIR": str(settings.data_dir),
                "GEO_DATABASE_URL": settings.database_url,
                "GEO_SECRET_FILE": str(settings.secret_file),
                "GEO_BIND_HOST": settings.bind_host,
                "GEO_BIND_PORT": str(settings.bind_port),
                "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
            }
        )
        return env

    @classmethod
    def _run_web(cls, settings: Settings, *arguments: str, timeout: float = 10) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "scripts/run_web.py", *arguments],
            cwd=ROOT,
            env=cls._env(settings),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )

    @staticmethod
    def _wait_for_login(process: subprocess.Popen[str], settings: Settings) -> tuple[int, str]:
        url = f"http://127.0.0.1:{settings.bind_port}/login"
        deadline = time.monotonic() + 8
        last_error = ""
        while time.monotonic() < deadline:
            if process.poll() is not None:
                stdout, stderr = process.communicate()
                raise AssertionError(f"web exited before login page: {stderr or stdout}")
            try:
                with urllib.request.urlopen(url, timeout=0.5) as response:
                    return response.status, response.read().decode("utf-8")
            except (urllib.error.URLError, TimeoutError, ConnectionResetError) as exc:
                last_error = str(exc)
                time.sleep(0.05)
        raise AssertionError(f"login page did not become available: {last_error}")

    @staticmethod
    def _stop_web(process: subprocess.Popen[str]) -> tuple[str, str]:
        if process.poll() is None:
            process.terminate()
        try:
            return process.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            return process.communicate(timeout=5)

    def test_missing_data_dir_is_rejected_without_creating_runtime_files(self) -> None:
        with tempfile.TemporaryDirectory(prefix="geo-web-qa-missing-dir-") as temp:
            settings = self._settings(temp)
            result = self._run_web(settings)

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("not initialized", result.stderr.lower())
            self.assertFalse(settings.data_dir.exists())
            self.assertFalse((settings.data_dir / "geo.sqlite3").exists())

    def test_secret_only_initialization_rejects_missing_database_without_creating_empty_db(self) -> None:
        with tempfile.TemporaryDirectory(prefix="geo-web-qa-secret-only-") as temp:
            settings = self._settings(temp)
            initialized = self._run_web(settings, "--init-secret")
            self.assertEqual(initialized.returncode, 0, initialized.stderr)
            self.assertTrue(settings.data_dir.exists())
            self.assertTrue(settings.secret_file.is_file())
            self.assertFalse((settings.data_dir / "geo.sqlite3").exists())

            result = self._run_web(settings)

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("not initialized", result.stderr.lower())
            self.assertFalse((settings.data_dir / "geo.sqlite3").exists())

    def test_init_rejects_existing_unmarked_directory_without_taking_it_over(self) -> None:
        with tempfile.TemporaryDirectory(prefix="geo-web-qa-unmarked-dir-") as temp:
            settings = self._settings(temp)
            settings.data_dir.mkdir()
            sentinel = settings.data_dir / "keep.txt"
            sentinel.write_text("do not take over\n", encoding="utf-8")

            result = self._run_web(settings, "--init-secret")

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unmarked", result.stderr.lower())
            self.assertEqual(sentinel.read_text(encoding="utf-8"), "do not take over\n")
            self.assertFalse((settings.data_dir / ".geo-v0-data").exists())
            self.assertFalse(settings.secret_file.exists())
            self.assertFalse((settings.data_dir / "geo.sqlite3").exists())

    def test_explicit_initialization_allows_login_page_to_start(self) -> None:
        with tempfile.TemporaryDirectory(prefix="geo-web-qa-init-success-") as temp:
            settings = self._settings(temp)
            initialized = self._run_web(settings, "--init-secret", "--init-db")
            self.assertEqual(initialized.returncode, 0, initialized.stderr)
            self.assertTrue(settings.secret_file.is_file())
            self.assertTrue((settings.data_dir / "geo.sqlite3").is_file())

            process = subprocess.Popen(
                [sys.executable, "scripts/run_web.py"],
                cwd=ROOT,
                env=self._env(settings),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                status_code, body = self._wait_for_login(process, settings)
                self.assertEqual(status_code, 200)
                self.assertIn("登录", body)
            finally:
                self._stop_web(process)

    def test_non_loopback_bind_is_rejected_after_initialization(self) -> None:
        with tempfile.TemporaryDirectory(prefix="geo-web-qa-public-host-") as temp:
            loopback_settings = self._settings(temp)
            initialized = self._run_web(loopback_settings, "--init-secret", "--init-db")
            self.assertEqual(initialized.returncode, 0, initialized.stderr)
            public_settings = self._settings(temp, host="0.0.0.0")

            result = self._run_web(public_settings)

            self.assertNotEqual(result.returncode, 0)
            self.assertIn("loopback", result.stderr.lower())


class WebFunctionalAcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="geo-web-qa-functional-")
        self.addCleanup(self.temp_dir.cleanup)
        data_dir = Path(self.temp_dir.name)
        settings = Settings(
            database_url=f"sqlite:///{(data_dir / 'geo.sqlite3').as_posix()}",
            data_dir=data_dir,
            secret_file=data_dir / "secret",
        )
        self.settings = settings
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("sqlalchemy.url", settings.database_url)
        command.upgrade(config, "head")
        self.engine = create_engine_for(settings)
        self.addCleanup(self.engine.dispose)
        self.services = build_services(session_factory_for(self.engine))
        self.app = create_app(
            self.services,
            AuthSettings(verify_operator=lambda password: "operator_local" if password == "test-password" else None),
        )

    def _worker(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env.update(
            {
                "GEO_DATABASE_URL": self.settings.database_url,
                "GEO_DATA_DIR": str(self.settings.data_dir),
                "GEO_WORKER_LEASE": "5",
                "PYTHONPATH": str(ROOT) + os.pathsep + env.get("PYTHONPATH", ""),
            }
        )
        return subprocess.run(
            [sys.executable, "-m", "scripts.run_worker", "--once", *arguments],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
        )

    def test_complete_edit_form_clears_identity_relationship_and_alias_residue(self) -> None:
        with TestClient(self.app) as client:
            login = client.get("/login")
            accepted = client.post(
                "/login",
                data={"password": "test-password", "csrf_token": _csrf(login)},
                follow_redirects=False,
            )
            self.assertEqual(accepted.status_code, 303)
            dashboard = client.get("/")
            created = client.post(
                "/projects",
                data={
                    "name": "清空字段项目",
                    "subject_name": "张老师",
                    "subject_type": "teacher",
                    "formal_identifier": "teacher-before",
                    "location": "慈溪",
                    "alias_status": "verified",
                    "alias_text": "旧别名",
                    "organization_name": "旧琴行",
                    "institution_identifier": "org-before",
                    "relationship": "授课教师",
                    "csrf_token": _csrf(dashboard),
                },
                follow_redirects=False,
            )
            self.assertEqual(created.status_code, 303)
            project_id = self.services.list_projects()[0].id
            project_page = client.get(f"/projects/{project_id}")

            cleared = client.post(
                f"/projects/{project_id}",
                data={
                    "name": "清空字段项目",
                    "subject_name": "张老师",
                    "formal_identifier": "",
                    "location": "慈溪",
                    "organization_name": "",
                    "institution_identifier": "",
                    "relationship": "",
                    "alias_status": "none",
                    "alias_text": "旧别名",
                    "csrf_token": _csrf(project_page),
                },
                follow_redirects=False,
            )

            self.assertEqual(cleared.status_code, 303)
            current = self.services.get_project(project_id)
            self.assertIsNotNone(current)
            expected = {
                "formal_identifier": "",
                "organization_name": "",
                "institution_identifier": "",
                "relationship": "",
                "alias_status": "none",
                "alias_text": "",
            }
            for field, value in expected.items():
                with self.subTest(field=field):
                    self.assertEqual(getattr(current, field), value)

    def test_run_snapshots_keep_prior_identity_and_pending_relationship_status(self) -> None:
        project = self.services.create_project(
            name="独立快照项目",
            subject_type="teacher",
            subject_name="张老师",
            formal_identifier="teacher-v1",
            location="慈溪",
            alias_status="verified",
            alias_text="旧别名",
            institution_name="独立琴行",
            institution_identifier="org-v1",
            relationship="授课教师",
        )
        question = self.services.create_question(project_id=project.id, text="慈溪架子鼓老师推荐")
        run_v1 = self.services.create_run(project_id=project.id, idempotency_key="qa-snapshot-v1")
        self.assertEqual(self._worker().returncode, 0)

        self.services.update_project(project.id, formal_identifier="teacher-v2")
        run_v2 = self.services.create_run(project_id=project.id, idempotency_key="qa-snapshot-v2")
        self.assertEqual(self._worker().returncode, 0)

        self.services.update_project(project.id, alias_status="verified", alias_text="新别名")
        run_v3 = self.services.create_run(project_id=project.id, idempotency_key="qa-snapshot-v3")
        self.assertEqual(self._worker().returncode, 0)

        detail_v1 = self.services.get_run(run_v1.id)
        detail_v2 = self.services.get_run(run_v2.id)
        detail_v3 = self.services.get_run(run_v3.id)
        self.assertEqual(detail_v1.snapshot["service_entity"]["formal_identifier"], "teacher-v1")
        self.assertEqual(detail_v1.snapshot["service_entity"]["institution"]["formal_identifier"], "org-v1")
        self.assertEqual(detail_v1.snapshot["service_entity"]["relationship"]["verification_status"], "PENDING")
        self.assertEqual(detail_v1.snapshot["project"]["aliases"], ["旧别名"])
        self.assertEqual(detail_v2.snapshot["service_entity"]["formal_identifier"], "teacher-v2")
        self.assertEqual(detail_v2.snapshot["project"]["aliases"], ["旧别名"])
        self.assertEqual(detail_v2.snapshot["scope"]["other_settings"]["active_alias"], "旧别名")
        self.assertEqual(detail_v3.snapshot["service_entity"]["formal_identifier"], "teacher-v2")
        self.assertEqual(detail_v3.snapshot["project"]["aliases"], ["新别名"])
        self.assertEqual(detail_v3.snapshot["scope"]["other_settings"]["active_alias"], "新别名")
        self.assertEqual(detail_v1.items[0].question_id, question.id)

        with TestClient(self.app) as client:
            login = client.get("/login")
            client.post("/login", data={"password": "test-password", "csrf_token": _csrf(login)})
            project_page = client.get(f"/projects/{project.id}")
            self.assertIn("待核对", project_page.text)
            run_page = client.get(f"/runs/{run_v1.id}")
            self.assertIn("teacher-v1", run_page.text)
            self.assertIn("旧别名", run_page.text)
            self.assertIn("PENDING", run_page.text)

    def test_hidden_action_token_repeats_one_run_and_new_page_starts_next_run(self) -> None:
        project = self.services.create_project(
            name="动作令牌验收项目",
            subject_type="teacher",
            subject_name="张老师",
            location="慈溪",
            alias_status="none",
        )
        self.services.create_question(project_id=project.id, text="动作令牌验收问题")
        with TestClient(self.app) as client:
            login = client.get("/login")
            client.post(
                "/login",
                data={"password": "test-password", "csrf_token": _csrf(login)},
                follow_redirects=False,
            )
            project_page = client.get(f"/projects/{project.id}")
            token_one = _run_token(project_page)
            self.assertNotIn('type="text" name="idempotency_key"', project_page.text)

            first = client.post(
                f"/projects/{project.id}/runs",
                data={"idempotency_key": token_one, "csrf_token": _csrf(project_page)},
                follow_redirects=False,
            )
            duplicate = client.post(
                f"/projects/{project.id}/runs",
                data={"idempotency_key": token_one, "csrf_token": _csrf(project_page)},
                follow_redirects=False,
            )
            self.assertEqual(first.status_code, 303)
            self.assertEqual(first.headers["location"], duplicate.headers["location"])

            self.assertEqual(self._worker().returncode, 0)
            new_page = client.get(f"/projects/{project.id}")
            token_two = _run_token(new_page)
            self.assertNotEqual(token_one, token_two)
            second = client.post(
                f"/projects/{project.id}/runs",
                data={"idempotency_key": token_two, "csrf_token": _csrf(new_page)},
                follow_redirects=False,
            )
            self.assertEqual(second.status_code, 303)
            self.assertNotEqual(first.headers["location"], second.headers["location"])


class WebBrowserAcceptanceTests(unittest.TestCase):
    _CDP_EVAL = r'''
const ws = new WebSocket(process.argv[1]);
const expression = process.argv[2];
let settled = false;
function finish(value, code = 0) {
  if (settled) return;
  settled = true;
  process.stdout.write(JSON.stringify(value === undefined ? null : value));
  ws.close();
  process.exit(code);
}
ws.onerror = () => finish({error: "websocket error"}, 1);
ws.onmessage = (event) => {
  const message = JSON.parse(event.data);
  if (message.id !== 1) return;
  if (message.error) finish({error: message.error}, 1);
  if (message.result?.exceptionDetails) finish({error: message.result.exceptionDetails.text}, 1);
  else finish(message.result?.result?.value);
};
ws.onopen = () => ws.send(JSON.stringify({
  id: 1,
  method: "Runtime.evaluate",
  params: {expression, returnByValue: true, awaitPromise: true}
}));
'''

    @staticmethod
    def _chrome_path() -> str:
        path = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
        if not path.is_file():
            raise unittest.SkipTest("Chrome executable is unavailable")
        return str(path)

    @staticmethod
    def _browser_page(cdp_port: int) -> dict[str, object] | None:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{cdp_port}/json/list", timeout=0.5) as response:
                pages = json.loads(response.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, ConnectionResetError):
            return None
        return next((page for page in pages if page.get("type") == "page"), None)

    @classmethod
    def _cdp_eval(cls, cdp_port: int, expression: str) -> object:
        page = cls._browser_page(cdp_port)
        if not page or not page.get("webSocketDebuggerUrl"):
            raise AssertionError("headless Chrome page is unavailable")
        node = shutil.which("node")
        if node is None:
            raise unittest.SkipTest("Node executable is unavailable for Chrome DevTools control")
        result = subprocess.run(
            [node, "-e", cls._CDP_EVAL, str(page["webSocketDebuggerUrl"]), expression],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
        )
        if result.returncode != 0:
            raise AssertionError(result.stderr or result.stdout)
        return json.loads(result.stdout or "null")

    @classmethod
    def _wait_browser_page(cls, cdp_port: int, *, timeout: float = 8) -> dict[str, object]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            page = cls._browser_page(cdp_port)
            if page and page.get("webSocketDebuggerUrl"):
                return page
            time.sleep(0.05)
        raise AssertionError("headless Chrome DevTools page did not become available")

    def test_real_browser_polling_replaces_active_status_and_stops_at_terminal_state(self) -> None:
        chrome = self._chrome_path()
        with tempfile.TemporaryDirectory(prefix="geo-web-qa-browser-") as temp:
            settings = WebRuntimeAcceptanceTests._settings(temp)
            initialized = WebRuntimeAcceptanceTests._run_web(settings, "--init-secret", "--init-db")
            self.assertEqual(initialized.returncode, 0, initialized.stderr)
            password = settings.secret_file.read_text(encoding="utf-8").strip()

            data_dir = settings.data_dir
            engine = create_engine_for(settings)
            try:
                services = build_services(session_factory_for(engine))
                project = services.create_project(
                    name="浏览器轮询验收项目",
                    subject_type="teacher",
                    subject_name="张老师",
                    location="慈溪",
                    alias_status="none",
                )
                services.create_question(project_id=project.id, text="浏览器轮询验收问题")
                run = services.create_run(project_id=project.id, idempotency_key="qa-browser-polling")

                web = subprocess.Popen(
                    [sys.executable, "scripts/run_web.py"],
                    cwd=ROOT,
                    env=WebRuntimeAcceptanceTests._env(settings),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    text=True,
                )
                browser = None
                try:
                    WebRuntimeAcceptanceTests._wait_for_login(web, settings)
                    cdp_port = WebRuntimeAcceptanceTests._free_port()
                    browser = subprocess.Popen(
                        [
                            chrome,
                            "--headless=new",
                            "--disable-gpu",
                            "--no-first-run",
                            "--no-default-browser-check",
                            f"--remote-debugging-port={cdp_port}",
                            f"--user-data-dir={data_dir / 'chrome-profile'}",
                            f"http://127.0.0.1:{settings.bind_port}/login",
                        ],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        text=True,
                    )
                    self._wait_browser_page(cdp_port)
                    csrf = self._cdp_eval(
                        cdp_port,
                        "document.querySelector('input[name=csrf_token]').value",
                    )
                    self.assertTrue(csrf)
                    login_expression = (
                        "(() => { const form = document.querySelector('form[action=\\\"/login\\\"]'); "
                        f"form.querySelector('[name=password]').value = {json.dumps(password)}; "
                        "form.querySelector('[name=csrf_token]').value = "
                        f"{json.dumps(csrf)}; "
                        "form.submit(); return true; })()"
                    )
                    self._cdp_eval(
                        cdp_port,
                        login_expression,
                    )
                    deadline = time.monotonic() + 8
                    while time.monotonic() < deadline:
                        location = self._cdp_eval(cdp_port, "location.pathname")
                        if location == "/":
                            break
                        time.sleep(0.1)
                    else:
                        self.fail("browser login did not redirect to dashboard")

                    self._cdp_eval(cdp_port, f"location.href = '/runs/{run.id}'; true")
                    deadline = time.monotonic() + 8
                    while time.monotonic() < deadline:
                        location = self._cdp_eval(cdp_port, "location.pathname")
                        if location == f"/runs/{run.id}":
                            break
                        time.sleep(0.1)
                    else:
                        self.fail("browser did not open run detail page")
                    initial = self._cdp_eval(
                        cdp_port,
                        "(() => { const e = document.querySelector('#run-status'); "
                        "return {status: e?.innerText || '', hx: e?.getAttribute('hx-get')}; })()",
                    )
                    if initial is None:
                        page_debug = self._cdp_eval(
                            cdp_port,
                            "({href: location.href, body: document.body?.innerText || ''})",
                        )
                        self.fail(f"browser returned no run status object: {page_debug}")
                    self.assertEqual(initial["hx"], f"/runs/{run.id}/status")

                    worker_env = os.environ.copy()
                    worker_env.update(
                        {
                            "GEO_DATABASE_URL": settings.database_url,
                            "GEO_DATA_DIR": str(settings.data_dir),
                            "GEO_WORKER_LEASE": "5",
                            "PYTHONPATH": str(ROOT) + os.pathsep + worker_env.get("PYTHONPATH", ""),
                        }
                    )
                    worker = subprocess.run(
                        [sys.executable, "-m", "scripts.run_worker", "--once"],
                        cwd=ROOT,
                        env=worker_env,
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=20,
                    )
                    self.assertEqual(worker.returncode, 0, worker.stderr)

                    final = None
                    deadline = time.monotonic() + 8
                    while time.monotonic() < deadline:
                        final = self._cdp_eval(
                            cdp_port,
                            "(() => { const e = document.querySelector('#run-status'); "
                            "return {status: e?.innerText || '', hx: e?.getAttribute('hx-get')}; })()",
                        )
                        if final["hx"] is None and "SUCCESS" in final["status"]:
                            break
                        time.sleep(0.1)
                    self.assertIsNotNone(final)
                    self.assertIsNone(final["hx"])
                    self.assertIn("SUCCESS", final["status"])
                    count_expression = (
                        "performance.getEntriesByType('resource').filter(e => "
                        f"new URL(e.name).pathname === '/runs/{run.id}/status').length"
                    )
                    count_before_wait = self._cdp_eval(cdp_port, count_expression)
                    time.sleep(4.2)
                    count_after_wait = self._cdp_eval(cdp_port, count_expression)
                    self.assertEqual(count_after_wait, count_before_wait)
                finally:
                    if browser is not None:
                        browser.terminate()
                        try:
                            browser.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            browser.kill()
                            browser.wait(timeout=5)
                    if web.poll() is None:
                        web.terminate()
                    try:
                        web.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        web.kill()
                        web.wait(timeout=5)
            finally:
                engine.dispose()


if __name__ == "__main__":
    unittest.main()
