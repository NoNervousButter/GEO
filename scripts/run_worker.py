"""Run one or more queued local worker cycles using the formal application path."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.adapters.acquisition import MockAdapter
from app.config import Settings
from app.persistence import create_engine_for, session_factory_for
from app.worker import Worker


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GEO V0 local mock worker")
    parser.add_argument("--once", action="store_true", help="process at most one claimed run")
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    engine = create_engine_for(settings)
    try:
        worker = Worker(session_factory_for(engine), MockAdapter(), lease_seconds=settings.worker_lease_seconds)
        if args.once:
            worker.run_once()
        else:
            worker.run_forever()
    except KeyboardInterrupt:
        return 0
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
