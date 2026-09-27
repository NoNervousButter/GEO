"""Loopback Web session and CSRF primitives.

The V0 Web process uses opaque, server-side sessions.  The cookie contains
only a random lookup key; operator credentials and CSRF state never leave the
process.  A persistent session store is deliberately outside this module so
the application composition root can choose the local storage policy later.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
import hmac
import secrets
from threading import RLock
import time
from typing import Any

SESSION_COOKIE = "geo_session"
CSRF_FORM_FIELD = "csrf_token"


class SecurityError(ValueError):
    """A request failed an authentication or CSRF check."""


@dataclass
class Session:
    """Server side state for one browser session."""

    session_id: str
    csrf_token: str
    operator_id: str | None = None
    created_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)


class InMemorySessionStore:
    """Thread-safe session store for the single local Web process.

    This is intentionally an opaque store and not a second business data
    layer.  A restart invalidates sessions, which is acceptable for the V0
    local operator boundary and avoids persisting authentication secrets.
    """

    def __init__(self, *, ttl_seconds: int = 8 * 60 * 60) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.ttl_seconds = ttl_seconds
        self._items: dict[str, Session] = {}
        self._lock = RLock()

    def create(self) -> Session:
        session = Session(
            session_id=secrets.token_urlsafe(32),
            csrf_token=secrets.token_urlsafe(32),
        )
        with self._lock:
            self._items[session.session_id] = session
        return session

    def get(self, session_id: str | None) -> Session | None:
        if not session_id:
            return None
        now = time.time()
        with self._lock:
            session = self._items.get(session_id)
            if session is None:
                return None
            if now - session.last_seen > self.ttl_seconds:
                self._items.pop(session_id, None)
                return None
            session.last_seen = now
            return session

    def delete(self, session_id: str | None) -> None:
        if session_id:
            with self._lock:
                self._items.pop(session_id, None)

    def rotate(self, old_session_id: str | None) -> Session:
        self.delete(old_session_id)
        return self.create()


@dataclass(frozen=True)
class SessionContext:
    session: Session
    is_new: bool


class SessionManager:
    """Cookie/session operations used by the HTTP routes."""

    def __init__(self, store: InMemorySessionStore | None = None) -> None:
        self.store = store or InMemorySessionStore()

    def from_request(self, request: Any) -> SessionContext:
        session_id = request.cookies.get(SESSION_COOKIE)
        session = self.store.get(session_id)
        if session is None:
            return SessionContext(self.store.create(), True)
        return SessionContext(session, False)

    def rotate(self, old_session_id: str | None) -> Session:
        return self.store.rotate(old_session_id)

    @staticmethod
    def set_cookie(
        response: Any,
        session: Session,
        *,
        secure: bool = False,
        max_age: int = 8 * 60 * 60,
    ) -> None:
        response.set_cookie(
            SESSION_COOKIE,
            session.session_id,
            httponly=True,
            samesite="strict",
            secure=secure,
            max_age=max_age,
            path="/",
        )

    @staticmethod
    def clear_cookie(response: Any) -> None:
        response.delete_cookie(SESSION_COOKIE, path="/")

    @staticmethod
    def require_operator(session: Session) -> str:
        if not session.operator_id:
            raise SecurityError("authentication required")
        return session.operator_id

    @staticmethod
    def require_csrf(session: Session, submitted: str | None) -> None:
        if not submitted or not hmac.compare_digest(session.csrf_token, submitted):
            raise SecurityError("invalid csrf token")


def csrf_fingerprint(token: str) -> str:
    """Return a non-sensitive diagnostic fingerprint for local tests/logging."""

    return sha256(token.encode("utf-8")).hexdigest()[:12]
