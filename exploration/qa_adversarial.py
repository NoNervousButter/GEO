"""Independent adversarial regression checks for the local SQLite prototype.

The checks use the real validation helpers where a service behavior exists. A
few direct SQL statements only create controlled fixtures or attempt illegal
writes; those statements are expected to be rejected by the schema and are
reported as PASS when the documented error is raised.

This file does not modify product code or the migration.
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import threading
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate_model as vm  # noqa: E402


_OPEN_DATABASES: list[sqlite3.Connection] = []


def _require(condition: bool, detail: object = "validation condition failed") -> None:
    """Keep this compatibility regression command valid under ``python -O``."""
    if not condition:
        raise AssertionError(detail)


def new_db(directory: str, name: str) -> tuple[sqlite3.Connection, dict[str, str]]:
    path = Path(directory) / name
    db = sqlite3.connect(path, timeout=5.0, check_same_thread=False)
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(vm.SCHEMA.read_text(encoding="utf-8"))
    _OPEN_DATABASES.append(db)
    return db, vm.seed_configuration(db)


def expect_integrity(callback: Callable[[], object], fragments: tuple[str, ...]) -> None:
    try:
        callback()
    except sqlite3.IntegrityError as exc:
        message = str(exc)
        if not any(fragment in message for fragment in fragments):
            raise AssertionError(f"unexpected IntegrityError: {message!r}") from exc
    else:
        raise AssertionError("expected illegal write to be rejected")


def complete_two_item_run(
    db: sqlite3.Connection,
    ids: dict[str, str],
    key: str,
    initiated_offset: int = -200,
) -> tuple[str, list[str]]:
    run_id = vm.start_run(db, ids, key, vm.ts(initiated_offset))
    vm.claim_run(db, run_id, vm.ts(initiated_offset + 10))
    item_ids = [
        row[0]
        for row in db.execute(
            "SELECT id FROM run_items WHERE run_id = ? ORDER BY ordinal", (run_id,)
        )
    ]
    vm.complete_item(db, item_ids[0], "CAPTURED_REVIEWABLE", vm.ts(initiated_offset + 20), "教师回答")
    vm.complete_item(db, item_ids[1], "CAPTURED_REVIEWABLE", vm.ts(initiated_offset + 30), "第二题回答")
    _require(vm.finish_run(db, run_id, vm.ts(initiated_offset + 40)) == "SUCCESS")
    return run_id, item_ids


def check_missing_plan_is_not_success(directory: str) -> None:
    """Use a legal incomplete-plan fixture; do not DELETE protected run_items."""
    db, ids = new_db(directory, "aggregate.sqlite3")
    project_snapshot, entity_snapshot, scope_snapshot = vm.snapshots(db, ids)
    run_id = vm.uid("incomplete")
    with db:
        db.execute(
            """INSERT INTO runs(
                   id, project_id, initiated_by, scope_version_id, idempotency_key,
                   status, initiated_at, project_snapshot_json,
                   service_entity_snapshot_json, scope_snapshot_json,
                   planned_question_count
               ) VALUES (?, ?, ?, ?, ?, 'QUEUED', ?, ?, ?, ?, 2)""",
            (
                run_id, ids["project"], ids["operator"], ids["scope"],
                "qa-incomplete-plan", vm.ts(-20), project_snapshot,
                entity_snapshot, scope_snapshot,
            ),
        )
        db.execute(
            """INSERT INTO run_items(
                   id, run_id, question_id, question_version_id, ordinal,
                   question_text_snapshot, collection_status
               ) VALUES (?, ?, 'question_1', 'question_version_1_1', 1, ?, 'PENDING')""",
            (vm.uid("item"), run_id, "本地架子鼓老师推荐"),
        )
    aggregate = db.execute(
        """SELECT planned_count, materialized_count, expected_terminal_status
           FROM v_run_aggregate WHERE run_id = ?""",
        (run_id,),
    ).fetchone()
    _require(aggregate == (2, 1, None), aggregate)
    vm.claim_run(db, run_id, vm.ts(-10))
    try:
        vm.finish_run(db, run_id, vm.ts(-5))
    except AssertionError:
        pass
    else:
        raise AssertionError("finish_run accepted an incomplete planned question set")
    db.close()


def check_history_and_cross_links(directory: str) -> None:
    db, ids = new_db(directory, "history.sqlite3")
    run_id, item_ids = complete_two_item_run(db, ids, "qa-history")

    old_snapshot = db.execute(
        "SELECT project_snapshot_json FROM runs WHERE id = ?", (run_id,)
    ).fetchone()[0]
    expect_integrity(
        lambda: db.execute(
            "UPDATE runs SET project_snapshot_json = '{\"tampered\":true}' WHERE id = ?",
            (run_id,),
        ),
        ("run identity and snapshots are immutable",),
    )
    _require(db.execute(
        "SELECT project_snapshot_json FROM runs WHERE id = ?", (run_id,)
    ).fetchone()[0] == old_snapshot)

    # Run item identity/version rewrites are rejected by the immutable
    # identity trigger; inserts are additionally protected by the composite FK.
    expect_integrity(
        lambda: db.execute(
            "UPDATE run_items SET question_version_id = 'question_version_2_1' WHERE id = ?",
            (item_ids[0],),
        ),
        ("run item identity and snapshot are immutable",),
    )

    attempt_ids = {
        item_id: db.execute(
            "SELECT id FROM request_attempts WHERE run_item_id = ?", (item_id,)
        ).fetchone()[0]
        for item_id in item_ids
    }
    expect_integrity(
        lambda: db.execute(
            """INSERT INTO evidence_artifacts(
                   id, run_item_id, attempt_id, is_primary, storage_mode, media_type,
                   content_text, content_sha256, byte_size, captured_at,
                   reviewability_at_capture, current_availability,
                   retention_policy_snapshot_json
               ) VALUES (?, ?, ?, 0, 'INLINE', 'text/plain', 'cross-link', 'x', 10,
                         ?, 'REVIEWABLE', 'AVAILABLE', '{}')""",
            (
                vm.uid("qa-evidence"), item_ids[0], attempt_ids[item_ids[1]], vm.ts(-1)
            ),
        ),
        ("FOREIGN KEY constraint failed",),
    )

    judgment_id = vm.add_judgment(
        db, item_ids[0], "APPEARED", "INITIAL", ids["operator"], vm.ts(-3)
    )
    expect_integrity(
        lambda: db.execute(
            "UPDATE judgment_versions SET reason = 'rewritten' WHERE id = ?",
            (judgment_id,),
        ),
        ("judgment history is append-only",),
    )
    expect_integrity(
        lambda: db.execute("DELETE FROM judgment_versions WHERE id = ?", (judgment_id,)),
        ("judgment history is append-only",),
    )
    db.close()


def check_concurrent_helper_idempotency(directory: str) -> None:
    """Call vm.start_run from two real connections, not a copied algorithm."""
    setup, ids = new_db(directory, "concurrency.sqlite3")
    db_path = Path(directory) / "concurrency.sqlite3"
    setup.close()
    first = sqlite3.connect(db_path, timeout=5.0, check_same_thread=False)
    second = sqlite3.connect(db_path, timeout=5.0, check_same_thread=False)
    _OPEN_DATABASES.extend((first, second))
    for db in (first, second):
        db.execute("PRAGMA foreign_keys = ON")
    barrier = threading.Barrier(2)
    outcomes: list[tuple[str, str | None, str | None]] = []

    def worker(db: sqlite3.Connection, label: str) -> None:
        try:
            barrier.wait(timeout=3)
            outcomes.append((label, vm.start_run(db, ids, "qa-concurrent-same-action", vm.ts(-5)), None))
        except Exception as exc:  # record failure without crashing the test runner
            outcomes.append((label, None, f"{type(exc).__name__}: {exc}"))

    threads = [
        threading.Thread(target=worker, args=(first, "A")),
        threading.Thread(target=worker, args=(second, "B")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    first.close()
    second.close()
    _require(len(outcomes) == 2 and all(item[1] and item[2] is None for item in outcomes), outcomes)
    _require(outcomes[0][1] == outcomes[1][1], outcomes)
    check = sqlite3.connect(db_path)
    count = check.execute(
        "SELECT count(*) FROM runs WHERE project_id = ? AND idempotency_key = ?",
        (ids["project"], "qa-concurrent-same-action"),
    ).fetchone()[0]
    check.close()
    _require(count == 1, count)


def insert_experiment_and_comparison(
    db: sqlite3.Connection,
    ids: dict[str, str],
    baseline_run: str,
    baseline_items: list[str],
    retest_run: str,
    retest_items: list[str],
) -> tuple[str, str]:
    action_at = vm.ts(-100)
    experiment_id = vm.uid("experiment")
    with db:
        db.execute(
            """INSERT INTO experiments VALUES (
                   ?, ?, ?, ?, 'EXECUTED', ?, ?, ?, ?, ?, ?
               )""",
            (
                experiment_id, ids["project"], baseline_run, "完善公开业务资料", vm.ts(-120),
                "已完善公开业务资料", action_at, ids["operator"], vm.ts(-120), action_at,
            ),
        )
    comparison_id = vm.uid("comparison")
    with db:
        db.execute(
            """INSERT INTO comparisons VALUES (
                   ?, ?, ?, ?, ?, ?, 'COMPLETED', ?, ?, ?, ?
               )""",
            (
                comparison_id, ids["project"], experiment_id, baseline_run, retest_run,
                None, "待重新计算", ids["operator"], vm.ts(-40), vm.ts(-40),
            ),
        )
        db.execute(
            """INSERT INTO comparison_items VALUES (
                   ?, ?, 'question_1', ?, ?, ?, ?, 'COMPARABLE', ?, ?, ?, 'ELIGIBLE', NULL
               )""",
            (
                vm.uid("comparison-item"), comparison_id, baseline_items[0], retest_items[0],
                None, None, "问题原文、范围及上下文一致", ids["operator"], vm.ts(-40),
            ),
        )
    return experiment_id, comparison_id


def add_second_common_item(
    db: sqlite3.Connection,
    ids: dict[str, str],
    comparison_id: str,
    baseline_items: list[str],
    retest_items: list[str],
    retest_judgment_at: str,
) -> None:
    baseline_judgment = vm.add_judgment(
        db, baseline_items[1], "NOT_APPEARED", "INITIAL", ids["operator"], vm.ts(-130)
    )
    retest_judgment = vm.add_judgment(
        db, retest_items[1], "APPEARED", "INITIAL", ids["operator"], retest_judgment_at
    )
    with db:
        db.execute(
            """INSERT INTO comparison_items VALUES (
                   ?, ?, 'question_2', ?, ?, ?, ?, 'COMPARABLE', ?, ?, ?, 'ELIGIBLE', NULL
               )""",
            (
                vm.uid("comparison-item"), comparison_id, baseline_items[1], retest_items[1],
                baseline_judgment, retest_judgment, "问题原文、范围及上下文一致",
                ids["operator"], vm.ts(-40),
            ),
        )


def build_cr01_fixture(
    directory: str,
    name: str,
    retest_initiated_offset: int = -90,
    finish_retest: bool = True,
) -> tuple[sqlite3.Connection, dict[str, str], str, str, str]:
    db, ids = new_db(directory, name)
    baseline_run, baseline_items = complete_two_item_run(db, ids, f"{name}-baseline", -200)
    baseline_judgment = vm.add_judgment(
        db, baseline_items[0], "APPEARED", "INITIAL", ids["operator"], vm.ts(-140)
    )
    retest_run = vm.start_run(db, ids, f"{name}-retest", vm.ts(retest_initiated_offset))
    vm.claim_run(db, retest_run, vm.ts(retest_initiated_offset + 5))
    retest_items = [
        row[0]
        for row in db.execute(
            "SELECT id FROM run_items WHERE run_id = ? ORDER BY ordinal", (retest_run,)
        )
    ]
    vm.complete_item(db, retest_items[0], "CAPTURED_REVIEWABLE", vm.ts(retest_initiated_offset + 10), "教师回答")
    vm.complete_item(db, retest_items[1], "CAPTURED_REVIEWABLE", vm.ts(retest_initiated_offset + 20), "第二题回答")
    if finish_retest:
        _require(vm.finish_run(db, retest_run, vm.ts(retest_initiated_offset + 30)) == "SUCCESS")
    retest_judgment = vm.add_judgment(
        db, retest_items[0], "NOT_APPEARED", "INITIAL", ids["operator"], vm.ts(-50)
    )
    _experiment_id, comparison_id = insert_experiment_and_comparison(
        db, ids, baseline_run, baseline_items, retest_run, retest_items
    )
    with db:
        db.execute(
            """UPDATE comparison_items
               SET baseline_judgment_id = ?, retest_judgment_id = ?
               WHERE comparison_id = ?""",
            (baseline_judgment, retest_judgment, comparison_id),
        )
    add_second_common_item(
        db, ids, comparison_id, baseline_items, retest_items,
        vm.ts(retest_initiated_offset + 40),
    )
    return db, ids, baseline_items[0], retest_items[0], comparison_id


def check_cr01_evaluator(directory: str) -> None:
    db, ids, baseline_item, retest_item, comparison_id = build_cr01_fixture(
        directory, "cr01-valid"
    )
    try:
        valid = vm.evaluate_cr01(db, comparison_id)
        _require(valid["eligible"] is True, valid)
        _require(valid["eligible_question_ids"] == ["question_1", "question_2"], valid)

        # A later substantive baseline judgment invalidates this item's basis.
        vm.add_judgment(
            db, baseline_item, "NOT_APPEARED", "SUBSTANTIVE", ids["operator"], vm.ts(-30),
            "重新识别实体后修订",
        )
        revised = vm.evaluate_cr01(db, comparison_id)
        _require(revised["eligible"] is True, revised)
        _require(revised["eligible_question_ids"] == ["question_2"], revised)
        _require(any("substantive" in reason for reason in revised["items"][0]["reasons"]), revised)
        _require(revised["items"][1]["eligible"] is True, revised)
    finally:
        db.close()

    db, _ids, _baseline_item, retest_item, comparison_id = build_cr01_fixture(
        directory, "cr01-expired"
    )
    try:
        with db:
            db.execute(
                """UPDATE evidence_artifacts
                   SET current_availability = 'EXPIRED', unavailable_at = ?
                   WHERE run_item_id = ? AND is_primary = 1""",
                (vm.ts(-20), retest_item),
            )
        expired = vm.evaluate_cr01(db, comparison_id)
        _require(expired["eligible"] is True, expired)
        _require(any("must currently be available" in reason for reason in expired["items"][0]["reasons"]), expired)
        _require(expired["items"][1]["eligible"] is True, expired)
        _require(db.execute(
            "SELECT collection_status FROM run_items WHERE id = ?", (retest_item,)
        ).fetchone()[0] == "CAPTURED_REVIEWABLE")
    finally:
        db.close()

    db, _ids, _baseline_item, _retest_item, comparison_id = build_cr01_fixture(
        directory, "cr01-before-action", retest_initiated_offset=-110
    )
    try:
        before_action = vm.evaluate_cr01(db, comparison_id)
        _require(before_action["eligible"] is False, before_action)
        _require(not before_action["run_checks"]["retest_started_after_action"], before_action)
    finally:
        db.close()

    db, _ids, _baseline_item, _retest_item, comparison_id = build_cr01_fixture(
        directory, "cr01-not-finished", finish_retest=False
    )
    try:
        unfinished = vm.evaluate_cr01(db, comparison_id)
        _require(unfinished["eligible"] is False, unfinished)
        _require(not unfinished["run_checks"]["retest_successful"], unfinished)
        _require(not unfinished["run_checks"]["retest_finished_before_assessment"], unfinished)
    finally:
        db.close()

    db, _ids, _baseline_item, _retest_item, comparison_id = build_cr01_fixture(
        directory, "cr01-negative-run"
    )
    try:
        with db:
            db.execute(
                "UPDATE experiments SET status = 'PLANNED', actual_action = NULL, executed_at = NULL "
                "WHERE id = (SELECT experiment_id FROM comparisons WHERE id = ?)",
                (comparison_id,),
            )
        not_executed = vm.evaluate_cr01(db, comparison_id)
        _require(not_executed["eligible"] is False, not_executed)
        _require(not not_executed["run_checks"]["experiment_executed"], not_executed)
        _require(not_executed["eligible_question_ids"] == [], not_executed)
    finally:
        db.close()


def run_check(name: str, callback: Callable[[str], None], directory: str) -> bool:
    try:
        callback(directory)
    except Exception as exc:
        print(f"FINDING {name}: {type(exc).__name__}: {exc}")
        return False
    finally:
        while _OPEN_DATABASES:
            connection = _OPEN_DATABASES.pop()
            try:
                connection.close()
            except sqlite3.Error:
                pass
    print(f"PASS {name}")
    return True


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="geo-qa-") as directory:
        checks = [
            ("QA-AGG-01", check_missing_plan_is_not_success),
            ("QA-LINK-01/02 + QA-HIST-01/02", check_history_and_cross_links),
            ("QA-IDEMP-01", check_concurrent_helper_idempotency),
            ("CR01-QUALIFICATION", check_cr01_evaluator),
        ]
        passed = sum(run_check(name, check, directory) for name, check in checks)
        total = len(checks)
        print(f"SUMMARY: {passed}/{total} independent adversarial checks passed")
        if passed != total:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
