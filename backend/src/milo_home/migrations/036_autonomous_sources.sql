-- Independent activity records; no visitor message or work task is manufactured.
CREATE TABLE autonomous_access (
    user_id TEXT PRIMARY KEY REFERENCES users(id),
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    updated_at INTEGER NOT NULL CHECK (updated_at >= 0)
);

CREATE TABLE autonomous_policy_revisions (
    revision INTEGER PRIMARY KEY CHECK (revision >= 1),
    enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
    starts_paused INTEGER NOT NULL CHECK (starts_paused IN (0, 1)),
    purpose TEXT NOT NULL CHECK (length(purpose) BETWEEN 1 AND 2000),
    workspace_id TEXT REFERENCES workspaces(id),
    workspace_revision INTEGER CHECK (workspace_revision >= 1),
    publication TEXT NOT NULL CHECK (json_valid(publication)),
    updated_at INTEGER NOT NULL CHECK (updated_at >= 0),
    CHECK (enabled = 0 OR workspace_id IS NOT NULL),
    CHECK ((workspace_id IS NULL) = (workspace_revision IS NULL))
);
CREATE TABLE autonomous_policy (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    revision INTEGER NOT NULL REFERENCES autonomous_policy_revisions(revision)
);
CREATE TRIGGER autonomous_policy_revision_immutable BEFORE UPDATE ON autonomous_policy_revisions
BEGIN
    SELECT RAISE(ABORT, 'Activity policy history is immutable');
END;
CREATE TRIGGER autonomous_policy_revision_no_delete BEFORE DELETE ON autonomous_policy_revisions
BEGIN
    SELECT RAISE(ABORT, 'Activity policy history cannot be deleted');
END;

CREATE TABLE autonomous_activities (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    title TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 120),
    summary TEXT NOT NULL CHECK (length(summary) BETWEEN 1 AND 500),
    description TEXT NOT NULL CHECK (length(description) BETWEEN 1 AND 8000),
    state TEXT NOT NULL CHECK (state IN ('planned', 'set_aside', 'completed', 'closed')),
    created_at INTEGER NOT NULL CHECK (created_at >= 0),
    updated_at INTEGER NOT NULL CHECK (updated_at >= created_at),
    origin TEXT NOT NULL CHECK (origin IN ('operator', 'native_result')),
    origin_attempt_id TEXT REFERENCES autonomous_attempts(id)
        DEFERRABLE INITIALLY DEFERRED,
    CHECK ((origin = 'native_result') = (origin_attempt_id IS NOT NULL))
);
CREATE TABLE autonomous_activity_revisions (
    activity_id TEXT NOT NULL REFERENCES autonomous_activities(id),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    description TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('planned', 'set_aside', 'completed', 'closed')),
    updated_at INTEGER NOT NULL CHECK (updated_at >= 0),
    PRIMARY KEY (activity_id, revision)
);
CREATE TRIGGER autonomous_activity_identity_immutable
BEFORE UPDATE OF sequence, id, created_at, origin, origin_attempt_id ON autonomous_activities
BEGIN
    SELECT RAISE(ABORT, 'Activity identity is immutable');
END;
CREATE TRIGGER autonomous_activity_no_delete BEFORE DELETE ON autonomous_activities
BEGIN
    SELECT RAISE(ABORT, 'Activity history cannot be deleted');
END;
CREATE TRIGGER autonomous_activity_revision_immutable BEFORE UPDATE ON autonomous_activity_revisions
BEGIN
    SELECT RAISE(ABORT, 'Activity revisions are immutable');
END;
CREATE TRIGGER autonomous_activity_revision_no_delete BEFORE DELETE ON autonomous_activity_revisions
BEGIN
    SELECT RAISE(ABORT, 'Activity revisions cannot be deleted');
END;

CREATE TABLE autonomous_opportunities (
    id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    policy_revision INTEGER NOT NULL REFERENCES autonomous_policy_revisions(revision),
    source TEXT NOT NULL CHECK (source IN ('free_choice', 'activity')),
    activity_id TEXT,
    activity_revision INTEGER,
    state TEXT NOT NULL CHECK (state IN ('scheduled', 'claimed', 'consumed', 'cancelled')),
    due_at INTEGER NOT NULL CHECK (due_at >= 0),
    created_at INTEGER NOT NULL CHECK (created_at >= 0),
    updated_at INTEGER NOT NULL CHECK (updated_at >= created_at),
    origin_attempt_id TEXT REFERENCES autonomous_attempts(id)
        DEFERRABLE INITIALLY DEFERRED,
    CHECK ((source = 'free_choice' AND activity_id IS NULL AND activity_revision IS NULL)
        OR (source = 'activity' AND activity_id IS NOT NULL AND activity_revision IS NOT NULL)),
    FOREIGN KEY (activity_id, activity_revision)
        REFERENCES autonomous_activity_revisions(activity_id, revision)
);
CREATE INDEX autonomous_opportunities_due ON autonomous_opportunities(state, due_at, id);
CREATE UNIQUE INDEX autonomous_single_free_opportunity
ON autonomous_opportunities((1)) WHERE source = 'free_choice' AND state IN ('scheduled', 'claimed');
CREATE UNIQUE INDEX autonomous_single_activity_opportunity
ON autonomous_opportunities(activity_id) WHERE source = 'activity' AND state IN ('scheduled', 'claimed');
CREATE TRIGGER autonomous_opportunity_identity_immutable
BEFORE UPDATE OF id, policy_revision, source, activity_id, activity_revision,
    due_at, created_at, origin_attempt_id ON autonomous_opportunities
BEGIN
    SELECT RAISE(ABORT, 'Activity opportunity source is immutable');
END;
CREATE TRIGGER autonomous_opportunity_no_reopen BEFORE UPDATE OF state ON autonomous_opportunities
WHEN OLD.state IN ('consumed', 'cancelled') AND NEW.state != OLD.state
BEGIN
    SELECT RAISE(ABORT, 'Activity opportunity cannot reopen');
END;
CREATE TRIGGER autonomous_opportunity_no_delete BEFORE DELETE ON autonomous_opportunities
BEGIN
    SELECT RAISE(ABORT, 'Activity opportunity cannot be deleted');
END;

-- No launch method exists in U1b. U2 adds shared-budget admission and cross-source exclusion.
CREATE TABLE autonomous_attempts (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    revision INTEGER NOT NULL CHECK (revision >= 1),
    opportunity_id TEXT NOT NULL UNIQUE REFERENCES autonomous_opportunities(id),
    opportunity_revision INTEGER NOT NULL CHECK (opportunity_revision >= 1),
    state TEXT NOT NULL CHECK (state IN ('reserved', 'running', 'stopping', 'completed',
        'failed', 'cancelled', 'timed_out', 'needs_reconciliation')),
    created_at INTEGER NOT NULL CHECK (created_at >= 0),
    started_at INTEGER,
    ended_at INTEGER,
    deadline_at INTEGER,
    failure_reason TEXT CHECK (failure_reason IN ('execution_failed', 'invalid_result',
        'host_cpu_limit', 'output_limit', 'configuration_error', 'interrupted')),
    CHECK ((state IN ('completed', 'failed', 'cancelled', 'timed_out')) = (ended_at IS NOT NULL)),
    CHECK (state NOT IN ('running', 'stopping') OR started_at IS NOT NULL),
    CHECK (started_at IS NULL OR started_at >= created_at),
    CHECK (ended_at IS NULL OR ended_at >= coalesce(started_at, created_at)),
    CHECK (deadline_at IS NULL OR (deadline_at > created_at AND deadline_at <= created_at + 3600))
);
CREATE UNIQUE INDEX autonomous_single_active_attempt ON autonomous_attempts((1))
WHERE state IN ('reserved', 'running', 'stopping', 'needs_reconciliation');
CREATE TRIGGER autonomous_attempt_source_insert BEFORE INSERT ON autonomous_attempts
BEGIN
    SELECT RAISE(ABORT, 'Activity attempt requires its frozen claimed opportunity')
    WHERE NOT EXISTS (SELECT 1 FROM autonomous_opportunities WHERE id = NEW.opportunity_id
        AND revision = NEW.opportunity_revision AND state = 'claimed');
END;
CREATE TRIGGER autonomous_attempt_identity_immutable
BEFORE UPDATE OF sequence, id, opportunity_id, opportunity_revision, created_at ON autonomous_attempts
BEGIN
    SELECT RAISE(ABORT, 'Activity attempt identity is immutable');
END;
CREATE TRIGGER autonomous_attempt_no_reopen BEFORE UPDATE OF state ON autonomous_attempts
WHEN OLD.state IN ('completed', 'failed', 'cancelled', 'timed_out') AND NEW.state != OLD.state
BEGIN
    SELECT RAISE(ABORT, 'Activity attempt cannot reopen');
END;
CREATE TRIGGER autonomous_attempt_no_delete BEFORE DELETE ON autonomous_attempts
BEGIN
    SELECT RAISE(ABORT, 'Activity attempt cannot be deleted');
END;

CREATE TABLE autonomous_controls (
    operation_id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL REFERENCES autonomous_access(user_id),
    client_key TEXT NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('pause', 'resume')),
    expected_revision INTEGER NOT NULL CHECK (expected_revision >= 1),
    policy_revision INTEGER NOT NULL REFERENCES autonomous_policy_revisions(revision),
    applied_at INTEGER NOT NULL CHECK (applied_at >= 0),
    UNIQUE (user_id, client_key)
);
CREATE TRIGGER autonomous_control_immutable BEFORE UPDATE ON autonomous_controls
BEGIN
    SELECT RAISE(ABORT, 'Activity control receipt is immutable');
END;
CREATE TRIGGER autonomous_control_no_delete BEFORE DELETE ON autonomous_controls
BEGIN
    SELECT RAISE(ABORT, 'Activity control receipt cannot be deleted');
END;
