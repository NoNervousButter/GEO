"""Engineering checks for the Web boundary.

These tests use a memory fake for the application-service boundary.  They
verify HTTP security, escaping and page behaviour without creating a second
database implementation or contacting a platform.
"""

from __future__ import annotations

import html
import re
import unittest
from dataclasses import replace

from fastapi.testclient import TestClient

from app.web import AuthSettings, create_app
from app.web.app import EvidenceView, ProjectView, QuestionView, RunView
from app.web.security import InMemorySessionStore, SessionManager


class FakeServices:
    def __init__(self) -> None:
        self.projects: dict[str, ProjectView] = {}
        self.questions: dict[str, list[QuestionView]] = {}
        self.runs: dict[str, RunView] = {}
        self.run_by_key: dict[tuple[str, str], str] = {}
        self.calls: list[str] = []

    def list_projects(self) -> list[ProjectView]:
        return list(self.projects.values())

    def get_project(self, project_id: str) -> ProjectView | None:
        return self.projects.get(project_id)

    def list_questions(self, project_id: str) -> list[QuestionView]:
        return self.questions.get(project_id, [])

    def list_runs(self, project_id: str) -> list[RunView]:
        return [run for run in self.runs.values() if run.project_id == project_id]

    def get_run(self, run_id: str) -> RunView | None:
        return self.runs.get(run_id)

    def create_project(self, **kwargs: str) -> ProjectView:
        self.calls.append("create_project")
        project = ProjectView(id=f"p{len(self.projects) + 1}", **kwargs)
        self.projects[project.id] = project
        self.questions[project.id] = []
        return project

    def create_question(self, *, project_id: str, text: str) -> QuestionView:
        self.calls.append("create_question")
        if project_id not in self.projects:
            raise KeyError(project_id)
        items = self.questions[project_id]
        question = QuestionView(id=f"q{len(items) + 1}", text=text, version=len(items) + 1)
        items.append(question)
        return question

    def update_question(self, *, project_id: str, question_id: str, text: str) -> QuestionView:
        self.calls.append("update_question")
        for index, question in enumerate(self.questions.get(project_id, [])):
            if question.id == question_id:
                updated = replace(question, text=text, version=question.version + 1)
                self.questions[project_id][index] = updated
                return updated
        raise KeyError(question_id)

    def set_question_enabled(self, *, project_id: str, question_id: str, enabled: bool) -> QuestionView:
        self.calls.append("set_question_enabled")
        for index, question in enumerate(self.questions.get(project_id, [])):
            if question.id == question_id:
                updated = replace(question, enabled=enabled)
                self.questions[project_id][index] = updated
                return updated
        raise KeyError(question_id)

    def create_run(self, *, project_id: str, idempotency_key: str) -> RunView:
        self.calls.append("create_run")
        if project_id not in self.projects:
            raise KeyError(project_id)
        known = self.run_by_key.get((project_id, idempotency_key))
        if known:
            return self.runs[known]
        run = RunView(
            id=f"r{len(self.runs) + 1}",
            project_id=project_id,
            status="RUNNING",
            initiated_at="2026-09-26T10:00:00+08:00",
            planned_count=len([q for q in self.questions[project_id] if q.enabled]),
            completed_count=0,
            is_mock=True,
        )
        self.runs[run.id] = run
        self.run_by_key[(project_id, idempotency_key)] = run.id
        return run


def _csrf(response) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
    if not match:
        raise AssertionError("page did not expose a CSRF form token")
    return match.group(1)


class WebEngineeringTests(unittest.TestCase):
    def setUp(self) -> None:
        self.services = FakeServices()
        self.sessions = SessionManager(InMemorySessionStore(ttl_seconds=3600))
        self.app = create_app(
            self.services,
            AuthSettings(
                verify_operator=lambda password: "operator-1" if password == "test-password" else None,
                sessions=self.sessions,
            ),
        )

    def test_login_csrf_rotation_and_logout(self) -> None:
        with TestClient(self.app) as client:
            login = client.get("/login")
            self.assertEqual(login.status_code, 200)
            first_cookie = client.cookies.get("geo_session")
            self.assertTrue(first_cookie)
            set_cookie = login.headers.get("set-cookie", "").lower()
            self.assertIn("httponly", set_cookie)
            self.assertIn("samesite=strict", set_cookie)

            rejected = client.post("/login", data={"password": "test-password"})
            self.assertEqual(rejected.status_code, 403)
            self.assertEqual(client.get("/").status_code, 401)

            accepted = client.post(
                "/login",
                data={"password": "test-password", "csrf_token": _csrf(login)},
                follow_redirects=False,
            )
            self.assertEqual(accepted.status_code, 303)
            second_cookie = client.cookies.get("geo_session")
            self.assertTrue(second_cookie)
            self.assertNotEqual(first_cookie, second_cookie)
            self.assertEqual(client.get("/").status_code, 200)

            logout_page = client.get("/")
            logout = client.post("/logout", data={"csrf_token": _csrf(logout_page)}, follow_redirects=False)
            self.assertEqual(logout.status_code, 303)
            self.assertEqual(client.get("/").status_code, 401)

    def test_csrf_rejection_does_not_call_business_service_and_text_is_escaped(self) -> None:
        with TestClient(self.app) as client:
            login = client.get("/login")
            client.post("/login", data={"password": "test-password", "csrf_token": _csrf(login)})
            dashboard = client.get("/")
            bad = client.post(
                "/projects",
                data={
                    "name": "<script>alert(1)</script>",
                    "subject_name": "教师甲",
                    "csrf_token": "wrong",
                },
            )
            self.assertEqual(bad.status_code, 403)
            self.assertEqual(self.services.calls, [])

            created = client.post(
                "/projects",
                data={
                    "name": "<script>alert(1)</script>",
                    "subject_name": "教师甲",
                    "subject_type": "teacher",
                    "location": "慈溪",
                    "alias_status": "none",
                    "csrf_token": _csrf(dashboard),
                },
                follow_redirects=False,
            )
            self.assertEqual(created.status_code, 303)
            page = client.get("/")
            self.assertIn(html.escape("<script>alert(1)</script>"), page.text)
            self.assertNotIn("<script>alert(1)</script>", page.text)

    def test_run_is_idempotent_and_terminal_status_stops_polling(self) -> None:
        with TestClient(self.app) as client:
            login = client.get("/login")
            client.post("/login", data={"password": "test-password", "csrf_token": _csrf(login)})
            dashboard = client.get("/")
            client.post(
                "/projects",
                data={"name": "教师项目", "subject_name": "教师甲", "subject_type": "teacher", "csrf_token": _csrf(dashboard)},
            )
            project_page = client.get("/")
            project_id = next(iter(self.services.projects))
            question = client.post(
                f"/projects/{project_id}/questions",
                data={"text": "慈溪架子鼓老师推荐", "csrf_token": _csrf(project_page)},
                follow_redirects=False,
            )
            self.assertEqual(question.status_code, 303)
            project_page = client.get(f"/projects/{project_id}")
            edited = client.post(
                f"/projects/{project_id}/questions/q1",
                data={"text": "更新后的慈溪架子鼓老师推荐", "csrf_token": _csrf(project_page)},
                follow_redirects=False,
            )
            self.assertEqual(edited.status_code, 303)
            project_page = client.get(f"/projects/{project_id}")
            self.assertIn("v2", project_page.text)
            disabled = client.post(
                f"/projects/{project_id}/questions/q1/enabled",
                data={"enabled": "0", "csrf_token": _csrf(project_page)},
                follow_redirects=False,
            )
            self.assertEqual(disabled.status_code, 303)
            self.assertFalse(self.services.questions[project_id][0].enabled)
            project_page = client.get(f"/projects/{project_id}")
            enabled = client.post(
                f"/projects/{project_id}/questions/q1/enabled",
                data={"enabled": "1", "csrf_token": _csrf(project_page)},
                follow_redirects=False,
            )
            self.assertEqual(enabled.status_code, 303)
            first = client.post(
                f"/projects/{project_id}/runs",
                data={"idempotency_key": "same-action", "csrf_token": _csrf(project_page)},
                follow_redirects=False,
            )
            second = client.post(
                f"/projects/{project_id}/runs",
                data={"idempotency_key": "same-action", "csrf_token": _csrf(project_page)},
                follow_redirects=False,
            )
            self.assertEqual(first.headers["location"], second.headers["location"])
            run_id = next(iter(self.services.runs))
            active = client.get(f"/runs/{run_id}")
            self.assertIn("hx-get", active.text)

            self.services.runs[run_id] = replace(
                self.services.runs[run_id],
                status="PARTIAL_SUCCESS",
                finished_at="2026-09-26T10:01:00+08:00",
                completed_count=1,
                items=(EvidenceView("慈溪架子鼓老师推荐", "SUCCESS", content="离线 Mock 证据", source_url="javascript:alert(1)"),),
            )
            terminal = client.get(f"/runs/{run_id}")
            self.assertNotIn("hx-get", terminal.text)
            self.assertIn("离线 Mock 证据", terminal.text)
            self.assertNotIn('href="javascript:', terminal.text)
            self.assertIn("来源定位：javascript:alert(1)", terminal.text)


if __name__ == "__main__":
    unittest.main()
