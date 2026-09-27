"""Start the loopback-only V0 Web process.

The command does not accept secrets as arguments and never prints the secret.
Use ``--init-secret`` once to create the local operator secret file, then run
the command without flags.  Database migration is executed before uvicorn is
started so the Web process never creates an implicit second schema.
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import getpass
import os
from pathlib import Path
import secrets
import stat
import subprocess
import sys

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import make_url
import uvicorn

# Running ``python scripts/run_web.py`` puts only the scripts directory on
# sys.path; make the repository root explicit before importing app packages.
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.application.services import build_services
from app.config import Settings
from app.persistence import create_engine_for, session_factory_for
from app.web import AuthSettings, create_app
from app.web.security import InMemorySessionStore, SessionManager


LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
DATA_MARKER = ".geo-v0-data"
DATA_MARKER_CONTENT = "geo-v0-data-v1\n"


def _protect_path(path: Path, *, directory: bool) -> None:
    """Restrict one explicit application path to the current OS user."""

    path = path.resolve()
    if os.name == "nt":
        whoami = subprocess.run(
            ["whoami", "/user"], check=True, capture_output=True, text=True
        ).stdout
        # Account names may contain non-ASCII machine names and are not
        # always resolvable by icacls; the current user's SID is stable.
        sid = next((part for part in whoami.split() if part.startswith("S-")), None)
        if not sid:
            raise RuntimeError("unable to determine current Windows user SID")
        grant = "*" + sid + ":" + ("(OI)(CI)F" if directory else "F")
        result = subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", grant],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0:
            raise RuntimeError(f"unable to protect application path: {path}")
        return
    path.chmod(0o700 if directory else 0o600)
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        raise RuntimeError(f"application path is accessible by other users: {path}")


def _prepare_paths(settings: Settings) -> tuple[Path, Path]:
    data_dir = settings.data_dir.resolve()
    secret_path = settings.secret_file.resolve()
    repo_root = ROOT.resolve()
    if data_dir == Path(data_dir.anchor) or data_dir == repo_root:
        raise RuntimeError("data_dir must be a dedicated application directory")
    try:
        repo_root.relative_to(data_dir)
    except ValueError:
        pass
    else:
        raise RuntimeError("data_dir cannot be an ancestor of the repository")
    created = False
    if not data_dir.exists():
        data_dir.mkdir(parents=True)
        created = True
    if not data_dir.is_dir():
        raise RuntimeError("data_dir must be a directory")
    marker = data_dir / DATA_MARKER
    if created:
        marker.write_text(DATA_MARKER_CONTENT, encoding="utf-8")
    elif not marker.is_file() or marker.read_text(encoding="utf-8") != DATA_MARKER_CONTENT:
        raise RuntimeError(
            f"refusing unmarked existing data_dir: {data_dir}; choose a new dedicated directory"
        )
    if secret_path.parent != data_dir:
        raise RuntimeError("secret_file must be directly inside data_dir")
    try:
        database_path = make_url(settings.database_url).database
    except Exception as exc:
        raise RuntimeError("database_url is invalid") from exc
    if not database_path or database_path == ":memory:":
        raise RuntimeError("V0 Web requires a file-backed SQLite database")
    db_path = Path(database_path)
    if not db_path.is_absolute():
        db_path = (Path.cwd() / db_path).resolve()
    else:
        db_path = db_path.resolve()
    if db_path.parent != data_dir:
        raise RuntimeError("database file must be directly inside data_dir")
    try:
        secret_path.relative_to(data_dir)
    except ValueError as exc:
        raise RuntimeError("secret_file must be inside data_dir") from exc
    _protect_path(data_dir, directory=True)
    if secret_path.parent != data_dir:
        _protect_path(secret_path.parent, directory=True)
    return data_dir, secret_path


def _ensure_secret(path: Path, *, initialize: bool = False) -> None:
    path = path.resolve()
    if path.exists():
        if not path.is_file():
            raise RuntimeError(f"secret path is not a file: {path}")
        if not path.read_bytes().strip():
            raise RuntimeError(f"secret file is empty: {path}")
        _protect_path(path, directory=False)
        return
    if not initialize:
        raise RuntimeError(f"secret file is missing: {path}; run with --init-secret")
    path.write_bytes(secrets.token_urlsafe(32).encode("ascii") + b"\n")
    _protect_path(path, directory=False)


def _secret_verifier(path: Path):
    expected = path.read_bytes().strip()
    expected_digest = hashlib.sha256(expected).digest()

    def verify(candidate: str) -> str | None:
        candidate_digest = hashlib.sha256(candidate.encode("utf-8")).digest()
        if hmac.compare_digest(expected_digest, candidate_digest):
            return "operator_local"
        return None

    return verify


def _upgrade_database(settings: Settings) -> None:
    alembic_cfg = Config(str(ROOT / "alembic.ini"))
    alembic_cfg.set_main_option("sqlalchemy.url", settings.database_url)
    command.upgrade(alembic_cfg, "head")


def _check_database(settings: Settings) -> None:
    engine = create_engine_for(settings)
    try:
        with engine.connect() as connection:
            version = connection.exec_driver_sql(
                "SELECT version_num FROM alembic_version LIMIT 1"
            ).scalar_one_or_none()
            if version != "0001_initial_schema":
                raise RuntimeError("database schema is not at the current revision; run --init-db")
    except Exception as exc:
        if isinstance(exc, RuntimeError):
            raise
        raise RuntimeError("database is not initialized; run --init-db") from exc
    finally:
        engine.dispose()


def build_web_app(settings: Settings):
    if settings.bind_host not in LOOPBACK_HOSTS:
        raise RuntimeError("V0 Web must bind to loopback; refusing a public host")
    _, secret_path = _prepare_paths(settings)
    _ensure_secret(secret_path)
    _check_database(settings)
    engine = create_engine_for(settings)
    factory = session_factory_for(engine)
    services = build_services(factory)
    auth = AuthSettings(
        verify_operator=_secret_verifier(secret_path),
        sessions=SessionManager(InMemorySessionStore(ttl_seconds=settings.session_ttl_seconds)),
        cookie_secure=False,
    )
    return create_app(services, auth)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run GEO V0 on loopback")
    parser.add_argument(
        "--init-secret",
        action="store_true",
        help="create the local secret file if it does not exist; never prints it",
    )
    parser.add_argument(
        "--init-db",
        action="store_true",
        help="apply the checked-in Alembic schema; does not start Web",
    )
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    try:
        if args.init_secret:
            _, secret_path = _prepare_paths(settings)
            _ensure_secret(secret_path, initialize=True)
            print(f"Secret file ready: {secret_path}")
        if args.init_db:
            _prepare_paths(settings)
            _upgrade_database(settings)
            print("Database schema initialized")
        if args.init_secret or args.init_db:
            return 0
        app = build_web_app(settings)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print(f"Web startup failed: {exc}", file=sys.stderr)
        return 1
    uvicorn.run(app, host=settings.bind_host, port=settings.bind_port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
