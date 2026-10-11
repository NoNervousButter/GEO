"""TDD vertical slices for the first user-observable Web behaviors."""

from __future__ import annotations

import re
import os
import base64
import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.application.services import build_services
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


class TddSlice01WebTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="geo-tdd-slice01-")
        self.addCleanup(self.temp_dir.cleanup)
        database_path = Path(self.temp_dir.name) / "slice.sqlite3"
        self.settings = Settings(
            database_url=f"sqlite:///{database_path.as_posix()}",
            data_dir=Path(self.temp_dir.name),
            secret_file=Path(self.temp_dir.name) / "secret",
        )
        self.engine = create_engine_for(self.settings)
        self.addCleanup(self.engine.dispose)
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("sqlalchemy.url", self.settings.database_url)
        command.upgrade(config, "head")
        self.services = build_services(session_factory_for(self.engine))
        self.app = create_app(
            self.services,
            AuthSettings(verify_operator=lambda password: "operator_local" if password == "test-password" else None),
        )

    def test_authenticated_operator_can_view_project_subject_and_relationship(self) -> None:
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
                    "name": "慈溪架子鼓教学",
                    "subject_name": "张老师",
                    "subject_type": "teacher",
                    "location": "浙江省宁波市慈溪市",
                    "alias_status": "none",
                    "organization_name": "慈溪鼓房",
                    "relationship": "授课教师",
                    "csrf_token": _csrf(dashboard),
                },
                follow_redirects=False,
            )
            self.assertEqual(created.status_code, 303)

            page = client.get("/")
            self.assertIn("张老师", page.text)
            self.assertIn("慈溪鼓房", page.text)
            self.assertIn("授课教师", page.text)

    def test_project_edit_updates_independent_fields_and_preserves_alias_history(self) -> None:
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
                    "name": "初始项目",
                    "subject_name": "张老师",
                    "subject_type": "teacher",
                    "formal_identifier": "teacher-original",
                    "location": "慈溪",
                    "alias_status": "verified",
                    "alias_text": "鼓手张老师",
                    "organization_name": "初始琴行",
                    "institution_identifier": "org-original",
                    "relationship": "授课教师",
                    "csrf_token": _csrf(dashboard),
                },
                follow_redirects=False,
            )
            self.assertEqual(created.status_code, 303)
            project_id = self.services.list_projects()[0].id

            project_page = client.get(f"/projects/{project_id}")
            edited_name = client.post(
                f"/projects/{project_id}",
                data={"name": "更新后的项目", "csrf_token": _csrf(project_page)},
                follow_redirects=False,
            )
            self.assertEqual(edited_name.status_code, 303)
            edited_teacher = client.post(
                f"/projects/{project_id}",
                data={"formal_identifier": "teacher-updated", "csrf_token": _csrf(project_page)},
                follow_redirects=False,
            )
            self.assertEqual(edited_teacher.status_code, 303)
            edited_relationship = client.post(
                f"/projects/{project_id}",
                data={
                    "organization_name": "更新后的琴行",
                    "institution_identifier": "org-updated",
                    "relationship": "签约教师",
                    "csrf_token": _csrf(project_page),
                },
                follow_redirects=False,
            )
            self.assertEqual(edited_relationship.status_code, 303)

            revoked = client.post(
                f"/projects/{project_id}",
                data={"alias_status": "none", "csrf_token": _csrf(project_page)},
                follow_redirects=False,
            )
            self.assertEqual(revoked.status_code, 303)
            cleared = self.services.get_project(project_id)
            self.assertEqual(cleared.alias_status, "none")
            self.assertEqual(cleared.alias_text, "")
            duplicate = client.post(
                f"/projects/{project_id}",
                data={
                    "alias_status": "verified",
                    "alias_text": "鼓手张老师",
                    "csrf_token": _csrf(project_page),
                },
                follow_redirects=False,
            )
            self.assertEqual(duplicate.status_code, 303)

            current = self.services.get_project(project_id)
            self.assertEqual(current.name, "更新后的项目")
            self.assertEqual(current.formal_identifier, "teacher-updated")
            self.assertEqual(current.organization_name, "更新后的琴行")
            self.assertEqual(current.institution_identifier, "org-updated")
            self.assertEqual(current.relationship, "签约教师")
            self.assertEqual(current.alias_text, "鼓手张老师")

            project_page = client.get(f"/projects/{project_id}")
            self.assertIn("teacher-updated", project_page.text)
            self.assertIn("org-updated", project_page.text)

    def test_complete_project_form_clears_identifiers_and_ignores_alias_text_when_none(self) -> None:
        with TestClient(self.app) as client:
            login = client.get("/login")
            client.post("/login", data={"password": "test-password", "csrf_token": _csrf(login)})
            dashboard = client.get("/")
            client.post(
                "/projects",
                data={
                    "name": "清空字段项目",
                    "subject_name": "张老师",
                    "subject_type": "teacher",
                    "formal_identifier": "teacher-before-clear",
                    "location": "慈溪",
                    "alias_status": "verified",
                    "alias_text": "旧别名",
                    "organization_name": "清空字段琴行",
                    "institution_identifier": "org-before-clear",
                    "relationship": "授课教师",
                    "csrf_token": _csrf(dashboard),
                },
                follow_redirects=False,
            )
            project_id = self.services.list_projects()[0].id
            question = self.services.create_question(project_id=project_id, text="清空关系前的问题")
            run_before_clear = self.services.create_run(project_id=project_id, idempotency_key="before-clear")
            worker_env = os.environ.copy()
            worker_env.update(
                {
                    "GEO_DATABASE_URL": self.settings.database_url,
                    "GEO_DATA_DIR": str(self.settings.data_dir),
                    "GEO_WORKER_LEASE": "5",
                    "PYTHONPATH": str(ROOT) + os.pathsep + worker_env.get("PYTHONPATH", ""),
                }
            )
            completed = subprocess.run(
                [sys.executable, "-m", "scripts.run_worker", "--once"],
                cwd=ROOT,
                env=worker_env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            project_page = client.get(f"/projects/{project_id}")
            updated = client.post(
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
            self.assertEqual(updated.status_code, 303)
            current = self.services.get_project(project_id)
            self.assertEqual(current.formal_identifier, "")
            self.assertEqual(current.organization_name, "")
            self.assertEqual(current.institution_identifier, "")
            self.assertEqual(current.relationship, "")
            self.assertEqual(current.alias_status, "none")
            self.assertEqual(current.alias_text, "")
            previous = self.services.get_run(run_before_clear.id)
            self.assertEqual(previous.items[0].question_id, question.id)
            self.assertEqual(previous.snapshot["service_entity"]["institution"]["display_name"], "清空字段琴行")
            self.assertEqual(previous.snapshot["service_entity"]["relationship"]["type"], "授课教师")

    def test_run_detail_exposes_immutable_snapshots_question_version_collection_time_and_error_code(self) -> None:
        project = self.services.create_project(
            name="快照项目",
            subject_type="teacher",
            subject_name="张老师",
            formal_identifier="teacher-v1",
            location="慈溪",
            alias_status="none",
            institution_name="快照琴行",
            institution_identifier="org-v1",
            relationship="授课教师",
        )
        question = self.services.create_question(
            project_id=project.id,
            text="慈溪架子鼓老师推荐 <script>alert(1)</script>",
        )
        run = self.services.create_run(project_id=project.id, idempotency_key="snapshot-run")
        self.services.update_project(project.id, name="编辑后的项目", formal_identifier="teacher-v2")
        self.services.update_question(
            project_id=project.id,
            question_id=question.id,
            text="编辑后的慈溪架子鼓老师推荐",
        )
        with TestClient(self.app) as client:
            login = client.get("/login")
            client.post("/login", data={"password": "test-password", "csrf_token": _csrf(login)})
            active_page = client.get(f"/runs/{run.id}")
            self.assertIn("hx-get", active_page.text)
            active_status = client.get(f"/runs/{run.id}/status")
            self.assertIn('id="run-status"', active_status.text)
            self.assertIn("hx-get", active_status.text)
        worker_env = os.environ.copy()
        worker_env.update(
            {
                "GEO_DATABASE_URL": self.settings.database_url,
                "GEO_DATA_DIR": str(self.settings.data_dir),
                "GEO_WORKER_LEASE": "5",
                "PYTHONPATH": str(ROOT) + os.pathsep + worker_env.get("PYTHONPATH", ""),
            }
        )
        completed = subprocess.run(
            [sys.executable, "-m", "scripts.run_worker", "--once"],
            cwd=ROOT,
            env=worker_env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)

        detail = self.services.get_run(run.id)
        self.assertIsNotNone(detail)
        self.assertEqual(detail.snapshot["project"]["name"], "快照项目")
        self.assertEqual(detail.snapshot["service_entity"]["display_name"], "张老师")
        self.assertEqual(detail.snapshot["scope"]["version_no"], 1)
        self.assertEqual(detail.items[0].question_version, 1)
        self.assertEqual(detail.items[0].question_text, "慈溪架子鼓老师推荐 <script>alert(1)</script>")
        self.assertTrue(detail.items[0].collected_at)

        failed_run = self.services.create_run(project_id=project.id, idempotency_key="error-code-run")
        timed_out = subprocess.run(
            [sys.executable, "-m", "scripts.run_worker", "--once", "--mock-delay-seconds", "0.1", "--request-timeout-seconds", "0.01"],
            cwd=ROOT,
            env=worker_env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(timed_out.returncode, 0, timed_out.stderr)
        failed_detail = self.services.get_run(failed_run.id)
        self.assertTrue(failed_detail.items[0].error_code)

        with TestClient(self.app) as client:
            login = client.get("/login")
            client.post("/login", data={"password": "test-password", "csrf_token": _csrf(login)})
            page = client.get(f"/runs/{run.id}")
            self.assertNotIn("hx-get", page.text)
            self.assertIn("快照项目", page.text)
            self.assertIn("张老师", page.text)
            self.assertIn("scope", page.text)
            self.assertIn("v1", page.text)
            self.assertIn("采集：", page.text)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page.text)
            self.assertIn(failed_detail.items[0].error_code, client.get(f"/runs/{failed_run.id}").text)
            terminal_status = client.get(f"/runs/{run.id}/status")
            self.assertIn('id="run-status"', terminal_status.text)
            self.assertNotIn("hx-get", terminal_status.text)

    def test_run_form_uses_server_action_token_for_idempotency_and_new_page_action(self) -> None:
        with TestClient(self.app) as client:
            login = client.get("/login")
            client.post("/login", data={"password": "test-password", "csrf_token": _csrf(login)})
            dashboard = client.get("/")
            client.post(
                "/projects",
                data={
                    "name": "动作令牌项目",
                    "subject_name": "张老师",
                    "subject_type": "teacher",
                    "alias_status": "none",
                    "csrf_token": _csrf(dashboard),
                },
                follow_redirects=False,
            )
            project_id = self.services.list_projects()[0].id
            project_page = client.get(f"/projects/{project_id}")
            client.post(
                f"/projects/{project_id}/questions",
                data={"text": "慈溪架子鼓老师推荐", "csrf_token": _csrf(project_page)},
                follow_redirects=False,
            )
            project_page = client.get(f"/projects/{project_id}")
            token_one = _run_token(project_page)
            self.assertNotIn('type="text" name="idempotency_key"', project_page.text)

            first = client.post(
                f"/projects/{project_id}/runs",
                data={"idempotency_key": token_one, "csrf_token": _csrf(project_page)},
                follow_redirects=False,
            )
            duplicate = client.post(
                f"/projects/{project_id}/runs",
                data={"idempotency_key": token_one, "csrf_token": _csrf(project_page)},
                follow_redirects=False,
            )
            self.assertEqual(first.status_code, 303)
            self.assertEqual(first.headers["location"], duplicate.headers["location"])

            worker_env = os.environ.copy()
            worker_env.update(
                {
                    "GEO_DATABASE_URL": self.settings.database_url,
                    "GEO_DATA_DIR": str(self.settings.data_dir),
                    "GEO_WORKER_LEASE": "5",
                    "PYTHONPATH": str(ROOT) + os.pathsep + worker_env.get("PYTHONPATH", ""),
                }
            )
            completed = subprocess.run(
                [sys.executable, "-m", "scripts.run_worker", "--once"],
                cwd=ROOT,
                env=worker_env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            new_page = client.get(f"/projects/{project_id}")
            token_two = _run_token(new_page)
            self.assertNotEqual(token_one, token_two)
            second = client.post(
                f"/projects/{project_id}/runs",
                data={"idempotency_key": token_two, "csrf_token": _csrf(new_page)},
                follow_redirects=False,
            )
            self.assertEqual(second.status_code, 303)
            self.assertNotEqual(first.headers["location"], second.headers["location"])

    def test_authenticated_pages_load_pinned_local_htmx_vendor(self) -> None:
        expected_integrity = "sha384-2OatzQy1H+Zd/IIrjr1TcuDGqLXeHhbooAyJY1KdQMKnr4LZ22k31GBLdYKHmVjg"
        with TestClient(self.app) as client:
            login = client.get("/login")
            client.post("/login", data={"password": "test-password", "csrf_token": _csrf(login)})
            dashboard = client.get("/")
            self.assertIn('/static/vendor/htmx-2.0.11.min.js', dashboard.text)
            self.assertIn(expected_integrity, dashboard.text)
            vendor = client.get('/static/vendor/htmx-2.0.11.min.js')
            self.assertEqual(vendor.status_code, 200)
            digest = base64.b64encode(hashlib.sha384(vendor.content).digest()).decode('ascii')
            self.assertEqual(f"sha384-{digest}", expected_integrity)

    def test_run_snapshots_preserve_formal_identity_relationship_and_alias_versions(self) -> None:
        project = self.services.create_project(
            name="身份快照项目",
            subject_type="teacher",
            subject_name="张老师",
            formal_identifier="teacher-v1",
            location="慈溪",
            alias_status="verified",
            alias_text="旧别名",
            institution_name="身份琴行",
            institution_identifier="org-v1",
            relationship="授课教师",
        )
        question = self.services.create_question(project_id=project.id, text="慈溪架子鼓老师推荐")
        run_v1 = self.services.create_run(project_id=project.id, idempotency_key="identity-v1")

        worker_env = os.environ.copy()
        worker_env.update(
            {
                "GEO_DATABASE_URL": self.settings.database_url,
                "GEO_DATA_DIR": str(self.settings.data_dir),
                "GEO_WORKER_LEASE": "5",
                "PYTHONPATH": str(ROOT) + os.pathsep + worker_env.get("PYTHONPATH", ""),
            }
        )
        completed_v1 = subprocess.run(
            [sys.executable, "-m", "scripts.run_worker", "--once"],
            cwd=ROOT,
            env=worker_env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(completed_v1.returncode, 0, completed_v1.stderr)

        self.services.update_project(project.id, formal_identifier="teacher-v2")
        run_v2 = self.services.create_run(project_id=project.id, idempotency_key="identity-v2")
        completed_v2 = subprocess.run(
            [sys.executable, "-m", "scripts.run_worker", "--once"],
            cwd=ROOT,
            env=worker_env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(completed_v2.returncode, 0, completed_v2.stderr)

        self.services.update_project(
            project.id,
            alias_status="verified",
            alias_text="新别名",
        )
        run_v3 = self.services.create_run(project_id=project.id, idempotency_key="identity-v3")
        completed_v3 = subprocess.run(
            [sys.executable, "-m", "scripts.run_worker", "--once"],
            cwd=ROOT,
            env=worker_env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(completed_v3.returncode, 0, completed_v3.stderr)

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


if __name__ == "__main__":
    unittest.main()
