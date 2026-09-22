PRAGMA foreign_keys = ON;

CREATE TABLE schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE operators (
    id TEXT PRIMARY KEY,
    display_name TEXT NOT NULL CHECK (length(trim(display_name)) > 0),
    created_at TEXT NOT NULL
);

CREATE TABLE entities (
    id TEXT PRIMARY KEY,
    entity_type TEXT NOT NULL CHECK (entity_type IN ('PERSON', 'ORGANIZATION', 'BRAND', 'BUSINESS', 'OTHER')),
    display_name TEXT NOT NULL CHECK (length(trim(display_name)) > 0),
    formal_identifier TEXT,
    business_context TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE projects (
    id TEXT PRIMARY KEY,
    operator_id TEXT NOT NULL REFERENCES operators(id) ON DELETE RESTRICT,
    service_entity_id TEXT NOT NULL REFERENCES entities(id) ON DELETE RESTRICT,
    name TEXT NOT NULL CHECK (length(trim(name)) > 0),
    alias_review_status TEXT NOT NULL DEFAULT 'PENDING'
        CHECK (alias_review_status IN ('PENDING', 'CONFIRMED_NONE', 'CONFIRMED_WITH_ALIASES')),
    alias_reviewed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (
        (alias_review_status = 'PENDING' AND alias_reviewed_at IS NULL)
        OR (alias_review_status <> 'PENDING' AND alias_reviewed_at IS NOT NULL)
    )
);

CREATE TABLE entity_aliases (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    entity_id TEXT NOT NULL REFERENCES entities(id) ON DELETE RESTRICT,
    alias_text TEXT NOT NULL CHECK (length(trim(alias_text)) > 0),
    verification_status TEXT NOT NULL CHECK (verification_status IN ('PENDING', 'CONFIRMED', 'REJECTED')),
    verified_by TEXT REFERENCES operators(id) ON DELETE RESTRICT,
    verified_at TEXT,
    created_at TEXT NOT NULL,
    CHECK (
        (verification_status = 'PENDING' AND verified_at IS NULL)
        OR (verification_status <> 'PENDING' AND verified_at IS NOT NULL)
    ),
    UNIQUE (project_id, entity_id, alias_text)
);

CREATE TABLE entity_relationships (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    from_entity_id TEXT NOT NULL REFERENCES entities(id) ON DELETE RESTRICT,
    to_entity_id TEXT NOT NULL REFERENCES entities(id) ON DELETE RESTRICT,
    relationship_type TEXT NOT NULL CHECK (length(trim(relationship_type)) > 0),
    description TEXT,
    verification_status TEXT NOT NULL CHECK (verification_status IN ('PENDING', 'CONFIRMED', 'REJECTED')),
    verified_at TEXT,
    created_at TEXT NOT NULL,
    CHECK (from_entity_id <> to_entity_id),
    CHECK (
        (verification_status = 'PENDING' AND verified_at IS NULL)
        OR (verification_status <> 'PENDING' AND verified_at IS NOT NULL)
    )
);

CREATE TABLE monitor_scope_versions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    version_no INTEGER NOT NULL CHECK (version_no > 0),
    provider_key TEXT NOT NULL CHECK (length(trim(provider_key)) > 0),
    access_scope_key TEXT NOT NULL CHECK (length(trim(access_scope_key)) > 0),
    language_tag TEXT,
    region_code TEXT,
    identity_context_json TEXT NOT NULL DEFAULT '{}',
    other_settings_json TEXT NOT NULL DEFAULT '{}',
    verification_status TEXT NOT NULL CHECK (verification_status IN ('PENDING', 'VERIFIED', 'REJECTED')),
    verified_at TEXT,
    created_at TEXT NOT NULL,
    CHECK (json_valid(identity_context_json)),
    CHECK (json_valid(other_settings_json)),
    CHECK (
        (verification_status = 'VERIFIED' AND verified_at IS NOT NULL)
        OR verification_status <> 'VERIFIED'
    ),
    UNIQUE (project_id, version_no),
    UNIQUE (project_id, id)
);

CREATE TABLE questions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    enabled INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE question_versions (
    id TEXT PRIMARY KEY,
    question_id TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
    version_no INTEGER NOT NULL CHECK (version_no > 0),
    question_text TEXT NOT NULL CHECK (length(trim(question_text)) > 0),
    created_by TEXT NOT NULL REFERENCES operators(id) ON DELETE RESTRICT,
    created_at TEXT NOT NULL,
    UNIQUE (question_id, version_no),
    UNIQUE (question_id, id)
);

CREATE TABLE runs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
    initiated_by TEXT NOT NULL REFERENCES operators(id) ON DELETE RESTRICT,
    scope_version_id TEXT NOT NULL,
    idempotency_key TEXT NOT NULL CHECK (length(trim(idempotency_key)) > 0),
    status TEXT NOT NULL CHECK (status IN ('QUEUED', 'RUNNING', 'SUCCESS', 'PARTIAL_SUCCESS', 'FAILED')),
    initiated_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    lease_token TEXT,
    lease_expires_at TEXT,
    heartbeat_at TEXT,
    project_snapshot_json TEXT NOT NULL,
    service_entity_snapshot_json TEXT NOT NULL,
    scope_snapshot_json TEXT NOT NULL,
    planned_question_count INTEGER NOT NULL CHECK (planned_question_count > 0),
    failure_summary TEXT,
    CHECK (json_valid(project_snapshot_json)),
    CHECK (json_valid(service_entity_snapshot_json)),
    CHECK (json_valid(scope_snapshot_json)),
    CHECK (
        (status IN ('QUEUED', 'RUNNING') AND finished_at IS NULL)
        OR (status IN ('SUCCESS', 'PARTIAL_SUCCESS', 'FAILED') AND finished_at IS NOT NULL)
    ),
    UNIQUE (project_id, idempotency_key),
    UNIQUE (id, project_id),
    FOREIGN KEY (project_id, scope_version_id)
        REFERENCES monitor_scope_versions(project_id, id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX ux_runs_one_active_per_project
    ON runs(project_id)
    WHERE status IN ('QUEUED', 'RUNNING');

CREATE TABLE run_items (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE RESTRICT,
    question_id TEXT NOT NULL REFERENCES questions(id) ON DELETE RESTRICT,
    question_version_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL CHECK (ordinal > 0),
    question_text_snapshot TEXT NOT NULL CHECK (length(trim(question_text_snapshot)) > 0),
    collection_status TEXT NOT NULL CHECK (
        collection_status IN (
            'PENDING', 'RUNNING', 'CAPTURED_REVIEWABLE', 'CAPTURED_UNREVIEWABLE', 'FAILED', 'NOT_EXECUTED'
        )
    ),
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    collected_at TEXT,
    terminal_at TEXT,
    error_code TEXT,
    error_message TEXT,
    CHECK (
        (collection_status IN ('PENDING', 'RUNNING') AND terminal_at IS NULL)
        OR (collection_status IN ('CAPTURED_REVIEWABLE', 'CAPTURED_UNREVIEWABLE', 'FAILED', 'NOT_EXECUTED') AND terminal_at IS NOT NULL)
    ),
    CHECK (
        (collection_status IN ('CAPTURED_REVIEWABLE', 'CAPTURED_UNREVIEWABLE') AND collected_at IS NOT NULL)
        OR collection_status NOT IN ('CAPTURED_REVIEWABLE', 'CAPTURED_UNREVIEWABLE')
    ),
    UNIQUE (run_id, question_id),
    UNIQUE (run_id, ordinal),
    FOREIGN KEY (question_id, question_version_id)
        REFERENCES question_versions(question_id, id) ON DELETE RESTRICT
);

CREATE TRIGGER trg_run_item_matches_project
BEFORE INSERT ON run_items
FOR EACH ROW
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM runs r
        JOIN questions q ON q.id = NEW.question_id
        WHERE r.id = NEW.run_id AND q.project_id = r.project_id
    ) THEN RAISE(ABORT, 'run item question must belong to run project') END;
END;

CREATE TRIGGER trg_run_snapshots_immutable
BEFORE UPDATE OF
    project_id, initiated_by, scope_version_id, idempotency_key, initiated_at,
    project_snapshot_json, service_entity_snapshot_json, scope_snapshot_json,
    planned_question_count
ON runs
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'run identity and snapshots are immutable');
END;

CREATE TRIGGER trg_runs_no_delete
BEFORE DELETE ON runs
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'runs are historical and cannot be deleted');
END;

CREATE TRIGGER trg_run_item_identity_immutable
BEFORE UPDATE OF run_id, question_id, question_version_id, ordinal, question_text_snapshot
ON run_items
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'run item identity and snapshot are immutable');
END;

CREATE TRIGGER trg_run_items_no_delete
BEFORE DELETE ON run_items
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'run items are historical and cannot be deleted');
END;

CREATE TABLE request_attempts (
    id TEXT PRIMARY KEY,
    run_item_id TEXT NOT NULL REFERENCES run_items(id) ON DELETE RESTRICT,
    attempt_no INTEGER NOT NULL CHECK (attempt_no > 0),
    status TEXT NOT NULL CHECK (status IN ('STARTED', 'SUCCEEDED', 'FAILED', 'ABANDONED')),
    started_at TEXT NOT NULL,
    finished_at TEXT,
    provider_request_id TEXT,
    error_category TEXT,
    error_code TEXT,
    error_message TEXT,
    response_metadata_json TEXT NOT NULL DEFAULT '{}',
    usage_json TEXT,
    observed_cost_micros INTEGER CHECK (observed_cost_micros IS NULL OR observed_cost_micros >= 0),
    CHECK (json_valid(response_metadata_json)),
    CHECK (usage_json IS NULL OR json_valid(usage_json)),
    CHECK (
        (status = 'STARTED' AND finished_at IS NULL)
        OR (status <> 'STARTED' AND finished_at IS NOT NULL)
    ),
    UNIQUE (run_item_id, attempt_no),
    UNIQUE (run_item_id, id)
);

CREATE TABLE evidence_artifacts (
    id TEXT PRIMARY KEY,
    run_item_id TEXT NOT NULL REFERENCES run_items(id) ON DELETE RESTRICT,
    attempt_id TEXT NOT NULL,
    is_primary INTEGER NOT NULL DEFAULT 1 CHECK (is_primary IN (0, 1)),
    storage_mode TEXT NOT NULL CHECK (storage_mode IN ('INLINE', 'LOCATOR_ONLY', 'REDACTED')),
    media_type TEXT,
    content_text TEXT,
    locator TEXT,
    content_sha256 TEXT,
    byte_size INTEGER CHECK (byte_size IS NULL OR byte_size >= 0),
    captured_at TEXT NOT NULL,
    reviewability_at_capture TEXT NOT NULL CHECK (reviewability_at_capture IN ('REVIEWABLE', 'UNREVIEWABLE')),
    current_availability TEXT NOT NULL CHECK (current_availability IN ('AVAILABLE', 'EXPIRED', 'REVOKED', 'DELETED')),
    expires_at TEXT,
    unavailable_at TEXT,
    limitation_note TEXT,
    retention_policy_snapshot_json TEXT NOT NULL DEFAULT '{}',
    CHECK (json_valid(retention_policy_snapshot_json)),
    CHECK (
        (storage_mode = 'INLINE' AND content_text IS NOT NULL)
        OR (storage_mode = 'LOCATOR_ONLY' AND locator IS NOT NULL)
        OR storage_mode = 'REDACTED'
    ),
    CHECK (
        (current_availability = 'AVAILABLE' AND unavailable_at IS NULL)
        OR (current_availability <> 'AVAILABLE' AND unavailable_at IS NOT NULL)
    ),
    FOREIGN KEY (run_item_id, attempt_id)
        REFERENCES request_attempts(run_item_id, id) ON DELETE RESTRICT
);

CREATE UNIQUE INDEX ux_evidence_primary_per_item
    ON evidence_artifacts(run_item_id)
    WHERE is_primary = 1;

CREATE TABLE judgment_versions (
    id TEXT PRIMARY KEY,
    run_item_id TEXT NOT NULL REFERENCES run_items(id) ON DELETE RESTRICT,
    version_no INTEGER NOT NULL CHECK (version_no > 0),
    judgment_status TEXT NOT NULL CHECK (judgment_status IN ('APPEARED', 'NOT_APPEARED', 'UNDETERMINED')),
    relevance TEXT CHECK (relevance IS NULL OR relevance IN ('RELEVANT', 'NOT_RELEVANT', 'UNCLEAR')),
    reason TEXT,
    entity_basis_json TEXT,
    change_kind TEXT NOT NULL CHECK (change_kind IN ('INITIAL', 'EXPLANATORY', 'SUBSTANTIVE')),
    created_by TEXT NOT NULL REFERENCES operators(id) ON DELETE RESTRICT,
    created_at TEXT NOT NULL,
    is_current INTEGER NOT NULL CHECK (is_current IN (0, 1)),
    CHECK (entity_basis_json IS NULL OR json_valid(entity_basis_json)),
    CHECK (judgment_status <> 'UNDETERMINED' OR length(trim(coalesce(reason, ''))) > 0),
    CHECK (judgment_status = 'UNDETERMINED' OR entity_basis_json IS NOT NULL),
    UNIQUE (run_item_id, version_no)
);

CREATE UNIQUE INDEX ux_judgment_one_current_per_item
    ON judgment_versions(run_item_id)
    WHERE is_current = 1;

CREATE TRIGGER trg_judgment_sequential_version
BEFORE INSERT ON judgment_versions
FOR EACH ROW
BEGIN
    SELECT CASE WHEN NEW.version_no <> (
        SELECT coalesce(max(version_no), 0) + 1
        FROM judgment_versions
        WHERE run_item_id = NEW.run_item_id
    ) THEN RAISE(ABORT, 'judgment version must be sequential') END;
END;

CREATE TRIGGER trg_judgment_determinate_requires_available_evidence
BEFORE INSERT ON judgment_versions
FOR EACH ROW
WHEN NEW.judgment_status IN ('APPEARED', 'NOT_APPEARED')
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM run_items ri
        JOIN evidence_artifacts ea ON ea.run_item_id = ri.id
        WHERE ri.id = NEW.run_item_id
          AND ri.collection_status = 'CAPTURED_REVIEWABLE'
          AND ea.is_primary = 1
          AND ea.reviewability_at_capture = 'REVIEWABLE'
          AND ea.current_availability = 'AVAILABLE'
    ) THEN RAISE(ABORT, 'determinate judgment requires available reviewable evidence') END;
END;

CREATE TRIGGER trg_judgment_history_update_guard
BEFORE UPDATE ON judgment_versions
FOR EACH ROW
WHEN NOT (
    OLD.is_current = 1 AND NEW.is_current = 0
    AND NEW.id IS OLD.id
    AND NEW.run_item_id IS OLD.run_item_id
    AND NEW.version_no IS OLD.version_no
    AND NEW.judgment_status IS OLD.judgment_status
    AND NEW.relevance IS OLD.relevance
    AND NEW.reason IS OLD.reason
    AND NEW.entity_basis_json IS OLD.entity_basis_json
    AND NEW.change_kind IS OLD.change_kind
    AND NEW.created_by IS OLD.created_by
    AND NEW.created_at IS OLD.created_at
)
BEGIN
    SELECT RAISE(ABORT, 'judgment history is append-only');
END;

CREATE TRIGGER trg_judgment_history_no_delete
BEFORE DELETE ON judgment_versions
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'judgment history is append-only');
END;

CREATE TABLE experiments (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
    baseline_run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE RESTRICT,
    planned_action TEXT NOT NULL CHECK (length(trim(planned_action)) > 0),
    status TEXT NOT NULL CHECK (status IN ('PLANNED', 'EXECUTED', 'NOT_EXECUTED')),
    planned_at TEXT NOT NULL,
    actual_action TEXT,
    executed_at TEXT,
    created_by TEXT NOT NULL REFERENCES operators(id) ON DELETE RESTRICT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CHECK (
        (status = 'EXECUTED' AND length(trim(coalesce(actual_action, ''))) > 0 AND executed_at IS NOT NULL)
        OR (status <> 'EXECUTED' AND executed_at IS NULL)
    )
);

CREATE TABLE comparisons (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE RESTRICT,
    experiment_id TEXT NOT NULL REFERENCES experiments(id) ON DELETE RESTRICT,
    baseline_run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE RESTRICT,
    retest_run_id TEXT NOT NULL REFERENCES runs(id) ON DELETE RESTRICT,
    supersedes_comparison_id TEXT REFERENCES comparisons(id) ON DELETE RESTRICT,
    closure_decision TEXT NOT NULL CHECK (closure_decision IN ('COMPLETED', 'NOT_COMPLETED')),
    decision_reason TEXT,
    evaluated_by TEXT NOT NULL REFERENCES operators(id) ON DELETE RESTRICT,
    evaluated_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (baseline_run_id <> retest_run_id)
);

CREATE TRIGGER trg_comparison_matches_experiment_and_project
BEFORE INSERT ON comparisons
FOR EACH ROW
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM experiments e
        JOIN runs base ON base.id = NEW.baseline_run_id
        JOIN runs retest ON retest.id = NEW.retest_run_id
        WHERE e.id = NEW.experiment_id
          AND e.project_id = NEW.project_id
          AND e.baseline_run_id = NEW.baseline_run_id
          AND base.project_id = NEW.project_id
          AND retest.project_id = NEW.project_id
    ) THEN RAISE(ABORT, 'comparison must match experiment and project runs') END;
END;

CREATE TABLE comparison_items (
    id TEXT PRIMARY KEY,
    comparison_id TEXT NOT NULL REFERENCES comparisons(id) ON DELETE RESTRICT,
    question_id TEXT NOT NULL REFERENCES questions(id) ON DELETE RESTRICT,
    baseline_run_item_id TEXT NOT NULL REFERENCES run_items(id) ON DELETE RESTRICT,
    retest_run_item_id TEXT NOT NULL REFERENCES run_items(id) ON DELETE RESTRICT,
    baseline_judgment_id TEXT REFERENCES judgment_versions(id) ON DELETE RESTRICT,
    retest_judgment_id TEXT REFERENCES judgment_versions(id) ON DELETE RESTRICT,
    comparability TEXT NOT NULL CHECK (comparability IN ('NOT_ASSESSED', 'COMPARABLE', 'LIMITED', 'NOT_COMPARABLE')),
    reason TEXT,
    assessed_by TEXT REFERENCES operators(id) ON DELETE RESTRICT,
    assessed_at TEXT,
    eligibility_at_assessment TEXT NOT NULL CHECK (eligibility_at_assessment IN ('ELIGIBLE', 'INELIGIBLE')),
    eligibility_reason TEXT,
    CHECK (
        (comparability = 'NOT_ASSESSED' AND assessed_at IS NULL)
        OR (comparability <> 'NOT_ASSESSED' AND assessed_at IS NOT NULL)
    ),
    UNIQUE (comparison_id, question_id)
);

CREATE TRIGGER trg_comparison_item_matches_runs_and_question
BEFORE INSERT ON comparison_items
FOR EACH ROW
BEGIN
    SELECT CASE WHEN NOT EXISTS (
        SELECT 1
        FROM comparisons c
        JOIN run_items base ON base.id = NEW.baseline_run_item_id
        JOIN run_items retest ON retest.id = NEW.retest_run_item_id
        WHERE c.id = NEW.comparison_id
          AND base.run_id = c.baseline_run_id
          AND retest.run_id = c.retest_run_id
          AND base.question_id = NEW.question_id
          AND retest.question_id = NEW.question_id
          AND base.question_text_snapshot = retest.question_text_snapshot
          AND (
              NEW.baseline_judgment_id IS NULL
              OR EXISTS (
                  SELECT 1 FROM judgment_versions bj
                  WHERE bj.id = NEW.baseline_judgment_id
                    AND bj.run_item_id = NEW.baseline_run_item_id
                    AND bj.is_current = 1
              )
          )
          AND (
              NEW.retest_judgment_id IS NULL
              OR EXISTS (
                  SELECT 1 FROM judgment_versions rj
                  WHERE rj.id = NEW.retest_judgment_id
                    AND rj.run_item_id = NEW.retest_run_item_id
                    AND rj.is_current = 1
              )
          )
    ) THEN RAISE(ABORT, 'comparison items must match runs and stable question text') END;
END;

CREATE INDEX ix_aliases_project_entity ON entity_aliases(project_id, entity_id, verification_status);
CREATE INDEX ix_relationships_project ON entity_relationships(project_id, verification_status);
CREATE INDEX ix_scope_versions_project ON monitor_scope_versions(project_id, version_no DESC);
CREATE INDEX ix_questions_project_enabled ON questions(project_id, enabled);
CREATE INDEX ix_question_versions_question ON question_versions(question_id, version_no DESC);
CREATE INDEX ix_runs_project_time ON runs(project_id, initiated_at DESC);
CREATE INDEX ix_runs_worker_queue ON runs(status, initiated_at);
CREATE INDEX ix_run_items_run_status ON run_items(run_id, collection_status, ordinal);
CREATE INDEX ix_attempts_item ON request_attempts(run_item_id, attempt_no DESC);
CREATE INDEX ix_evidence_item_availability ON evidence_artifacts(run_item_id, current_availability);
CREATE INDEX ix_judgments_item_current ON judgment_versions(run_item_id, is_current, version_no DESC);
CREATE INDEX ix_experiments_project_time ON experiments(project_id, created_at DESC);
CREATE INDEX ix_comparisons_experiment_time ON comparisons(experiment_id, evaluated_at DESC);

CREATE VIEW v_run_aggregate AS
SELECT
    r.id AS run_id,
    r.planned_question_count AS planned_count,
    count(ri.id) AS materialized_count,
    sum(CASE WHEN ri.collection_status = 'CAPTURED_REVIEWABLE' THEN 1 ELSE 0 END) AS reviewable_count,
    sum(CASE WHEN ri.collection_status IN (
        'CAPTURED_REVIEWABLE', 'CAPTURED_UNREVIEWABLE', 'FAILED', 'NOT_EXECUTED'
    ) THEN 1 ELSE 0 END) AS terminal_count,
    CASE
        WHEN count(ri.id) <> r.planned_question_count THEN NULL
        WHEN sum(CASE WHEN ri.collection_status IN ('PENDING', 'RUNNING') THEN 1 ELSE 0 END) > 0 THEN NULL
        WHEN sum(CASE WHEN ri.collection_status = 'CAPTURED_REVIEWABLE' THEN 1 ELSE 0 END) = count(ri.id) THEN 'SUCCESS'
        WHEN sum(CASE WHEN ri.collection_status = 'CAPTURED_REVIEWABLE' THEN 1 ELSE 0 END) > 0 THEN 'PARTIAL_SUCCESS'
        ELSE 'FAILED'
    END AS expected_terminal_status
FROM runs r
JOIN run_items ri ON ri.run_id = r.id
GROUP BY r.id, r.planned_question_count;

CREATE VIEW v_judgment_summary AS
SELECT
    ri.id AS run_item_id,
    current_j.id AS current_judgment_id,
    current_j.judgment_status AS current_judgment_status,
    current_j.created_at AS current_judgment_at,
    (
        SELECT min(jv.created_at)
        FROM judgment_versions jv
        WHERE jv.run_item_id = ri.id
          AND jv.judgment_status IN ('APPEARED', 'NOT_APPEARED')
    ) AS first_determinate_at,
    (
        SELECT max(jv.created_at)
        FROM judgment_versions jv
        WHERE jv.run_item_id = ri.id
          AND jv.change_kind = 'SUBSTANTIVE'
    ) AS latest_substantive_change_at
FROM run_items ri
LEFT JOIN judgment_versions current_j
  ON current_j.run_item_id = ri.id AND current_j.is_current = 1;

INSERT INTO schema_migrations(version) VALUES (1);
