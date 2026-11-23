ALTER TABLE autonomous_attempts ADD COLUMN stop_requested_at INTEGER;
ALTER TABLE autonomous_attempts ADD COLUMN stop_reason TEXT CHECK (stop_reason IN (
    'cancelled', 'timed_out', 'policy_changed', 'schedule_closed', 'clock_rewind'
));

CREATE TABLE autonomous_execution (
    attempt_id TEXT PRIMARY KEY REFERENCES autonomous_attempts(id),
    binding_id TEXT NOT NULL REFERENCES work_runtime_bindings(binding_id),
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    native_policy_digest TEXT NOT NULL CHECK (length(native_policy_digest) = 64),
    native_thread_id TEXT NOT NULL,
    stream_id TEXT NOT NULL UNIQUE CHECK (length(stream_id) = 32),
    unit_name TEXT NOT NULL UNIQUE,
    input_id TEXT NOT NULL UNIQUE,
    input_text TEXT NOT NULL CHECK (length(input_text) BETWEEN 1 AND 65536),
    input_digest TEXT NOT NULL CHECK (length(input_digest) = 64),
    created_at INTEGER NOT NULL CHECK (created_at >= 0),
    authorized_at INTEGER,
    request_id INTEGER CHECK (request_id >= 1),
    accepted_turn_id TEXT,
    terminal TEXT CHECK (terminal IN ('completed', 'failed', 'interrupted')),
    terminal_at INTEGER,
    stop_confirmed_at INTEGER,
    validated_result_digest TEXT CHECK (length(validated_result_digest) = 64),
    CHECK ((terminal IS NULL) = (terminal_at IS NULL)),
    CHECK (request_id IS NULL OR authorized_at IS NOT NULL),
    CHECK (accepted_turn_id IS NULL OR request_id IS NOT NULL)
);
CREATE TRIGGER autonomous_execution_identity_immutable
BEFORE UPDATE OF attempt_id,binding_id,fingerprint,native_policy_digest,native_thread_id,
    stream_id,unit_name,input_id,input_text,input_digest,created_at ON autonomous_execution
BEGIN
    SELECT RAISE(ABORT, 'Activity execution identity is immutable');
END;
CREATE TRIGGER autonomous_execution_no_delete BEFORE DELETE ON autonomous_execution
BEGIN
    SELECT RAISE(ABORT, 'Activity execution evidence cannot be deleted');
END;
CREATE TRIGGER autonomous_execution_scope BEFORE INSERT ON autonomous_execution
WHEN NOT EXISTS (
    SELECT 1 FROM autonomous_attempts a
    JOIN autonomous_opportunities o ON o.id=a.opportunity_id
    JOIN autonomous_policy_revisions p ON p.revision=o.policy_revision
    JOIN work_runtime_bindings b ON b.binding_id=NEW.binding_id
    JOIN work_sessions s ON s.id=b.session_id
    WHERE a.id=NEW.attempt_id AND a.state='reserved' AND a.created_at=NEW.created_at
        AND b.fingerprint=NEW.fingerprint AND s.workspace_id=p.workspace_id)
BEGIN
    SELECT RAISE(ABORT, 'Activity execution scope mismatch');
END;
CREATE TRIGGER autonomous_execution_no_replay BEFORE UPDATE ON autonomous_execution
WHEN (OLD.authorized_at IS NOT NULL AND NEW.authorized_at IS NOT OLD.authorized_at)
    OR (OLD.request_id IS NOT NULL AND NEW.request_id IS NOT OLD.request_id)
    OR (OLD.accepted_turn_id IS NOT NULL AND NEW.accepted_turn_id IS NOT OLD.accepted_turn_id)
    OR (OLD.terminal IS NOT NULL AND NEW.terminal IS NOT OLD.terminal)
    OR (OLD.terminal_at IS NOT NULL AND NEW.terminal_at IS NOT OLD.terminal_at)
    OR (OLD.stop_confirmed_at IS NOT NULL AND NEW.stop_confirmed_at IS NOT OLD.stop_confirmed_at)
    OR (OLD.validated_result_digest IS NOT NULL AND NEW.validated_result_digest IS NOT OLD.validated_result_digest)
BEGIN
    SELECT RAISE(ABORT, 'Activity execution facts cannot be replaced');
END;

CREATE TABLE autonomous_results (
    attempt_id TEXT PRIMARY KEY REFERENCES autonomous_execution(attempt_id),
    result TEXT NOT NULL CHECK (json_valid(result)),
    result_digest TEXT NOT NULL CHECK (length(result_digest) = 64),
    completed_at INTEGER NOT NULL CHECK (completed_at >= 0),
    sealed_at INTEGER NOT NULL CHECK (sealed_at >= completed_at)
);
CREATE TRIGGER autonomous_result_immutable BEFORE UPDATE ON autonomous_results
BEGIN
    SELECT RAISE(ABORT, 'Activity sealed result is immutable');
END;
CREATE TRIGGER autonomous_result_no_delete BEFORE DELETE ON autonomous_results
BEGIN
    SELECT RAISE(ABORT, 'Activity sealed result cannot be deleted');
END;

CREATE TABLE autonomous_stops (
    operation_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES autonomous_access(user_id),
    client_key TEXT NOT NULL,
    attempt_id TEXT NOT NULL REFERENCES autonomous_attempts(id),
    expected_revision INTEGER NOT NULL CHECK (expected_revision >= 1),
    requested_at INTEGER NOT NULL CHECK (requested_at >= 0),
    UNIQUE (user_id,client_key)
);
CREATE TRIGGER autonomous_stop_immutable BEFORE UPDATE ON autonomous_stops
BEGIN
    SELECT RAISE(ABORT, 'Activity stop request is immutable');
END;
CREATE TRIGGER autonomous_stop_no_delete BEFORE DELETE ON autonomous_stops
BEGIN
    SELECT RAISE(ABORT, 'Activity stop request cannot be deleted');
END;

-- Both directions matter: Python checks alone cannot exclude old entry points.
CREATE TRIGGER execution_blocks_activity_insert BEFORE INSERT ON autonomous_attempts
WHEN NEW.state IN ('reserved','running','stopping','needs_reconciliation') AND (
    EXISTS (SELECT 1 FROM runs WHERE status IN ('queued','running','stopping'))
    OR EXISTS (SELECT 1 FROM execution_windows WHERE state!='closed')
    OR EXISTS (SELECT 1 FROM work_main_creations WHERE state!='closed'))
BEGIN
    SELECT RAISE(ABORT, 'Execution already occupied');
END;
CREATE TRIGGER execution_blocks_activity_update BEFORE UPDATE OF state ON autonomous_attempts
WHEN NEW.state IN ('reserved','running','stopping','needs_reconciliation') AND (
    EXISTS (SELECT 1 FROM runs WHERE status IN ('queued','running','stopping'))
    OR EXISTS (SELECT 1 FROM execution_windows WHERE state!='closed')
    OR EXISTS (SELECT 1 FROM work_main_creations WHERE state!='closed'))
BEGIN
    SELECT RAISE(ABORT, 'Execution already occupied');
END;
CREATE TRIGGER activity_blocks_run_insert BEFORE INSERT ON runs
WHEN NEW.status IN ('queued','running','stopping') AND EXISTS (
    SELECT 1 FROM autonomous_attempts WHERE state IN ('reserved','running','stopping','needs_reconciliation'))
BEGIN
    SELECT RAISE(ABORT, 'Activity already occupied');
END;
CREATE TRIGGER activity_blocks_run_update BEFORE UPDATE OF status ON runs
WHEN NEW.status IN ('queued','running','stopping') AND EXISTS (
    SELECT 1 FROM autonomous_attempts WHERE state IN ('reserved','running','stopping','needs_reconciliation'))
BEGIN
    SELECT RAISE(ABORT, 'Activity already occupied');
END;
CREATE TRIGGER activity_blocks_work_insert BEFORE INSERT ON execution_windows
WHEN NEW.state!='closed' AND EXISTS (
    SELECT 1 FROM autonomous_attempts WHERE state IN ('reserved','running','stopping','needs_reconciliation'))
BEGIN
    SELECT RAISE(ABORT, 'Activity already occupied');
END;
CREATE TRIGGER activity_blocks_work_update BEFORE UPDATE OF state ON execution_windows
WHEN NEW.state!='closed' AND EXISTS (
    SELECT 1 FROM autonomous_attempts WHERE state IN ('reserved','running','stopping','needs_reconciliation'))
BEGIN
    SELECT RAISE(ABORT, 'Activity already occupied');
END;
CREATE TRIGGER activity_blocks_main_insert BEFORE INSERT ON work_main_creations
WHEN NEW.state!='closed' AND EXISTS (
    SELECT 1 FROM autonomous_attempts WHERE state IN ('reserved','running','stopping','needs_reconciliation'))
BEGIN
    SELECT RAISE(ABORT, 'Activity already occupied');
END;
CREATE TRIGGER activity_blocks_main_update BEFORE UPDATE OF state ON work_main_creations
WHEN NEW.state!='closed' AND EXISTS (
    SELECT 1 FROM autonomous_attempts WHERE state IN ('reserved','running','stopping','needs_reconciliation'))
BEGIN
    SELECT RAISE(ABORT, 'Activity already occupied');
END;
