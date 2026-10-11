"""Public startup checks shared by local process entry points."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.engine import make_url

from app.config import Settings


CURRENT_SCHEMA_REVISION = "0001_initial_schema"
APPLICATION_ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True, slots=True)
class RuntimePaths:
    data_dir: Path
    database_path: Path


def resolve_runtime_paths(settings: Settings) -> RuntimePaths:
    """Resolve and validate the file locations without creating anything."""

    data_dir = settings.data_dir.resolve()
    if data_dir == Path(data_dir.anchor) or not data_dir.exists():
        raise RuntimeError(
            f"runtime is not initialized: data directory does not exist: {data_dir}; run --init-db"
        )
    if not data_dir.is_dir():
        raise RuntimeError(f"runtime is not initialized: data_dir is not a directory: {data_dir}")
    if data_dir == APPLICATION_ROOT:
        raise RuntimeError("runtime is not initialized: data_dir must be a dedicated application directory")
    try:
        APPLICATION_ROOT.relative_to(data_dir)
    except ValueError:
        pass
    else:
        raise RuntimeError("runtime is not initialized: data_dir cannot be an ancestor of the repository")

    try:
        url = make_url(settings.database_url)
    except Exception as exc:
        raise RuntimeError("runtime is not initialized: database_url is invalid") from exc
    if url.drivername not in {"sqlite", "sqlite+pysqlite"}:
        raise RuntimeError("runtime is not initialized: V0 worker requires a SQLite database")
    database_name = url.database
    if not database_name or database_name == ":memory:":
        raise RuntimeError("runtime is not initialized: V0 worker requires a file-backed SQLite database")
    database_path = Path(database_name)
    if not database_path.is_absolute():
        database_path = (Path.cwd() / database_path).resolve()
    else:
        database_path = database_path.resolve()
    if database_path.parent != data_dir:
        raise RuntimeError("runtime is not initialized: database file must be directly inside data_dir")
    if not database_path.is_file():
        raise RuntimeError(
            f"runtime is not initialized: database file does not exist: {database_path}; run --init-db"
        )
    return RuntimePaths(data_dir=data_dir, database_path=database_path)


def require_current_schema(settings: Settings) -> RuntimePaths:
    """Reject missing or incomplete migrations before opening an ORM engine."""

    paths = resolve_runtime_paths(settings)
    try:
        with sqlite3.connect(str(paths.database_path)) as connection:
            revision = connection.execute(
                "SELECT version_num FROM alembic_version LIMIT 1"
            ).fetchone()
    except sqlite3.Error as exc:
        raise RuntimeError(
            f"runtime is not initialized: unable to inspect database {paths.database_path}"
        ) from exc
    if revision is None or revision[0] != CURRENT_SCHEMA_REVISION:
        actual = revision[0] if revision else "missing"
        raise RuntimeError(
            "runtime is not initialized: database schema is not at "
            f"{CURRENT_SCHEMA_REVISION} (found {actual}); run --init-db"
        )
    return paths


__all__ = ["CURRENT_SCHEMA_REVISION", "RuntimePaths", "require_current_schema", "resolve_runtime_paths"]
