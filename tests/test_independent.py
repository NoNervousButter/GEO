"""Independent adversarial checks for the V0 persistence and CR-01 rules.

These tests intentionally exercise the public model helpers against a fresh
SQLite database.  They do not import the historical ``exploration`` scripts.
"""

from __future__ import annotations

import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import app.db as db_module
from app.db import connect_database, initialize_database
from app.model import (
    add_judgment,
    claim_run,
    complete_item,
    evaluate_cr01,
    finish_run,
    new_id,
    start_run,
    ts,
)
from app.testing import seed_configuration


class IndependentModelTests(unittest.TestCase):
    """Each test uses an isolated temporary database and closes it first."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory(prefix="geo-independent-")
        self.addCleanup(self.temp_dir.cleanup)
        self.db_path = Path(self.temp_dir.name) / "v0.sqlite3"
        self.db = connect_database(self.db_path)
        self.addCleanup(self.db.close)
        initialize_database(self.db)
        self.ids = seed_configuration(self.db)

    def _items(self, db: sqlite3.Connection, run_id: str) -> list[str]:
        return [
            row[0]
            for row in db.execute(
                "SELECT id FROM run_items WHERE run_id = ? ORDER BY ordinal", (run_id,)
            )
        ]

    def _complete_successful_run(
        self,
        key: str,
        initiated_offset: int,
        collected_offsets: tuple[int, int],
        finished_offset: int,
    ) -> tuple[str, list[str]]:
        run_id = start_run(self.db, self.ids, key, ts(initiated_offset))
        lease = claim_run(self.db, run_id, ts(initiated_offset + 1))
        items = self._items(self.db, run_id)
        for item_id, collected_offset in zip(items, collected_offsets):
            complete_item(
                self.db,
                item_id,
                "CAPTURED_REVIEWABLE",
                ts(collected_offset),
                "示例教师提供架子鼓课程。",
                lease_token=lease,
            )
        self.assertEqual(finish_run(self.db, run_id, ts(finished_offset)), "SUCCESS")
        return run_id, items

    def test_plan_count_and_cross_object_links_are_enforced(self) -> None:
        """A materialization mismatch and cross-object rewrites cannot pass."""
        run_id = start_run(self.db, self.ids, "independent-plan-count", ts(-300))
        lease = claim_run(self.db, run_id, ts(-280))
        items = self._items(self.db, run_id)
        for item_id in items[:2]:
            complete_item(self.db, item_id, "CAPTURED_REVIEWABLE", ts(-270), "证据", lease_token=lease)

        # A run item cannot be reassigned to another question version, and an
        # evidence artifact cannot point to another item's request attempt.
        attempt_ids = {
            item_id: self.db.execute(
                "SELECT id FROM request_attempts WHERE run_item_id = ?", (item_id,)
            ).fetchone()[0]
            for item_id in items
        }
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "UPDATE run_items SET question_version_id = ? WHERE id = ?",
                ("question_version_2_1", items[0]),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                """INSERT INTO evidence_artifacts(
                    id, run_item_id, attempt_id, storage_mode, media_type,
                    content_text, content_sha256, byte_size, captured_at,
                    reviewability_at_capture, current_availability,
                    retention_policy_snapshot_json
                ) VALUES (?, ?, ?, 'INLINE', 'text/plain', 'cross-link', 'x', 10,
                          ?, 'REVIEWABLE', 'AVAILABLE', '{}')""",
                (new_id(), items[0], attempt_ids[items[1]], ts(-250)),
            )

        # Add an extra materialized row after creation so materialized_count
        # differs from the immutable planned_question_count.  The helper must
        # reject finalization instead of treating the first two rows as the
        # whole run.
        question_id = new_id()
        version_id = new_id()
        now = ts(-240)
        with self.db:
            self.db.execute(
                "INSERT INTO questions VALUES (?, ?, 1, ?, ?)",
                (question_id, self.ids["project"], now, now),
            )
            self.db.execute(
                "INSERT INTO question_versions VALUES (?, ?, 1, ?, ?, ?)",
                (version_id, question_id, "第三个验证问题", self.ids["operator"], now),
            )
            self.db.execute(
                """INSERT INTO run_items(
                    id, run_id, question_id, question_version_id, ordinal,
                    question_text_snapshot, collection_status
                ) VALUES (?, ?, ?, ?, 3, ?, 'PENDING')""",
                (new_id(), run_id, question_id, version_id, "第三个验证问题"),
            )

        aggregate = self.db.execute(
            "SELECT planned_count, materialized_count, expected_terminal_status "
            "FROM v_run_aggregate WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        self.assertEqual(tuple(aggregate), (2, 3, None))
        with self.assertRaises(AssertionError):
            finish_run(self.db, run_id, ts(-260))
        self.assertEqual(
            self.db.execute("SELECT status FROM runs WHERE id = ?", (run_id,)).fetchone()[0],
            "RUNNING",
        )

    def test_snapshot_and_judgment_history_are_immutable(self) -> None:
        run_id, items = self._complete_successful_run(
            "independent-history", -300, (-280, -270), -260
        )
        snapshot = self.db.execute(
            "SELECT service_entity_snapshot_json FROM runs WHERE id = ?", (run_id,)
        ).fetchone()[0]
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "UPDATE runs SET service_entity_snapshot_json = ? WHERE id = ?",
                ('{"tampered":true}', run_id),
            )
        self.assertEqual(
            self.db.execute(
                "SELECT service_entity_snapshot_json FROM runs WHERE id = ?", (run_id,)
            ).fetchone()[0],
            snapshot,
        )

        judgment_id = add_judgment(
            self.db, items[0], "APPEARED", "INITIAL", self.ids["operator"], ts(-250)
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "UPDATE judgment_versions SET reason = 'rewritten' WHERE id = ?",
                (judgment_id,),
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("DELETE FROM judgment_versions WHERE id = ?", (judgment_id,))
        self.assertEqual(
            self.db.execute(
                "SELECT reason FROM judgment_versions WHERE id = ?", (judgment_id,)
            ).fetchone()[0],
            "人工核对",
        )

    def test_start_run_same_action_is_idempotent_across_real_connections(self) -> None:
        """The real start_run helper returns one ID under a two-connection race."""
        self.db.close()
        first = connect_database(self.db_path)
        second = connect_database(self.db_path)
        self.addCleanup(first.close)
        self.addCleanup(second.close)
        barrier = threading.Barrier(2)
        outcomes: list[tuple[str | None, str | None]] = []
        lock = threading.Lock()

        def call(connection: sqlite3.Connection) -> None:
            try:
                barrier.wait(timeout=5)
                result = start_run(connection, self.ids, "independent-race", ts(-100))
                with lock:
                    outcomes.append((result, None))
            except Exception as exc:  # surface any thread error in the assertion
                with lock:
                    outcomes.append((None, f"{type(exc).__name__}: {exc}"))

        threads = [
            threading.Thread(target=call, args=(first,)),
            threading.Thread(target=call, args=(second,)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)
        self.assertEqual(len(outcomes), 2, outcomes)
        self.assertTrue(all(run_id and error is None for run_id, error in outcomes), outcomes)
        self.assertEqual(outcomes[0][0], outcomes[1][0], outcomes)
        check = connect_database(self.db_path)
        self.addCleanup(check.close)
        count = check.execute(
            "SELECT count(*) FROM runs WHERE project_id = ? AND idempotency_key = ?",
            (self.ids["project"], "independent-race"),
        ).fetchone()[0]
        self.assertEqual(count, 1)

    def test_database_connection_closes_when_required_pragma_fails(self) -> None:
        """A failed connection setup must not leak its partially opened handle."""
        class TrackingConnection:
            def __init__(self) -> None:
                self.closed = False

            def execute(self, statement: str):
                if statement == "PRAGMA journal_mode = WAL":
                    raise sqlite3.OperationalError("WAL setup probe failure")
                return self

            def close(self) -> None:
                self.closed = True

        connection = TrackingConnection()
        with patch.object(db_module.sqlite3, "connect", return_value=connection):
            with self.assertRaises(sqlite3.OperationalError):
                connect_database(self.db_path)
        self.assertTrue(connection.closed)

    def _cr01_fixture(self, key: str) -> tuple[str, str, list[str], list[str], str, str]:
        baseline_run, baseline_items = self._complete_successful_run(
            f"{key}-baseline", -400, (-380, -370), -360
        )
        baseline_judgments = [
            add_judgment(
                self.db, item_id, "APPEARED", "INITIAL", self.ids["operator"], ts(-350 - index * 5)
            )
            for index, item_id in enumerate(baseline_items)
        ]
        action_at = ts(-300)
        experiment_id = new_id()
        with self.db:
            self.db.execute(
                """INSERT INTO experiments VALUES (
                    ?, ?, ?, ?, 'EXECUTED', ?, ?, ?, ?, ?, ?
                )""",
                (
                    experiment_id, self.ids["project"], baseline_run, "完善公开业务资料",
                    ts(-320), "已完善公开业务资料", action_at, self.ids["operator"],
                    ts(-320), action_at,
                ),
            )

        retest_run = start_run(self.db, self.ids, f"{key}-retest", ts(-290))
        retest_lease = claim_run(self.db, retest_run, ts(-280))
        retest_items = self._items(self.db, retest_run)
        for item_id, collected_offset in zip(retest_items, (-270, -260)):
            complete_item(
                self.db, item_id, "CAPTURED_REVIEWABLE", ts(collected_offset),
                "复测证据", lease_token=retest_lease,
            )
        finish_run(self.db, retest_run, ts(-250))
        retest_judgments = [
            add_judgment(
                self.db, item_id, "NOT_APPEARED", "INITIAL", self.ids["operator"], ts(-240 - index * 5)
            )
            for index, item_id in enumerate(retest_items)
        ]

        comparison_id = new_id()
        with self.db:
            self.db.execute(
                """INSERT INTO comparisons VALUES (
                    ?, ?, ?, ?, ?, NULL, 'COMPLETED', ?, ?, ?, ?
                )""",
                (
                    comparison_id, self.ids["project"], experiment_id, baseline_run,
                    retest_run, "待按题重算", self.ids["operator"], ts(-200), ts(-200),
                ),
            )
            for index, question_id in enumerate(("question_1", "question_2")):
                self.db.execute(
                    """INSERT INTO comparison_items VALUES (
                        ?, ?, ?, ?, ?, ?, ?, 'COMPARABLE', ?, ?, ?, 'ELIGIBLE', NULL
                    )""",
                    (
                        new_id(), comparison_id, question_id, baseline_items[index],
                        retest_items[index], baseline_judgments[index], retest_judgments[index],
                        "问题原文、范围及上下文一致", self.ids["operator"], ts(-190),
                    ),
                )
        return baseline_run, retest_run, baseline_items, retest_items, comparison_id, experiment_id

    def test_cr01_qualifies_per_question_and_applies_time_and_evidence_gates(self) -> None:
        baseline_run, retest_run, baseline_items, retest_items, comparison_id, experiment_id = self._cr01_fixture(
            "independent-cr01"
        )
        initial = evaluate_cr01(self.db, comparison_id)
        self.assertTrue(initial["eligible"], initial)
        self.assertEqual(initial["eligible_question_ids"], ["question_1", "question_2"], initial)

        # A substantive revision after the action disqualifies only that item.
        add_judgment(
            self.db, baseline_items[0], "NOT_APPEARED", "SUBSTANTIVE", self.ids["operator"], ts(-100),
            "重新识别实体后修订",
        )
        revised = evaluate_cr01(self.db, comparison_id)
        self.assertTrue(revised["eligible"], revised)
        self.assertEqual(revised["eligible_question_ids"], ["question_2"], revised)
        self.assertFalse(revised["items"][0]["eligible"], revised)
        self.assertTrue(revised["items"][1]["eligible"], revised)

        # Current evidence availability is a qualification input, but expiry
        # must not rewrite the historical collection terminal state.
        with self.db:
            self.db.execute(
                """UPDATE evidence_artifacts SET current_availability = 'EXPIRED', unavailable_at = ?
                   WHERE run_item_id = ? AND is_primary = 1""",
                (ts(-90), retest_items[1]),
            )
        expired = evaluate_cr01(self.db, comparison_id)
        self.assertFalse(expired["items"][1]["eligible"], expired)
        self.assertTrue(
            any("currently be available" in reason for reason in expired["items"][1]["reasons"]),
            expired,
        )
        self.assertEqual(
            self.db.execute(
                "SELECT collection_status FROM run_items WHERE id = ?", (retest_items[1],)
            ).fetchone()[0],
            "CAPTURED_REVIEWABLE",
        )

        # Retest before the action fails the run-level time gate.
        with self.db:
            self.db.execute(
                "UPDATE experiments SET executed_at = ?, actual_action = ? WHERE id = ?",
                (ts(-230), "错误时序测试动作", experiment_id),
            )
        before_action = evaluate_cr01(self.db, comparison_id)
        self.assertFalse(before_action["eligible"], before_action)
        self.assertFalse(before_action["run_checks"]["retest_started_after_action"], before_action)

        # An unfinished retest cannot qualify even if some item evidence exists.
        with self.db:
            self.db.execute(
                "UPDATE runs SET status = 'RUNNING', finished_at = NULL WHERE id = ?",
                (retest_run,),
            )
        unfinished = evaluate_cr01(self.db, comparison_id)
        self.assertFalse(unfinished["eligible"], unfinished)
        self.assertFalse(unfinished["run_checks"]["retest_successful"], unfinished)
        self.assertFalse(unfinished["run_checks"]["retest_finished_before_assessment"], unfinished)


if __name__ == "__main__":
    unittest.main(verbosity=2)
