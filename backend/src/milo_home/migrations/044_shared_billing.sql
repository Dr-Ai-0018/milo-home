CREATE TABLE shared_billing_revisions (
    revision INTEGER PRIMARY KEY CHECK (revision > 0),
    body TEXT NOT NULL,
    database_device INTEGER NOT NULL,
    database_inode INTEGER NOT NULL,
    created_at INTEGER NOT NULL CHECK (created_at >= 0)
);
CREATE TABLE shared_billing_policy (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    revision INTEGER NOT NULL REFERENCES shared_billing_revisions(revision)
);
CREATE TABLE shared_billing_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    revision INTEGER NOT NULL REFERENCES shared_billing_revisions(revision),
    observed_at INTEGER NOT NULL CHECK (observed_at >= 0),
    body TEXT NOT NULL
);
CREATE TABLE shared_billing_months (
    source_key TEXT NOT NULL,
    month TEXT NOT NULL,
    quota INTEGER NOT NULL CHECK (quota >= 0),
    log_count INTEGER NOT NULL CHECK (log_count >= 0),
    max_log_id INTEGER NOT NULL CHECK (max_log_id >= 0),
    observed_at INTEGER NOT NULL CHECK (observed_at >= 0),
    PRIMARY KEY (source_key, month)
);
CREATE TABLE shared_billing_admissions (
    kind TEXT NOT NULL CHECK (kind IN ('reply', 'work', 'activity')),
    execution_id TEXT NOT NULL,
    reply_run_id TEXT UNIQUE REFERENCES runs(id),
    work_permit_id TEXT UNIQUE REFERENCES execution_permits(id),
    activity_attempt_id TEXT UNIQUE REFERENCES autonomous_attempts(id),
    source_key TEXT NOT NULL,
    observation_id INTEGER NOT NULL REFERENCES shared_billing_observations(id),
    month TEXT NOT NULL,
    created_at INTEGER NOT NULL CHECK (created_at >= 0),
    authorized_at INTEGER,
    reconciled_by INTEGER REFERENCES shared_billing_observations(id),
    PRIMARY KEY (kind, execution_id),
    CHECK (
        (kind = 'reply' AND reply_run_id IS NOT NULL AND reply_run_id = execution_id
            AND work_permit_id IS NULL AND activity_attempt_id IS NULL)
        OR (kind = 'work' AND work_permit_id IS NOT NULL AND work_permit_id = execution_id
            AND reply_run_id IS NULL AND activity_attempt_id IS NULL)
        OR (kind = 'activity' AND activity_attempt_id IS NOT NULL AND activity_attempt_id = execution_id
            AND reply_run_id IS NULL AND work_permit_id IS NULL)
    )
);
CREATE TABLE shared_billing_work_waits (
    task_id TEXT PRIMARY KEY REFERENCES work_tasks(id),
    window_id TEXT NOT NULL REFERENCES execution_windows(id),
    input_id TEXT NOT NULL REFERENCES work_inputs(id),
    reason TEXT NOT NULL,
    created_at INTEGER NOT NULL CHECK (created_at >= 0)
);
CREATE TRIGGER shared_billing_revision_immutable BEFORE UPDATE ON shared_billing_revisions
BEGIN
    SELECT RAISE(ABORT, 'Shared billing revision is immutable');
END;
CREATE TRIGGER shared_billing_observation_immutable BEFORE UPDATE ON shared_billing_observations
BEGIN
    SELECT RAISE(ABORT, 'Shared billing observation is immutable');
END;
CREATE TRIGGER shared_billing_month_monotone BEFORE UPDATE ON shared_billing_months
WHEN NEW.quota < OLD.quota OR NEW.log_count < OLD.log_count
    OR NEW.max_log_id < OLD.max_log_id OR NEW.observed_at < OLD.observed_at
BEGIN
    SELECT RAISE(ABORT, 'Shared billing month cannot move backwards');
END;
CREATE TRIGGER shared_billing_admission_identity BEFORE UPDATE ON shared_billing_admissions
WHEN NEW.kind IS NOT OLD.kind OR NEW.execution_id IS NOT OLD.execution_id
    OR NEW.reply_run_id IS NOT OLD.reply_run_id OR NEW.work_permit_id IS NOT OLD.work_permit_id
    OR NEW.activity_attempt_id IS NOT OLD.activity_attempt_id
    OR NEW.source_key IS NOT OLD.source_key OR NEW.observation_id IS NOT OLD.observation_id
    OR NEW.month IS NOT OLD.month OR NEW.created_at IS NOT OLD.created_at
    OR (OLD.authorized_at IS NOT NULL AND NEW.authorized_at IS NOT OLD.authorized_at)
    OR (OLD.reconciled_by IS NOT NULL AND NEW.reconciled_by IS NOT OLD.reconciled_by)
BEGIN
    SELECT RAISE(ABORT, 'Shared billing admission identity is immutable');
END;
CREATE TRIGGER shared_billing_policy_retained BEFORE DELETE ON shared_billing_policy
BEGIN
    SELECT RAISE(ABORT, 'Shared billing policy must be retained');
END;
CREATE TRIGGER shared_billing_revision_retained BEFORE DELETE ON shared_billing_revisions
BEGIN
    SELECT RAISE(ABORT, 'Shared billing revision must be retained');
END;
CREATE TRIGGER shared_billing_observation_retained BEFORE DELETE ON shared_billing_observations
BEGIN
    SELECT RAISE(ABORT, 'Shared billing observation must be retained');
END;
CREATE TRIGGER shared_billing_month_retained BEFORE DELETE ON shared_billing_months
BEGIN
    SELECT RAISE(ABORT, 'Shared billing month must be retained');
END;
CREATE TRIGGER shared_billing_admission_retained BEFORE DELETE ON shared_billing_admissions
BEGIN
    SELECT RAISE(ABORT, 'Shared billing admission must be retained');
END;
