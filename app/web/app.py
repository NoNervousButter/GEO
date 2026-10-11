"""FastAPI/Jinja application for the first offline MVP Web slice."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import secrets
from typing import Any, Callable, Protocol
from urllib.parse import quote, urlparse

from fastapi import FastAPI, Form, HTTPException, Request, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from .security import SecurityError, Session, SessionManager

_WEB_ROOT = Path(__file__).parent


@dataclass(frozen=True)
class ProjectView:
    id: str
    name: str
    subject_type: str
    subject_name: str = ""
    formal_identifier: str = ""
    location: str = ""
    alias_status: str = "未核对"
    alias_text: str = ""
    organization_name: str = ""
    institution_identifier: str = ""
    relationship: str = ""
    relationship_verification_status: str = ""


@dataclass(frozen=True)
class QuestionView:
    id: str
    text: str
    version: int = 1
    enabled: bool = True


@dataclass(frozen=True)
class EvidenceView:
    question_text: str
    status: str
    question_id: str = ""
    question_version: int = 1
    reason: str = ""
    error_code: str = ""
    collected_at: str = ""
    content: str = ""
    source_url: str = ""


@dataclass(frozen=True)
class RunView:
    id: str
    project_id: str
    status: str
    initiated_at: str = ""
    finished_at: str = ""
    planned_count: int = 0
    completed_count: int = 0
    items: tuple[EvidenceView, ...] = ()
    snapshot: dict[str, object] | None = None
    is_mock: bool = True

    @property
    def terminal(self) -> bool:
        return self.status.upper() in {
            "SUCCESS",
            "PARTIAL_SUCCESS",
            "FAILED",
            "CANCELLED",
        }


class WebServices(Protocol):
    """Application boundary expected by this Web layer.

    An implementation is supplied by the formal application/repository layer;
    these methods deliberately return view DTOs so routes never import ORM
    models or open database connections.
    """

    def list_projects(self) -> list[ProjectView]: ...

    def get_project(self, project_id: str) -> ProjectView | None: ...

    def list_questions(self, project_id: str) -> list[QuestionView]: ...

    def list_runs(self, project_id: str) -> list[RunView]: ...

    def get_run(self, run_id: str) -> RunView | None: ...

    def create_project(
        self,
        *,
        name: str,
        subject_type: str,
        subject_name: str,
        formal_identifier: str,
        location: str,
        alias_status: str,
        alias_text: str,
        organization_name: str,
        institution_identifier: str,
        relationship: str,
    ) -> ProjectView: ...

    def update_project(self, project_id: str, **kwargs: str) -> ProjectView: ...

    def create_question(self, *, project_id: str, text: str) -> QuestionView: ...

    def update_question(self, *, project_id: str, question_id: str, text: str) -> QuestionView: ...

    def set_question_enabled(self, *, project_id: str, question_id: str, enabled: bool) -> QuestionView: ...

    def create_run(self, *, project_id: str, idempotency_key: str) -> RunView: ...


@dataclass(frozen=True)
class AuthSettings:
    """Composition-time authentication configuration.

    ``verify_operator`` receives the submitted password and returns the
    opaque operator ID on success, or ``None`` on failure.  The secret is
    never placed in a template, URL, application DTO or database call.
    """

    verify_operator: Callable[[str], str | None]
    sessions: SessionManager | None = None
    cookie_secure: bool = False


def _clean_text(value: str, *, field: str, max_length: int = 2000) -> str:
    value = value.strip()
    if not value:
        raise ValueError(f"{field}不能为空")
    if len(value) > max_length:
        raise ValueError(f"{field}过长")
    return value


def _redirect(path: str, *, status_code: int = status.HTTP_303_SEE_OTHER) -> RedirectResponse:
    return RedirectResponse(path, status_code=status_code)


def _safe_source_url(value: str) -> str:
    """Allow only navigable HTTP(S) evidence locators in an anchor."""

    parsed = urlparse((value or "").strip())
    if parsed.scheme.lower() in {"http", "https"} and parsed.netloc:
        return value.strip()
    return ""


def create_app(services: WebServices, auth: AuthSettings) -> FastAPI:
    """Create the local Web app around formal application services."""

    app = FastAPI(title="GEO V0", docs_url=None, redoc_url=None)
    templates = Jinja2Templates(directory=str(_WEB_ROOT / "templates"))
    templates.env.globals["safe_source_url"] = _safe_source_url
    app.mount("/static", StaticFiles(directory=str(_WEB_ROOT / "static")), name="static")
    sessions = auth.sessions or SessionManager()

    def session_for(request: Request, response: Any) -> Session:
        context = sessions.from_request(request)
        if context.is_new:
            sessions.set_cookie(
                response,
                context.session,
                secure=auth.cookie_secure,
                max_age=sessions.store.ttl_seconds,
            )
        return context.session

    def page_context(request: Request, response: Any, **extra: Any) -> dict[str, Any]:
        session = session_for(request, response)
        return {
            "request": request,
            "csrf_token": session.csrf_token,
            "operator_id": session.operator_id,
            **extra,
        }

    def require_auth(request: Request, response: Any) -> Session:
        session = session_for(request, response)
        try:
            sessions.require_operator(session)
        except SecurityError:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="需要登录")
        return session

    def require_post_security(request: Request, response: Any, token: str) -> Session:
        session = require_auth(request, response)
        try:
            sessions.require_csrf(session, token)
        except SecurityError:
            # CSRF is checked before every application service call.  A bad
            # token therefore cannot change project or run state.
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF 校验失败")
        return session

    @app.get("/login", response_class=HTMLResponse, name="login")
    def login_page(request: Request) -> HTMLResponse:
        response = HTMLResponse()
        session = sessions.from_request(request)
        response = templates.TemplateResponse(
            request=request,
            name="login.html",
            context={
                "request": request,
                "csrf_token": session.session.csrf_token,
                "operator_id": session.session.operator_id,
            },
        )
        if session.is_new:
            sessions.set_cookie(
                response,
                session.session,
                secure=auth.cookie_secure,
                max_age=sessions.store.ttl_seconds,
            )
        return response

    @app.post("/login", response_class=HTMLResponse, name="login_submit")
    def login_submit(
        request: Request,
        password: str = Form(""),
        csrf_token: str = Form(""),
    ) -> Response:
        response = RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
        context = sessions.from_request(request)
        if context.is_new:
            sessions.set_cookie(
                response,
                context.session,
                secure=auth.cookie_secure,
                max_age=sessions.store.ttl_seconds,
            )

        def login_error(message: str, code: int) -> HTMLResponse:
            failed = templates.TemplateResponse(
                request=request,
                name="login.html",
                context={
                    "request": request,
                    "csrf_token": context.session.csrf_token,
                    "operator_id": None,
                    "error": message,
                },
                status_code=code,
            )
            if context.is_new:
                sessions.set_cookie(
                    failed,
                    context.session,
                    secure=auth.cookie_secure,
                    max_age=sessions.store.ttl_seconds,
                )
            return failed

        try:
            sessions.require_csrf(context.session, csrf_token)
        except SecurityError:
            return login_error("CSRF 校验失败", status.HTTP_403_FORBIDDEN)
        operator_id = auth.verify_operator(password)
        if not operator_id:
            return login_error("登录信息不正确", status.HTTP_401_UNAUTHORIZED)

        # Rotate on successful login to prevent session fixation.  The
        # submitted password is not retained in the new server-side session.
        rotated = sessions.rotate(context.session.session_id)
        rotated.operator_id = operator_id
        sessions.set_cookie(
            response,
            rotated,
            secure=auth.cookie_secure,
            max_age=sessions.store.ttl_seconds,
        )
        return response

    @app.post("/logout", name="logout")
    def logout(request: Request, csrf_token: str = Form("")) -> RedirectResponse:
        context = sessions.from_request(request)
        try:
            sessions.require_operator(context.session)
            sessions.require_csrf(context.session, csrf_token)
        except SecurityError:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF 校验失败")
        rotated = sessions.rotate(context.session.session_id)
        response = _redirect("/login")
        sessions.set_cookie(response, rotated, secure=auth.cookie_secure)
        return response

    @app.get("/", response_class=HTMLResponse, name="dashboard")
    def dashboard(request: Request) -> HTMLResponse:
        response = HTMLResponse()
        session = require_auth(request, response)
        response = templates.TemplateResponse(
            request=request,
            name="dashboard.html",
            context=page_context(request, response, projects=services.list_projects()),
        )
        if session:
            sessions.set_cookie(response, session, secure=auth.cookie_secure)
        return response

    @app.post("/projects", name="create_project")
    def create_project(
        request: Request,
        name: str = Form(""),
        subject_type: str = Form("teacher"),
        subject_name: str = Form(""),
        formal_identifier: str = Form(""),
        location: str = Form(""),
        alias_status: str = Form("unverified"),
        alias_text: str = Form(""),
        organization_name: str = Form(""),
        institution_identifier: str = Form(""),
        relationship: str = Form(""),
        csrf_token: str = Form(""),
    ) -> RedirectResponse:
        response = RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
        require_post_security(request, response, csrf_token)
        try:
            services.create_project(
                name=_clean_text(name, field="项目名称", max_length=200),
                subject_type=subject_type if subject_type in {"teacher", "institution"} else "teacher",
                subject_name=_clean_text(subject_name, field="服务对象正式名称", max_length=200),
                formal_identifier=formal_identifier.strip()[:200],
                location=location.strip()[:200],
                alias_status=alias_status if alias_status in {"verified", "none", "unverified"} else "unverified",
                alias_text=alias_text.strip()[:200],
                organization_name=organization_name.strip()[:200],
                institution_identifier=institution_identifier.strip()[:200],
                relationship=relationship.strip()[:100],
            )
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return response

    @app.post("/projects/{project_id}", name="update_project")
    async def update_project(project_id: str, request: Request) -> RedirectResponse:
        response = _redirect(f"/projects/{quote(project_id, safe='')}")
        form = await request.form()
        csrf_token = str(form.get("csrf_token", ""))
        require_post_security(request, response, csrf_token)

        def optional_field(name: str) -> str | None:
            return str(form[name]).strip() if name in form else None

        alias_status = str(form["alias_status"]) if "alias_status" in form else None
        fields = {
            "name": optional_field("name"),
            "subject_name": optional_field("subject_name"),
            "formal_identifier": optional_field("formal_identifier"),
            "location": optional_field("location"),
            "institution_name": optional_field("organization_name"),
            "institution_identifier": optional_field("institution_identifier"),
            "relationship": optional_field("relationship"),
            "alias_status": alias_status if alias_status in {"verified", "none", "unverified"} else alias_status,
            "alias_text": optional_field("alias_text"),
        }
        try:
            if fields["name"] == "":
                raise ValueError("项目名称不能为空")
            if fields["subject_name"] == "":
                raise ValueError("服务对象正式名称不能为空")
            services.update_project(project_id, **fields)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在") from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return response

    @app.get("/projects/{project_id}", response_class=HTMLResponse, name="project_detail")
    def project_detail(project_id: str, request: Request) -> HTMLResponse:
        response = HTMLResponse()
        require_auth(request, response)
        project = services.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在")
        return templates.TemplateResponse(
            request=request,
            name="project.html",
            context=page_context(
                request,
                response,
                project=project,
                questions=services.list_questions(project_id),
                runs=services.list_runs(project_id),
                new_run_token=secrets.token_urlsafe(24),
            ),
        )

    @app.post("/projects/{project_id}/questions", name="create_question")
    def create_question(
        project_id: str,
        request: Request,
        text: str = Form(""),
        csrf_token: str = Form(""),
    ) -> RedirectResponse:
        response = _redirect(f"/projects/{quote(project_id, safe='')}")
        require_post_security(request, response, csrf_token)
        try:
            services.create_question(project_id=project_id, text=_clean_text(text, field="问题原文"))
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在") from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return response

    @app.post("/projects/{project_id}/questions/{question_id}", name="update_question")
    def update_question(
        project_id: str,
        question_id: str,
        request: Request,
        text: str = Form(""),
        csrf_token: str = Form(""),
    ) -> RedirectResponse:
        response = _redirect(f"/projects/{quote(project_id, safe='')}")
        require_post_security(request, response, csrf_token)
        try:
            services.update_question(
                project_id=project_id,
                question_id=question_id,
                text=_clean_text(text, field="问题原文"),
            )
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="问题不存在") from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return response

    @app.post("/projects/{project_id}/questions/{question_id}/enabled", name="set_question_enabled")
    def set_question_enabled(
        project_id: str,
        question_id: str,
        request: Request,
        enabled: str = Form("0"),
        csrf_token: str = Form(""),
    ) -> RedirectResponse:
        response = _redirect(f"/projects/{quote(project_id, safe='')}")
        require_post_security(request, response, csrf_token)
        try:
            services.set_question_enabled(
                project_id=project_id,
                question_id=question_id,
                enabled=enabled == "1",
            )
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="问题不存在") from exc
        return response

    @app.post("/projects/{project_id}/runs", name="create_run")
    def create_run(
        project_id: str,
        request: Request,
        idempotency_key: str = Form(""),
        csrf_token: str = Form(""),
    ) -> RedirectResponse:
        response = _redirect(f"/projects/{quote(project_id, safe='')}")
        require_post_security(request, response, csrf_token)
        key = idempotency_key.strip()
        if not key:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="幂等键不能为空")
        try:
            run = services.create_run(project_id=project_id, idempotency_key=key)
        except KeyError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="项目不存在") from exc
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        return _redirect(f"/runs/{quote(run.id, safe='')}")

    @app.get("/runs/{run_id}", response_class=HTMLResponse, name="run_detail")
    def run_detail(run_id: str, request: Request) -> HTMLResponse:
        response = HTMLResponse()
        require_auth(request, response)
        run = services.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="运行不存在")
        return templates.TemplateResponse(
            request=request,
            name="run.html",
            context=page_context(request, response, run=run),
        )

    @app.get("/runs/{run_id}/status", response_class=HTMLResponse, name="run_status")
    def run_status(run_id: str, request: Request) -> HTMLResponse:
        response = HTMLResponse()
        require_auth(request, response)
        run = services.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="运行不存在")
        return templates.TemplateResponse(
            request=request,
            name="run_status_response.html",
            context={"request": request, "run": run},
        )

    return app
