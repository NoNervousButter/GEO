"""Runtime settings for the local V0 process pair."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Settings:
    """Explicit settings shared by Web, worker, tests, and migration tools."""

    database_url: str = "sqlite:///data/geo.sqlite3"
    data_dir: Path = Path("data")
    secret_file: Path = Path("data/local-secret")
    bind_host: str = "127.0.0.1"
    bind_port: int = 8000
    session_ttl_seconds: int = 86_400
    worker_lease_seconds: int = 300
    worker_request_timeout_seconds: float = 120.0
    worker_run_timeout_seconds: float = 900.0

    @classmethod
    def from_env(cls) -> "Settings":
        defaults = cls()
        return cls(
            database_url=os.getenv("GEO_DATABASE_URL", defaults.database_url),
            data_dir=Path(os.getenv("GEO_DATA_DIR", str(defaults.data_dir))),
            secret_file=Path(os.getenv("GEO_SECRET_FILE", str(defaults.secret_file))),
            bind_host=os.getenv("GEO_BIND_HOST", defaults.bind_host),
            bind_port=int(os.getenv("GEO_BIND_PORT", str(defaults.bind_port))),
            session_ttl_seconds=int(os.getenv("GEO_SESSION_TTL", str(defaults.session_ttl_seconds))),
            worker_lease_seconds=int(os.getenv("GEO_WORKER_LEASE", str(defaults.worker_lease_seconds))),
            worker_request_timeout_seconds=float(
                os.getenv("GEO_WORKER_REQUEST_TIMEOUT", str(defaults.worker_request_timeout_seconds))
            ),
            worker_run_timeout_seconds=float(
                os.getenv("GEO_WORKER_RUN_TIMEOUT", str(defaults.worker_run_timeout_seconds))
            ),
        )
