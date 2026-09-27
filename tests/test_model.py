from __future__ import annotations

import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path

from app.db import initialize_database, connect_database
from app.model import (
    add_judgment,
    claim_run,
    complete_item,
    finish_run,
    heartbeat_run,
    recover_expired_run,
    start_run,
    ts,
)
from app.testing import seed_configuration


class ModelServiceTests(unittest.TestCase):
    """Each test owns an isolated temporary SQLite database."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="geo-test-")
        self.addCleanup(self.temp_dir.cleanup)
        db_path = Path(self.temp_dir.name) / "v0.sqlite3"
        self.db = connect_database(db_path)
        self.addCleanup(self.db.close)
        initialize_database(self.db)
        self.ids = seed_configuration(self.db)

    def _items(self, run_id: str) -> list[str]:
        return [
            row[0]
            for row in self.db.execute(
                "SELECT id FROM run_items WHERE run_id = ? ORDER BY ordinal", (run_id,)
            )
        ]

    def test_idempotent_run_materializes_snapshots_and_aggregates(self) -> None:
        run_id = start_run(self.db, self.ids, "formal-idempotency", ts(-100))
        self.assertEqual(start_run(self.db, self.ids, "formal-idempotency", ts(-99)), run_id)
        uuid.UUID(run_id)
        self.assertEqual(self.db.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()[0], "QUEUED")

        lease = claim_run(self.db, run_id, ts(-90))
        items = self._items(run_id)
        complete_item(self.db, items[0], "CAPTURED_REVIEWABLE", ts(-80), "可审查回答", lease_token=lease)
        complete_item(self.db, items[1], "FAILED", ts(-70), error_code="TEST_FAILURE", lease_token=lease)
        self.assertEqual(finish_run(self.db, run_id, ts(-60)), "PARTIAL_SUCCESS")
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM runs WHERE project_id = ?", (self.ids["project"],)).fetchone()[0],
            1,
        )

    def test_stale_worker_cannot_write_item_or_heartbeat(self) -> None:
        run_id = start_run(self.db, self.ids, "formal-lease", ts(-100))
        lease = claim_run(self.db, run_id, ts(-90))
        item_id = self._items(run_id)[0]
        with self.assertRaises(RuntimeError):
            heartbeat_run(self.db, run_id, "stale-lease", ts(-85))
        with self.assertRaises(RuntimeError):
            complete_item(self.db, item_id, "FAILED", ts(-80), lease_token="stale-lease")
        complete_item(self.db, item_id, "FAILED", ts(-80), error_code="TEST_FAILURE", lease_token=lease)

    def test_only_reviewable_available_evidence_allows_determinate_judgment(self) -> None:
        run_id = start_run(self.db, self.ids, "formal-judgment", ts(-100))
        lease = claim_run(self.db, run_id, ts(-90))
        items = self._items(run_id)
        complete_item(self.db, items[0], "CAPTURED_REVIEWABLE", ts(-80), "可审查回答", lease_token=lease)
        complete_item(self.db, items[1], "CAPTURED_UNREVIEWABLE", ts(-70), "截断回答", lease_token=lease)
        finish_run(self.db, run_id, ts(-60))
        add_judgment(self.db, items[0], "APPEARED", "INITIAL", self.ids["operator"], ts(-50))
        with self.assertRaises(sqlite3.IntegrityError):
            add_judgment(self.db, items[1], "NOT_APPEARED", "INITIAL", self.ids["operator"], ts(-40))

    def test_recovery_marks_unknown_request_failed_and_pending_not_executed(self) -> None:
        run_id = start_run(self.db, self.ids, "formal-recovery", ts(-100))
        claim_run(self.db, run_id, ts(-90))
        items = self._items(run_id)
        attempt_id = str(uuid.uuid4())
        with self.db:
            self.db.execute(
                "UPDATE run_items SET collection_status = 'RUNNING', attempt_count = 1 WHERE id = ?",
                (items[0],),
            )
            self.db.execute(
                """INSERT INTO request_attempts(
                    id, run_item_id, attempt_no, status, started_at, response_metadata_json
                ) VALUES (?, ?, 1, 'STARTED', ?, '{}')""",
                (attempt_id, items[0], ts(-80)),
            )
        self.assertEqual(recover_expired_run(self.db, run_id, ts(-1)), "FAILED")
        self.assertEqual(
            [row[0] for row in self.db.execute(
                "SELECT collection_status FROM run_items WHERE run_id = ? ORDER BY ordinal", (run_id,)
            )],
            ["FAILED", "NOT_EXECUTED"],
        )
        self.assertEqual(
            self.db.execute("SELECT status FROM request_attempts WHERE id = ?", (attempt_id,)).fetchone()[0],
            "ABANDONED",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
