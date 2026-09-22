"""Local, network-free validation of the V0 persistence and recovery semantics."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent
SCHEMA = ROOT / "migrations" / "001_initial.sql"


def uid(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


def ts(offset_seconds: int = 0) -> str:
    value = datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def seed_configuration(db: sqlite3.Connection) -> dict[str, str]:
    ids = {name: uid(name) for name in ("operator", "person", "org", "project", "relation", "scope")}
    now = ts()
    db.execute("INSERT INTO operators VALUES (?, ?, ?)", (ids["operator"], "开发者", now))
    db.execute(
        "INSERT INTO entities VALUES (?, 'PERSON', ?, ?, ?, ?, ?)",
        (ids["person"], "示例教师", "teacher-example", "架子鼓教学", now, now),
    )
    db.execute(
        "INSERT INTO entities VALUES (?, 'ORGANIZATION', ?, ?, ?, ?, ?)",
        (ids["org"], "示例琴行", "studio-example", None, now, now),
    )
    db.execute(
        "INSERT INTO projects VALUES (?, ?, ?, ?, 'CONFIRMED_WITH_ALIASES', ?, ?, ?)",
        (ids["project"], ids["operator"], ids["person"], "真实项目验证", now, now, now),
    )
    db.execute(
        "INSERT INTO entity_aliases VALUES (?, ?, ?, ?, 'CONFIRMED', ?, ?, ?)",
        (uid("alias"), ids["project"], ids["person"], "示例老师", ids["operator"], now, now),
    )
    db.execute(
        "INSERT INTO entity_relationships VALUES (?, ?, ?, ?, ?, ?, 'CONFIRMED', ?, ?)",
        (
            ids["relation"], ids["project"], ids["person"], ids["org"], "TEACHES_AT",
            "教师与琴行分别记录", now, now,
        ),
    )
    db.execute(
        """INSERT INTO monitor_scope_versions
           VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, 'VERIFIED', ?, ?)""",
        (
            ids["scope"], ids["project"], "mock-provider", "mock-search-scope", "zh-CN", "CN",
            dumps({"signed_in": False}), dumps({"mode": "mock"}), now, now,
        ),
    )
    for ordinal, text in enumerate(("本地架子鼓老师推荐", "附近成人架子鼓课程"), start=1):
        question_id = f"question_{ordinal}"
        version_id = f"question_version_{ordinal}_1"
        db.execute("INSERT INTO questions VALUES (?, ?, 1, ?, ?)", (question_id, ids["project"], now, now))
        db.execute(
            "INSERT INTO question_versions VALUES (?, ?, 1, ?, ?, ?)",
            (version_id, question_id, text, ids["operator"], now),
        )
    db.commit()
    return ids


def snapshots(db: sqlite3.Connection, ids: dict[str, str]) -> tuple[str, str, str]:
    aliases = [
        row[0]
        for row in db.execute(
            """SELECT alias_text FROM entity_aliases
               WHERE project_id = ? AND entity_id = ? AND verification_status = 'CONFIRMED'
               ORDER BY alias_text""",
            (ids["project"], ids["person"]),
        )
    ]
    project = {"project_id": ids["project"], "name": "真实项目验证", "operator_id": ids["operator"]}
    entity = {
        "entity_id": ids["person"], "display_name": "示例教师", "formal_identifier": "teacher-example",
        "confirmed_aliases": aliases,
        "relationships": [{"type": "TEACHES_AT", "to_entity_id": ids["org"]}],
    }
    scope = {
        "scope_version_id": ids["scope"], "provider_key": "mock-provider",
        "access_scope_key": "mock-search-scope", "language_tag": "zh-CN", "region_code": "CN",
        "identity_context": {"signed_in": False}, "other_settings": {"mode": "mock"},
    }
    return dumps(project), dumps(entity), dumps(scope)


def start_run(db: sqlite3.Connection, ids: dict[str, str], idempotency_key: str, initiated_at: str) -> str:
    existing = db.execute(
        "SELECT id FROM runs WHERE project_id = ? AND idempotency_key = ?",
        (ids["project"], idempotency_key),
    ).fetchone()
    if existing:
        return existing[0]

    project_snapshot, entity_snapshot, scope_snapshot = snapshots(db, ids)
    questions = db.execute(
        """SELECT q.id, qv.id, qv.question_text
           FROM questions q
           JOIN question_versions qv ON qv.question_id = q.id
           WHERE q.project_id = ? AND q.enabled = 1
             AND qv.version_no = (SELECT max(v.version_no) FROM question_versions v WHERE v.question_id = q.id)
           ORDER BY q.id""",
        (ids["project"],),
    ).fetchall()
    run_id = uid("run")
    with db:
        db.execute(
            """INSERT INTO runs(
                   id, project_id, initiated_by, scope_version_id, idempotency_key, status, initiated_at,
                   project_snapshot_json, service_entity_snapshot_json, scope_snapshot_json, planned_question_count
               ) VALUES (?, ?, ?, ?, ?, 'QUEUED', ?, ?, ?, ?, ?)""",
            (
                run_id, ids["project"], ids["operator"], ids["scope"], idempotency_key, initiated_at,
                project_snapshot, entity_snapshot, scope_snapshot, len(questions),
            ),
        )
        for ordinal, (question_id, version_id, question_text) in enumerate(questions, start=1):
            db.execute(
                """INSERT INTO run_items(
                       id, run_id, question_id, question_version_id, ordinal,
                       question_text_snapshot, collection_status
                   ) VALUES (?, ?, ?, ?, ?, ?, 'PENDING')""",
                (uid("item"), run_id, question_id, version_id, ordinal, question_text),
            )
    return run_id


def claim_run(db: sqlite3.Connection, run_id: str, now: str) -> str:
    lease_token = uid("lease")
    expires = (datetime.fromisoformat(now.replace("Z", "+00:00")) + timedelta(minutes=5)).isoformat(
        timespec="milliseconds"
    ).replace("+00:00", "Z")
    with db:
        changed = db.execute(
            """UPDATE runs
               SET status = 'RUNNING', started_at = coalesce(started_at, ?), lease_token = ?,
                   lease_expires_at = ?, heartbeat_at = ?
               WHERE id = ? AND status = 'QUEUED'""",
            (now, lease_token, expires, now, run_id),
        ).rowcount
    assert changed == 1
    return lease_token


def complete_item(
    db: sqlite3.Connection,
    item_id: str,
    outcome: str,
    when: str,
    evidence_text: str | None = None,
    error_code: str | None = None,
) -> None:
    attempt_id = uid("attempt")
    current_count = db.execute("SELECT attempt_count FROM run_items WHERE id = ?", (item_id,)).fetchone()[0]
    attempt_no = current_count + 1
    with db:
        db.execute(
            "UPDATE run_items SET collection_status = 'RUNNING', attempt_count = ? WHERE id = ?",
            (attempt_no, item_id),
        )
        db.execute(
            """INSERT INTO request_attempts(
                   id, run_item_id, attempt_no, status, started_at, response_metadata_json
               ) VALUES (?, ?, ?, 'STARTED', ?, '{}')""",
            (attempt_id, item_id, attempt_no, when),
        )
        attempt_status = "SUCCEEDED" if outcome.startswith("CAPTURED") else "FAILED"
        db.execute(
            """UPDATE request_attempts
               SET status = ?, finished_at = ?, error_code = ?
               WHERE id = ?""",
            (attempt_status, when, error_code, attempt_id),
        )
        db.execute(
            """UPDATE run_items
               SET collection_status = ?, collected_at = ?, terminal_at = ?, error_code = ?
               WHERE id = ?""",
            (outcome, when if outcome.startswith("CAPTURED") else None, when, error_code, item_id),
        )
        if outcome.startswith("CAPTURED"):
            reviewability = "REVIEWABLE" if outcome == "CAPTURED_REVIEWABLE" else "UNREVIEWABLE"
            body = evidence_text or ""
            db.execute(
                """INSERT INTO evidence_artifacts(
                       id, run_item_id, attempt_id, storage_mode, media_type, content_text,
                       content_sha256, byte_size, captured_at, reviewability_at_capture,
                       current_availability, limitation_note, retention_policy_snapshot_json
                   ) VALUES (?, ?, ?, 'INLINE', 'text/plain', ?, ?, ?, ?, ?, 'AVAILABLE', ?, '{}')""",
                (
                    uid("evidence"), item_id, attempt_id, body,
                    hashlib.sha256(body.encode("utf-8")).hexdigest(), len(body.encode("utf-8")), when,
                    reviewability, None if reviewability == "REVIEWABLE" else "mock truncated response",
                ),
            )


def finish_run(db: sqlite3.Connection, run_id: str, when: str) -> str:
    expected = db.execute(
        "SELECT expected_terminal_status FROM v_run_aggregate WHERE run_id = ?", (run_id,)
    ).fetchone()[0]
    assert expected in {"SUCCESS", "PARTIAL_SUCCESS", "FAILED"}
    with db:
        db.execute(
            """UPDATE runs
               SET status = ?, finished_at = ?, lease_token = NULL, lease_expires_at = NULL
               WHERE id = ? AND status = 'RUNNING'""",
            (expected, when, run_id),
        )
    return expected


def add_judgment(
    db: sqlite3.Connection,
    item_id: str,
    status: str,
    change_kind: str,
    operator_id: str,
    when: str,
    reason: str = "人工核对",
) -> str:
    next_version = db.execute(
        "SELECT coalesce(max(version_no), 0) + 1 FROM judgment_versions WHERE run_item_id = ?", (item_id,)
    ).fetchone()[0]
    judgment_id = uid("judgment")
    with db:
        db.execute("UPDATE judgment_versions SET is_current = 0 WHERE run_item_id = ? AND is_current = 1", (item_id,))
        db.execute(
            """INSERT INTO judgment_versions(
                   id, run_item_id, version_no, judgment_status, relevance, reason,
                   entity_basis_json, change_kind, created_by, created_at, is_current
               ) VALUES (?, ?, ?, ?, 'RELEVANT', ?, ?, ?, ?, ?, 1)""",
            (
                judgment_id, item_id, next_version, status, reason,
                dumps({"formal_identifier": "teacher-example", "confirmed_aliases": ["示例老师"]}),
                change_kind, operator_id, when,
            ),
        )
    return judgment_id


def recover_expired_run(db: sqlite3.Connection, run_id: str, recovered_at: str) -> str:
    """Cost-safe recovery: never repeats an external request whose outcome is unknown."""
    with db:
        db.execute(
            """UPDATE request_attempts
               SET status = 'ABANDONED', finished_at = ?, error_category = 'PROCESS_INTERRUPTION',
                   error_code = 'OUTCOME_UNKNOWN', error_message = 'worker stopped before outcome was persisted'
               WHERE status = 'STARTED'
                 AND run_item_id IN (SELECT id FROM run_items WHERE run_id = ?)""",
            (recovered_at, run_id),
        )
        db.execute(
            """UPDATE run_items
               SET collection_status = 'FAILED', terminal_at = ?, error_code = 'OUTCOME_UNKNOWN',
                   error_message = 'worker stopped during external request; no automatic retry'
               WHERE run_id = ? AND collection_status = 'RUNNING'""",
            (recovered_at, run_id),
        )
        db.execute(
            """UPDATE run_items
               SET collection_status = 'NOT_EXECUTED', terminal_at = ?, error_code = 'RUN_INTERRUPTED',
                   error_message = 'run stopped before request started'
               WHERE run_id = ? AND collection_status = 'PENDING'""",
            (recovered_at, run_id),
        )
    return finish_run(db, run_id, recovered_at)


def assert_integrity_error(callback, expected_fragment: str) -> None:
    try:
        callback()
    except sqlite3.IntegrityError as exc:
        assert expected_fragment in str(exc), (expected_fragment, str(exc))
    else:
        raise AssertionError(f"expected IntegrityError containing {expected_fragment!r}")


def run_validation() -> None:
    with tempfile.TemporaryDirectory(prefix="geo-model-") as directory:
        db_path = Path(directory) / "validation.sqlite3"
        db = sqlite3.connect(db_path)
        db.execute("PRAGMA foreign_keys = ON")
        db.executescript(SCHEMA.read_text(encoding="utf-8"))
        ids = seed_configuration(db)

        before_action = ts(-200)
        baseline_run = start_run(db, ids, "ui-action-baseline", before_action)
        assert start_run(db, ids, "ui-action-baseline", before_action) == baseline_run
        assert_integrity_error(
            lambda: start_run(db, ids, "another-action-while-active", ts(-199)),
            "UNIQUE constraint failed: runs.project_id",
        )
        claim_run(db, baseline_run, ts(-190))
        baseline_items = db.execute(
            "SELECT id FROM run_items WHERE run_id = ? ORDER BY ordinal", (baseline_run,)
        ).fetchall()
        complete_item(db, baseline_items[0][0], "CAPTURED_REVIEWABLE", ts(-180), "示例教师提供架子鼓课程。")
        complete_item(db, baseline_items[1][0], "FAILED", ts(-170), error_code="MOCK_RATE_LIMIT")
        assert finish_run(db, baseline_run, ts(-160)) == "PARTIAL_SUCCESS"

        # Current configuration edits do not mutate the run's entity or question snapshots.
        old_entity_snapshot = db.execute(
            "SELECT service_entity_snapshot_json FROM runs WHERE id = ?", (baseline_run,)
        ).fetchone()[0]
        old_question_snapshot = db.execute(
            "SELECT question_text_snapshot FROM run_items WHERE id = ?", (baseline_items[1][0],)
        ).fetchone()[0]
        with db:
            db.execute(
                "INSERT INTO question_versions VALUES (?, 'question_2', 2, ?, ?, ?)",
                ("question_version_2_2", "修改后的新问题", ids["operator"], ts(-150)),
            )
            db.execute(
                "UPDATE entities SET display_name = ?, updated_at = ? WHERE id = ?",
                ("修改后的教师名", ts(-150), ids["person"]),
            )
        assert db.execute(
            "SELECT service_entity_snapshot_json FROM runs WHERE id = ?", (baseline_run,)
        ).fetchone()[0] == old_entity_snapshot
        assert db.execute(
            "SELECT question_text_snapshot FROM run_items WHERE id = ?", (baseline_items[1][0],)
        ).fetchone()[0] == old_question_snapshot

        baseline_judgment_at = ts(-140)
        baseline_judgment = add_judgment(
            db, baseline_items[0][0], "APPEARED", "INITIAL", ids["operator"], baseline_judgment_at
        )
        assert_integrity_error(
            lambda: add_judgment(
                db, baseline_items[1][0], "NOT_APPEARED", "INITIAL", ids["operator"], ts(-130)
            ),
            "determinate judgment requires available reviewable evidence",
        )

        experiment_id = uid("experiment")
        action_at = ts(-100)
        with db:
            db.execute(
                """INSERT INTO experiments VALUES (
                       ?, ?, ?, ?, 'EXECUTED', ?, ?, ?, ?, ?, ?
                   )""",
                (
                    experiment_id, ids["project"], baseline_run, "完善业务资料", ts(-120),
                    "已完善公开业务资料", action_at, ids["operator"], ts(-120), action_at,
                ),
            )

        retest_run = start_run(db, ids, "ui-action-retest", ts(-90))
        claim_run(db, retest_run, ts(-85))
        retest_items = db.execute(
            "SELECT id, question_id FROM run_items WHERE run_id = ? ORDER BY ordinal", (retest_run,)
        ).fetchall()
        complete_item(db, retest_items[0][0], "CAPTURED_REVIEWABLE", ts(-80), "示例教师提供架子鼓课程。")
        complete_item(db, retest_items[1][0], "CAPTURED_UNREVIEWABLE", ts(-70), "返回内容被截断")
        assert finish_run(db, retest_run, ts(-60)) == "PARTIAL_SUCCESS"
        retest_judgment = add_judgment(
            db, retest_items[0][0], "APPEARED", "INITIAL", ids["operator"], ts(-50)
        )

        # CR-01 eligibility inputs are independently queryable and retain exact basis judgments.
        baseline_summary = db.execute(
            "SELECT first_determinate_at, latest_substantive_change_at FROM v_judgment_summary WHERE run_item_id = ?",
            (baseline_items[0][0],),
        ).fetchone()
        assert baseline_summary[0] == baseline_judgment_at
        assert baseline_summary[1] is None
        assert before_action < action_at < db.execute(
            "SELECT initiated_at FROM runs WHERE id = ?", (retest_run,)
        ).fetchone()[0]
        assert db.execute(
            "SELECT collected_at FROM run_items WHERE id = ?", (retest_items[0][0],)
        ).fetchone()[0] > action_at

        comparison_id = uid("comparison")
        with db:
            db.execute(
                """INSERT INTO comparisons VALUES (
                       ?, ?, ?, ?, ?, NULL, 'COMPLETED', ?, ?, ?, ?
                   )""",
                (
                    comparison_id, ids["project"], experiment_id, baseline_run, retest_run,
                    "一题满足CR-01并由操作者确认", ids["operator"], ts(-40), ts(-40),
                ),
            )
            db.execute(
                """INSERT INTO comparison_items VALUES (
                       ?, ?, 'question_1', ?, ?, ?, ?, 'COMPARABLE', ?, ?, ?, 'ELIGIBLE', NULL
                   )""",
                (
                    uid("comparison_item"), comparison_id, baseline_items[0][0], retest_items[0][0],
                    baseline_judgment, retest_judgment, "问题原文、范围及上下文一致", ids["operator"], ts(-40),
                ),
            )

        # A later substantive baseline revision preserves first-determinate time but invalidates old basis.
        add_judgment(
            db, baseline_items[0][0], "NOT_APPEARED", "SUBSTANTIVE", ids["operator"], ts(-30),
            "重新识别实体后修订",
        )
        summary_after_revision = db.execute(
            "SELECT first_determinate_at, latest_substantive_change_at FROM v_judgment_summary WHERE run_item_id = ?",
            (baseline_items[0][0],),
        ).fetchone()
        assert summary_after_revision[0] == baseline_judgment_at
        assert summary_after_revision[1] > action_at
        assert db.execute(
            "SELECT is_current FROM judgment_versions WHERE id = ?", (baseline_judgment,)
        ).fetchone()[0] == 0

        # Expiring evidence does not rewrite the historical collection terminal status.
        with db:
            db.execute(
                """UPDATE evidence_artifacts
                   SET current_availability = 'EXPIRED', unavailable_at = ?
                   WHERE run_item_id = ? AND is_primary = 1""",
                (ts(-20), retest_items[0][0]),
            )
        assert db.execute(
            "SELECT collection_status FROM run_items WHERE id = ?", (retest_items[0][0],)
        ).fetchone()[0] == "CAPTURED_REVIEWABLE"

        # Crash recovery closes every planned item and does not retry an unknown external request.
        interrupted_run = start_run(db, ids, "ui-action-interrupted", ts(-10))
        claim_run(db, interrupted_run, ts(-9))
        interrupted_items = db.execute(
            "SELECT id FROM run_items WHERE run_id = ? ORDER BY ordinal", (interrupted_run,)
        ).fetchall()
        attempt_id = uid("attempt")
        with db:
            db.execute(
                "UPDATE run_items SET collection_status = 'RUNNING', attempt_count = 1 WHERE id = ?",
                (interrupted_items[0][0],),
            )
            db.execute(
                """INSERT INTO request_attempts(
                       id, run_item_id, attempt_no, status, started_at, response_metadata_json
                   ) VALUES (?, ?, 1, 'STARTED', ?, '{}')""",
                (attempt_id, interrupted_items[0][0], ts(-8)),
            )
        assert recover_expired_run(db, interrupted_run, ts()) == "FAILED"
        statuses = [row[0] for row in db.execute(
            "SELECT collection_status FROM run_items WHERE run_id = ? ORDER BY ordinal", (interrupted_run,)
        )]
        assert statuses == ["FAILED", "NOT_EXECUTED"]
        assert db.execute("SELECT status FROM request_attempts WHERE id = ?", (attempt_id,)).fetchone()[0] == "ABANDONED"

        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        db.close()

    print("PASS: 10 local model checks completed (no network calls, no external credentials).")


if __name__ == "__main__":
    run_validation()
