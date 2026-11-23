CREATE TABLE autonomous_applications (
    attempt_id TEXT PRIMARY KEY REFERENCES autonomous_results(attempt_id),
    result_digest TEXT NOT NULL CHECK (length(result_digest)=64),
    state TEXT NOT NULL CHECK (state IN ('applied','superseded')),
    activity_id TEXT REFERENCES autonomous_activities(id),
    activity_revision INTEGER,
    next_opportunity_id TEXT REFERENCES autonomous_opportunities(id),
    applied_at INTEGER NOT NULL CHECK (applied_at>=0),
    CHECK ((activity_id IS NULL)=(activity_revision IS NULL))
);
CREATE TRIGGER autonomous_application_source BEFORE INSERT ON autonomous_applications
WHEN NOT EXISTS (
    SELECT 1 FROM autonomous_results r JOIN autonomous_attempts a ON a.id=r.attempt_id
    WHERE r.attempt_id=NEW.attempt_id AND r.result_digest=NEW.result_digest
        AND a.state='completed' AND NEW.applied_at>=r.completed_at)
BEGIN
    SELECT RAISE(ABORT, 'Activity choice requires its completed original result');
END;
CREATE TRIGGER autonomous_application_immutable BEFORE UPDATE ON autonomous_applications
BEGIN
    SELECT RAISE(ABORT, 'Activity choice application is immutable');
END;
CREATE TRIGGER autonomous_application_no_delete BEFORE DELETE ON autonomous_applications
BEGIN
    SELECT RAISE(ABORT, 'Activity choice application cannot be deleted');
END;

CREATE TABLE autonomous_service (
    id INTEGER PRIMARY KEY CHECK (id=1),
    owner_id TEXT NOT NULL REFERENCES users(id),
    binding_id TEXT NOT NULL REFERENCES work_runtime_bindings(binding_id),
    fingerprint TEXT NOT NULL CHECK (length(fingerprint)=64),
    native_policy_digest TEXT NOT NULL CHECK (length(native_policy_digest)=64),
    workspace_id TEXT NOT NULL REFERENCES workspaces(id),
    workspace_revision INTEGER NOT NULL CHECK (workspace_revision>=1),
    timer_unit TEXT NOT NULL,
    database_device INTEGER NOT NULL,
    database_inode INTEGER NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0 CHECK (enabled IN (0,1)),
    revision INTEGER NOT NULL CHECK (revision>=1),
    updated_at INTEGER NOT NULL CHECK (updated_at>=0),
    checked_at INTEGER,
    checked_boot TEXT,
    timer_active INTEGER NOT NULL DEFAULT 0 CHECK (timer_active IN (0,1)),
    fault_code TEXT CHECK (fault_code IN ('configuration_error','execution_failed',
        'invalid_result','needs_reconciliation','interrupted'))
);
ALTER TABLE autonomous_execution ADD COLUMN service_revision INTEGER CHECK (service_revision>=1);
CREATE TRIGGER autonomous_execution_service_immutable
BEFORE UPDATE OF service_revision ON autonomous_execution
BEGIN
    SELECT RAISE(ABORT, 'Activity original service revision is immutable');
END;
