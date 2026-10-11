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
from app.runtime import require_current_schema
from app.worker import Worker


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GEO V0 local mock worker")
    parser.add_argument("--once", action="store_true", help="process at most one claimed run")
    parser.add_argument(
        "--mock-delay-seconds",
        type=float,
        default=0.0,
        help="delay the offline mock adapter for runtime verification",
    )
    parser.add_argument(
        "--mock-delay-question-id",
        default=None,
        help="apply --mock-delay-seconds to one question ID",
    )
    parser.add_argument(
        "--request-timeout-seconds",
        type=float,
        default=None,
        help="bound each adapter request (defaults to GEO_WORKER_REQUEST_TIMEOUT)",
    )
    parser.add_argument(
        "--run-timeout-seconds",
        type=float,
        default=None,
        help="bound the complete claimed run (defaults to GEO_WORKER_RUN_TIMEOUT)",
    )
    args = parser.parse_args(argv)
    settings = Settings.from_env()
    engine = None
    try:
        require_current_schema(settings)
        engine = create_engine_for(settings)
        timeout = (
            settings.worker_request_timeout_seconds
            if args.request_timeout_seconds is None
            else args.request_timeout_seconds
        )
        run_timeout = (
            settings.worker_run_timeout_seconds
            if args.run_timeout_seconds is None
            else args.run_timeout_seconds
        )
        delay_by_question = (
            {args.mock_delay_question_id: args.mock_delay_seconds}
            if args.mock_delay_question_id
            else None
        )
        worker = Worker(
            session_factory_for(engine),
            MockAdapter(
                delay_seconds=(0.0 if args.mock_delay_question_id else args.mock_delay_seconds),
                delay_by_question=delay_by_question,
            ),
            lease_seconds=settings.worker_lease_seconds,
            collection_timeout_seconds=timeout,
            run_timeout_seconds=run_timeout,
        )
        if args.once:
            worker.run_once()
        else:
            worker.run_forever()
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"Worker startup failed: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        if engine is not None:
            engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
