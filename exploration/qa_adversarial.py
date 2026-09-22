"""Independent adversarial checks for the frozen SQLite exploration model.

This file intentionally does not change product code or the migration.  It records
whether important invariants are enforced by the schema itself.  A finding means
the service transaction/API must enforce the invariant and cover it with tests;
it is not silently treated as a product pass.
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate_model as vm  # noqa: E402


def db_with_seed(path: Path) -> tuple[sqlite3.Connection, dict[str, str]]:
    db = sqlite3.connect(path, timeout=5.0, isolation_level=None)
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(vm.SCHEMA.read_text(encoding="utf-8"))
    ids = vm.seed_configuration(db)
    return db, ids


def check_planned_count(path: Path, ids: dict[str, str]) -> str:
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys = ON")
    run_id = vm.start_run(db, ids, "qa-planned-count", vm.ts(-20))
    vm.claim_run(db, run_id, vm.ts(-19))
    item_ids = [row[0] for row in db.execute(
        "SELECT id FROM run_items WHERE run_id = ? ORDER BY ordinal", (run_id,)
    )]
    # Simulate a partial materialization/rollback bug: the run says two planned
    # questions but only one run item survives.
    db.execute("DELETE FROM run_items WHERE id = ?", (item_ids[1],))
    vm.complete_item(db, item_ids[0], "CAPTURED_REVIEWABLE", vm.ts(-18), "可审查回答")
    row = db.execute(
        "SELECT planned_question_count FROM runs WHERE id = ?", (run_id,)
    ).fetchone()
    aggregate = db.execute(
        "SELECT planned_count, reviewable_count, expected_terminal_status "
        "FROM v_run_aggregate WHERE run_id = ?", (run_id,)
    ).fetchone()
    # The expected behavior is to refuse terminal success when the materialized
    # plan is smaller than the immutable planned count.
    if aggregate == (1, 1, "SUCCESS") and row[0] == 2:
        result = (
            "FINDING HIGH QA-AGG-01: v_run_aggregate counts existing run_items "
            "(1) instead of runs.planned_question_count (2), so a missing planned "
            "item can be reported SUCCESS."
        )
    else:
        result = f"PASS QA-AGG-01: planned={row[0]}, aggregate={aggregate!r}"
    db.close()
    return result


def check_history_and_cross_links(path: Path, ids: dict[str, str]) -> list[str]:
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys = ON")
    findings: list[str] = []
    run_id = vm.start_run(db, ids, "qa-history", vm.ts(-15))
    vm.claim_run(db, run_id, vm.ts(-14))
    item_ids = [row[0] for row in db.execute(
        "SELECT id FROM run_items WHERE run_id = ? ORDER BY ordinal", (run_id,)
    )]
    vm.complete_item(db, item_ids[0], "CAPTURED_REVIEWABLE", vm.ts(-13), "教师回答")
    vm.complete_item(db, item_ids[1], "CAPTURED_REVIEWABLE", vm.ts(-12), "第二题回答")

    old_snapshot = db.execute(
        "SELECT project_snapshot_json FROM runs WHERE id = ?", (run_id,)
    ).fetchone()[0]
    db.execute(
        "UPDATE runs SET project_snapshot_json = '{\"tampered\":true}' WHERE id = ?",
        (run_id,),
    )
    changed_snapshot = db.execute(
        "SELECT project_snapshot_json FROM runs WHERE id = ?", (run_id,)
    ).fetchone()[0]
    if changed_snapshot != old_snapshot:
        findings.append(
            "FINDING MEDIUM QA-HIST-01: run snapshot JSON is directly UPDATE-able; "
            "historical snapshot immutability is not enforced by the schema."
        )

    # Independently referenced question and question_version can be mismatched.
    question_version_2 = "question_version_2_1"
    db.execute(
        "UPDATE run_items SET question_version_id = ? WHERE id = ?",
        (question_version_2, item_ids[0]),
    )
    mismatch = db.execute(
        "SELECT question_id, question_version_id FROM run_items WHERE id = ?",
        (item_ids[0],),
    ).fetchone()
    if mismatch == ("question_1", question_version_2):
        findings.append(
            "FINDING HIGH QA-LINK-01: run_items accepts a question_version_id "
            "belonging to another question; snapshot lineage needs a composite "
            "foreign key or service-transaction check."
        )

    judgment_id = vm.add_judgment(
        db, item_ids[0], "APPEARED", "INITIAL", ids["operator"], vm.ts(-11)
    )
    db.execute("UPDATE judgment_versions SET reason = 'rewritten' WHERE id = ?", (judgment_id,))
    rewritten = db.execute(
        "SELECT reason FROM judgment_versions WHERE id = ?", (judgment_id,)
    ).fetchone()[0]
    if rewritten == "rewritten":
        findings.append(
            "FINDING MEDIUM QA-HIST-02: judgment history rows are directly UPDATE-able "
            "(and deletable when unreferenced); append-only history requires service "
            "controls or immutable-history triggers."
        )

    # Evidence can reference an attempt belonging to a different run item.
    attempt_rows = db.execute(
        "SELECT id, run_item_id FROM request_attempts WHERE run_item_id IN (?, ?) "
        "ORDER BY run_item_id", item_ids
    ).fetchall()
    if len(attempt_rows) >= 2:
        attempt_for_other_item = attempt_rows[1][0]
        db.execute(
            """INSERT INTO evidence_artifacts(
                   id, run_item_id, attempt_id, is_primary, storage_mode, media_type,
                   content_text, content_sha256, byte_size, captured_at,
                   reviewability_at_capture, current_availability,
                   retention_policy_snapshot_json
               ) VALUES (?, ?, ?, 0, 'INLINE', 'text/plain', 'cross-link', 'x', 10,
                         ?, 'REVIEWABLE', 'AVAILABLE', '{}')""",
            (vm.uid("qa-evidence"), item_ids[0], attempt_for_other_item, vm.ts(-10)),
        )
        findings.append(
            "FINDING HIGH QA-LINK-02: evidence_artifacts accepts an attempt_id from "
            "another run item; evidence-to-request lineage is not DB-enforced."
        )
    db.close()
    return findings


def check_two_connection_idempotency(path: Path, ids: dict[str, str]) -> str:
    # Exercise the database uniqueness boundary with two real connections.  The
    # application helper's SELECT-then-INSERT cannot make the loser return the
    # existing run by itself; one caller receives a constraint/lock error.
    first = sqlite3.connect(path, timeout=5.0, isolation_level=None, check_same_thread=False)
    second = sqlite3.connect(path, timeout=5.0, isolation_level=None, check_same_thread=False)
    for db in (first, second):
        db.execute("PRAGMA foreign_keys = ON")
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def worker(db: sqlite3.Connection, suffix: str) -> None:
        try:
            db.execute("BEGIN DEFERRED")
            existing = db.execute(
                "SELECT id FROM runs WHERE project_id = ? AND idempotency_key = ?",
                (ids["project"], "qa-concurrent-same-action"),
            ).fetchone()
            assert existing is None
            barrier.wait(timeout=3)
            run_id = vm.uid("run")
            now = vm.ts(-5)
            project_snapshot, entity_snapshot, scope_snapshot = vm.snapshots(db, ids)
            db.execute(
                """INSERT INTO runs(
                       id, project_id, initiated_by, scope_version_id, idempotency_key,
                       status, initiated_at, project_snapshot_json,
                       service_entity_snapshot_json, scope_snapshot_json,
                       planned_question_count
                   ) VALUES (?, ?, ?, ?, ?, 'QUEUED', ?, ?, ?, ?, 2)""",
                (
                    run_id, ids["project"], ids["operator"], ids["scope"],
                    "qa-concurrent-same-action", now, project_snapshot,
                    entity_snapshot, scope_snapshot,
                ),
            )
            db.commit()
            outcomes.append(f"{suffix}:COMMITTED:{run_id}")
        except Exception as exc:  # deliberately record loser behavior
            try:
                db.rollback()
            except sqlite3.Error:
                pass
            outcomes.append(f"{suffix}:{type(exc).__name__}:{exc}")

    threads = [
        threading.Thread(target=worker, args=(first, "A")),
        threading.Thread(target=worker, args=(second, "B")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    first.close()
    second.close()
    final_db = sqlite3.connect(path)
    count = final_db.execute(
        "SELECT count(*) FROM runs WHERE idempotency_key = 'qa-concurrent-same-action'"
    ).fetchone()[0]
    final_db.close()
    if count == 1 and any("OperationalError" in item or "IntegrityError" in item for item in outcomes):
        return (
            "FINDING MEDIUM QA-IDEMP-01: two connections leave one run, but the losing "
            f"caller gets an unhandled database outcome ({outcomes!r}); service logic "
            "must map the race to the existing run and never blindly retry an unknown "
            "external request."
        )
    return f"PASS QA-IDEMP-01: count={count}, outcomes={outcomes!r}"


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="geo-qa-") as directory:
        path = Path(directory) / "qa-aggregate.sqlite3"
        db, ids = db_with_seed(path)
        db.close()
        results = [check_planned_count(path, ids)]
        path_history = Path(directory) / "qa-history.sqlite3"
        db_history, ids_history = db_with_seed(path_history)
        db_history.close()
        results.extend(check_history_and_cross_links(path_history, ids_history))
        # Use a separate DB because the previous checks intentionally mutate history.
        path2 = Path(directory) / "qa-concurrency.sqlite3"
        db2, ids2 = db_with_seed(path2)
        db2.close()
        results.append(check_two_connection_idempotency(path2, ids2))
        for result in results:
            print(result)


if __name__ == "__main__":
    main()
