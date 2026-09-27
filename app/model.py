"""Reusable, network-free V0 persistence and rule services.

The functions in this module are deliberately independent of HTTP and provider
adapters.  They are the single implementation used by the local validation
entry points and by the formal unit tests.  ``exploration/validate_model.py``
is only a compatibility wrapper.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone


def new_id() -> str:
    """Return the UUIDv4 string used by formal application records."""
    return str(uuid.uuid4())


def ts(offset_seconds: int = 0) -> str:
    value = datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)
    return value.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def dumps(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def build_snapshots(db: sqlite3.Connection, ids: dict[str, str]) -> tuple[str, str, str]:
    """Read the current configuration into immutable run snapshot payloads."""
    project_row = db.execute(
        "SELECT id, name, operator_id, service_entity_id FROM projects WHERE id = ?",
        (ids["project"],),
    ).fetchone()
    entity_row = db.execute(
        "SELECT id, display_name, formal_identifier, business_context FROM entities WHERE id = ?",
        (ids["person"],),
    ).fetchone()
    scope_row = db.execute(
        """SELECT id, provider_key, access_scope_key, language_tag, region_code,
                  identity_context_json, other_settings_json
           FROM monitor_scope_versions WHERE id = ?""",
        (ids["scope"],),
    ).fetchone()
    if project_row is None or entity_row is None or scope_row is None:
        raise ValueError("run configuration references missing project, entity, or scope")
    aliases = [row[0] for row in db.execute(
        """SELECT alias_text FROM entity_aliases
           WHERE project_id = ? AND entity_id = ? AND verification_status = 'CONFIRMED'
           ORDER BY alias_text""", (ids["project"], ids["person"])
    )]
    relationships = [
        {"type": row[0], "to_entity_id": row[1], "description": row[2]}
        for row in db.execute(
            """SELECT relationship_type, to_entity_id, description
               FROM entity_relationships
               WHERE project_id = ? AND from_entity_id = ? AND verification_status = 'CONFIRMED'
               ORDER BY id""", (ids["project"], ids["person"])
        )
    ]
    project = {"project_id": project_row[0], "name": project_row[1], "operator_id": project_row[2]}
    entity = {
        "entity_id": entity_row[0], "display_name": entity_row[1],
        "formal_identifier": entity_row[2], "business_context": entity_row[3],
        "confirmed_aliases": aliases, "relationships": relationships,
    }
    scope = {
        "scope_version_id": scope_row[0], "provider_key": scope_row[1],
        "access_scope_key": scope_row[2], "language_tag": scope_row[3],
        "region_code": scope_row[4], "identity_context_json": scope_row[5],
        "other_settings_json": scope_row[6],
    }
    return dumps(project), dumps(entity), dumps(scope)


def start_run(db: sqlite3.Connection, ids: dict[str, str], idempotency_key: str, initiated_at: str) -> str:
    """Create one immutable planned run and map idempotency races to its winner.

    BEGIN IMMEDIATE serializes the short create transaction before the initial
    idempotency lookup.  A second connection therefore waits for the winner to
    commit, reads the existing row, and returns its ID without attempting a
    second external run.  A different key still reaches the partial unique
    index for the one-active-run rule and keeps that integrity error visible.
    """
    try:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT id FROM runs WHERE project_id = ? AND idempotency_key = ?",
            (ids["project"], idempotency_key),
        ).fetchone()
        if existing:
            db.commit()
            return existing[0]

        project_snapshot, entity_snapshot, scope_snapshot = build_snapshots(db, ids)
        questions = db.execute(
            """SELECT q.id, qv.id, qv.question_text
               FROM questions q
               JOIN question_versions qv ON qv.question_id = q.id
               WHERE q.project_id = ? AND q.enabled = 1
                 AND qv.version_no = (SELECT max(v.version_no) FROM question_versions v WHERE v.question_id = q.id)
               ORDER BY q.id""",
            (ids["project"],),
        ).fetchall()
        if not questions:
            raise ValueError("run requires at least one enabled question")

        run_id = new_id()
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
                (new_id(), run_id, question_id, version_id, ordinal, question_text),
            )
        db.commit()
        return run_id
    except sqlite3.IntegrityError:
        db.rollback()
        existing = db.execute(
            "SELECT id FROM runs WHERE project_id = ? AND idempotency_key = ?",
            (ids["project"], idempotency_key),
        ).fetchone()
        if existing:
            return existing[0]
        raise
    except Exception:
        db.rollback()
        raise


def evaluate_cr01(db: sqlite3.Connection, comparison_id: str) -> dict[str, object]:
    """Recompute current CR-01 eligibility from persisted facts.

    This is a narrow qualification helper, not an automatic closure decision.
    It reports each comparison question independently so one invalid question
    does not disqualify other eligible common questions.
    """
    comparison = db.execute(
        """SELECT c.project_id, c.experiment_id, c.baseline_run_id, c.retest_run_id,
                  c.evaluated_at, e.status, e.baseline_run_id, e.executed_at,
                  base.project_id, base.status, base.finished_at,
                  retest.project_id, retest.status, retest.initiated_at, retest.finished_at
           FROM comparisons c
           JOIN experiments e ON e.id = c.experiment_id
           JOIN runs base ON base.id = c.baseline_run_id
           JOIN runs retest ON retest.id = c.retest_run_id
           WHERE c.id = ?""",
        (comparison_id,),
    ).fetchone()
    if comparison is None:
        raise ValueError(f"unknown comparison: {comparison_id}")

    (
        project_id, experiment_id, baseline_run_id, retest_run_id, evaluated_at,
        experiment_status, experiment_baseline_run_id, executed_at,
        baseline_project_id, baseline_status, baseline_finished_at,
        retest_project_id, retest_status, retest_initiated_at, retest_finished_at,
    ) = comparison
    run_checks = {
        "experiment_executed": experiment_status == "EXECUTED" and executed_at is not None,
        "baseline_matches_experiment": experiment_baseline_run_id == baseline_run_id,
        "same_project": (
            baseline_project_id == project_id == retest_project_id
        ),
        "baseline_successful": baseline_status in {"SUCCESS", "PARTIAL_SUCCESS"},
        "baseline_finished_before_action": (
            baseline_finished_at is not None and executed_at is not None
            and baseline_finished_at < executed_at
        ),
        "retest_started_after_action": (
            retest_initiated_at is not None and executed_at is not None
            and retest_initiated_at > executed_at
        ),
        "retest_successful": retest_status in {"SUCCESS", "PARTIAL_SUCCESS"},
        "retest_finished_before_assessment": (
            retest_finished_at is not None and evaluated_at is not None
            and retest_finished_at <= evaluated_at
        ),
    }
    run_ready = all(run_checks.values())

    item_rows = db.execute(
        """SELECT ci.id, ci.question_id, ci.baseline_run_item_id, ci.retest_run_item_id,
                  ci.baseline_judgment_id, ci.retest_judgment_id, ci.comparability,
                  base.question_id, base.question_text_snapshot, base.collection_status,
                  base.collected_at, retest.question_id, retest.question_text_snapshot,
                  retest.collection_status, retest.collected_at,
                  base_summary.first_determinate_at,
                  base_summary.latest_substantive_change_at,
                  base_current.id, base_current.judgment_status,
                  retest_current.id, retest_current.judgment_status,
                  EXISTS (
                      SELECT 1 FROM evidence_artifacts ea
                      WHERE ea.run_item_id = base.id AND ea.is_primary = 1
                        AND ea.reviewability_at_capture = 'REVIEWABLE'
                        AND ea.current_availability = 'AVAILABLE'
                  ),
                  EXISTS (
                      SELECT 1 FROM evidence_artifacts ea
                      WHERE ea.run_item_id = retest.id AND ea.is_primary = 1
                        AND ea.reviewability_at_capture = 'REVIEWABLE'
                        AND ea.current_availability = 'AVAILABLE'
                  )
           FROM comparison_items ci
           JOIN run_items base ON base.id = ci.baseline_run_item_id
           JOIN run_items retest ON retest.id = ci.retest_run_item_id
           LEFT JOIN v_judgment_summary base_summary ON base_summary.run_item_id = base.id
           LEFT JOIN judgment_versions base_current
             ON base_current.run_item_id = base.id AND base_current.is_current = 1
           LEFT JOIN judgment_versions retest_current
             ON retest_current.run_item_id = retest.id AND retest_current.is_current = 1
           WHERE ci.comparison_id = ?
           ORDER BY ci.question_id""",
        (comparison_id,),
    ).fetchall()

    items: list[dict[str, object]] = []
    for row in item_rows:
        (
            item_id, question_id, baseline_item_id, retest_item_id,
            baseline_judgment_id, retest_judgment_id, comparability,
            baseline_question_id, baseline_text, baseline_collection_status,
            baseline_collected_at, retest_question_id, retest_text,
            retest_collection_status, retest_collected_at,
            first_determinate_at, latest_substantive_change_at,
            baseline_current_id, baseline_current_status,
            retest_current_id, retest_current_status,
            baseline_evidence_available, retest_evidence_available,
        ) = row
        reasons: list[str] = []
        if not run_ready:
            reasons.append("run-level CR-01 preconditions are not satisfied")
        if baseline_question_id != question_id or retest_question_id != question_id:
            reasons.append("question is not common to both runs")
        if baseline_text != retest_text:
            reasons.append("question text snapshots differ")
        if baseline_collection_status != "CAPTURED_REVIEWABLE" or retest_collection_status != "CAPTURED_REVIEWABLE":
            reasons.append("both items must have reviewable collection status")
        if not baseline_evidence_available or not retest_evidence_available:
            reasons.append("both primary evidences must currently be available")
        if (
            baseline_collected_at is None or executed_at is None or baseline_collected_at >= executed_at
            or retest_collected_at is None or retest_collected_at <= executed_at
        ):
            reasons.append("item collection times do not bracket the action")
        if first_determinate_at is None or executed_at is None or first_determinate_at >= executed_at:
            reasons.append("baseline determination was not made before the action")
        if baseline_current_status not in {"APPEARED", "NOT_APPEARED"} or retest_current_status not in {"APPEARED", "NOT_APPEARED"}:
            reasons.append("both current judgments must be determinate")
        if comparability != "COMPARABLE":
            reasons.append("item is not marked comparable")
        if baseline_current_id != baseline_judgment_id or retest_current_id != retest_judgment_id:
            reasons.append("comparison must reference both current judgment versions")
        if latest_substantive_change_at is not None and executed_at is not None and latest_substantive_change_at > executed_at:
            reasons.append("baseline has a substantive judgment revision after the action")
        items.append({
            "comparison_item_id": item_id,
            "question_id": question_id,
            "eligible": not reasons,
            "reasons": reasons,
        })

    eligible_question_ids = [item["question_id"] for item in items if item["eligible"]]
    return {
        "eligible": bool(run_ready and eligible_question_ids),
        "run_checks": run_checks,
        "items": items,
        "eligible_question_ids": eligible_question_ids,
        "experiment_id": experiment_id,
        "comparison_id": comparison_id,
    }


def claim_run(db: sqlite3.Connection, run_id: str, now: str) -> str:
    lease_token = new_id()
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
    if changed != 1:
        raise RuntimeError(f"run {run_id!r} is not queued or does not exist")
    return lease_token


def heartbeat_run(
    db: sqlite3.Connection,
    run_id: str,
    lease_token: str,
    now: str,
    lease_seconds: int = 300,
) -> None:
    """Extend a worker lease only when the caller still owns it."""
    if lease_seconds <= 0:
        raise ValueError("lease_seconds must be positive")
    expires = (
        datetime.fromisoformat(now.replace("Z", "+00:00"))
        + timedelta(seconds=lease_seconds)
    ).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    with db:
        changed = db.execute(
            """UPDATE runs
               SET heartbeat_at = ?, lease_expires_at = ?
               WHERE id = ? AND status = 'RUNNING' AND lease_token = ?""",
            (now, expires, run_id, lease_token),
        ).rowcount
    if changed != 1:
        raise RuntimeError(f"worker lease is no longer owned for run {run_id!r}")


def complete_item(
    db: sqlite3.Connection,
    item_id: str,
    outcome: str,
    when: str,
    evidence_text: str | None = None,
    error_code: str | None = None,
    lease_token: str | None = None,
) -> None:
    valid_outcomes = {"CAPTURED_REVIEWABLE", "CAPTURED_UNREVIEWABLE", "FAILED"}
    if outcome not in valid_outcomes:
        raise ValueError(f"unsupported terminal collection outcome: {outcome}")
    item_row = db.execute(
        """SELECT ri.run_id, ri.collection_status, r.status, r.lease_token
           FROM run_items ri JOIN runs r ON r.id = ri.run_id WHERE ri.id = ?""",
        (item_id,),
    ).fetchone()
    if item_row is None:
        raise ValueError(f"unknown run item: {item_id}")
    run_id, collection_status, run_status, current_lease = item_row
    if run_status != "RUNNING" or collection_status != "PENDING":
        raise RuntimeError(f"run item {item_id!r} is not pending in a running run")
    if lease_token is not None and current_lease != lease_token:
        raise RuntimeError(f"worker lease is no longer owned for run item {item_id!r}")
    attempt_id = new_id()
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
                    new_id(), item_id, attempt_id, body,
                    hashlib.sha256(body.encode("utf-8")).hexdigest(), len(body.encode("utf-8")), when,
                    reviewability, None if reviewability == "REVIEWABLE" else "mock truncated response",
                ),
            )


def finish_run(db: sqlite3.Connection, run_id: str, when: str) -> str:
    aggregate = db.execute(
        "SELECT expected_terminal_status FROM v_run_aggregate WHERE run_id = ?", (run_id,)
    ).fetchone()
    if aggregate is None:
        raise ValueError(f"run {run_id!r} has no materialized run items")
    expected = aggregate[0]
    if expected not in {"SUCCESS", "PARTIAL_SUCCESS", "FAILED"}:
        # An incomplete plan is a caller/invariant violation.  Keep the
        # explicit exception type used by the historical validation harness;
        # unlike ``assert`` this remains active under ``python -O``.
        raise AssertionError(f"run {run_id!r} still has non-terminal or incomplete items")
    with db:
        changed = db.execute(
            """UPDATE runs
               SET status = ?, finished_at = ?, lease_token = NULL, lease_expires_at = NULL
               WHERE id = ? AND status = 'RUNNING'""",
            (expected, when, run_id),
        ).rowcount
    if changed != 1:
        raise RuntimeError(f"run {run_id!r} is not running")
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
    judgment_id = new_id()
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


