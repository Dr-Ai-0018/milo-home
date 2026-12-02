CREATE TABLE native_network_policies (
    binding_id TEXT NOT NULL REFERENCES work_runtime_bindings(binding_id),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    owner_id TEXT NOT NULL REFERENCES users(id),
    fingerprint TEXT NOT NULL CHECK (length(fingerprint) = 64),
    body TEXT NOT NULL CHECK (length(body) <= 4096),
    digest TEXT NOT NULL UNIQUE CHECK (length(digest) = 64),
    created_at INTEGER NOT NULL CHECK (created_at >= 0),
    PRIMARY KEY (binding_id, revision)
);
CREATE TRIGGER native_network_policy_immutable_update
BEFORE UPDATE ON native_network_policies
BEGIN
    SELECT RAISE(ABORT, 'network policy revisions are immutable');
END;
CREATE TRIGGER native_network_policy_immutable_delete
BEFORE DELETE ON native_network_policies
BEGIN
    SELECT RAISE(ABORT, 'network policy revisions are immutable');
END;

CREATE TABLE execution_failures (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('reply', 'work', 'activity')),
    source_id TEXT NOT NULL,
    owner_id TEXT NOT NULL REFERENCES users(id),
    dependency TEXT NOT NULL CHECK (length(dependency) = 64),
    category TEXT NOT NULL CHECK (category IN (
        'transient', 'rate_limited', 'authentication', 'quota', 'configuration',
        'invalid_result', 'unknown', 'cancelled'
    )),
    observed_at INTEGER NOT NULL CHECK (observed_at >= 0),
    evidence TEXT NOT NULL CHECK (length(evidence) <= 8192),
    UNIQUE (kind, source_id)
);
CREATE TRIGGER execution_failure_immutable_update
BEFORE UPDATE ON execution_failures
BEGIN
    SELECT RAISE(ABORT, 'execution failure evidence is immutable');
END;
CREATE TRIGGER execution_failure_immutable_delete
BEFORE DELETE ON execution_failures
BEGIN
    SELECT RAISE(ABORT, 'execution failure evidence is immutable');
END;

CREATE TABLE execution_dependency_health (
    dependency TEXT PRIMARY KEY CHECK (length(dependency) = 64),
    owner_id TEXT NOT NULL REFERENCES users(id),
    consecutive_failures INTEGER NOT NULL DEFAULT 0 CHECK (consecutive_failures >= 0),
    cooldown_until INTEGER NOT NULL DEFAULT 0 CHECK (cooldown_until >= 0),
    last_failure_id INTEGER REFERENCES execution_failures(id),
    blocked_reason TEXT CHECK (blocked_reason IN ('authentication', 'quota', 'configuration')),
    updated_at INTEGER NOT NULL CHECK (updated_at >= 0)
);

CREATE TABLE execution_dependency_entries (
    kind TEXT NOT NULL CHECK (kind IN ('reply', 'work', 'activity')),
    owner_id TEXT NOT NULL REFERENCES users(id),
    dependency TEXT NOT NULL CHECK (length(dependency) = 64),
    updated_at INTEGER NOT NULL CHECK (updated_at >= 0),
    PRIMARY KEY (kind, owner_id)
);

CREATE TABLE reply_publication_retries (
    run_id TEXT PRIMARY KEY REFERENCES reply_run_scopes(run_id),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 3),
    retry_at INTEGER NOT NULL CHECK (retry_at >= 0)
);

CREATE TABLE reply_recovery_admissions (
    original_run_id TEXT PRIMARY KEY REFERENCES reply_run_scopes(run_id),
    owner_id TEXT NOT NULL REFERENCES users(id),
    failure_id INTEGER NOT NULL REFERENCES execution_failures(id),
    due_at INTEGER NOT NULL CHECK (due_at >= 0),
    successor_run_id TEXT UNIQUE REFERENCES reply_run_scopes(run_id),
    state TEXT NOT NULL CHECK (state IN ('waiting', 'manual', 'reserved', 'completed', 'exhausted')),
    created_at INTEGER NOT NULL CHECK (created_at >= 0),
    CHECK ((state IN ('waiting', 'manual') AND successor_run_id IS NULL)
        OR (state IN ('reserved', 'completed', 'exhausted') AND successor_run_id IS NOT NULL))
);
CREATE TRIGGER reply_recovery_scope_insert
BEFORE INSERT ON reply_recovery_admissions
WHEN NOT EXISTS (
    SELECT 1 FROM reply_run_scopes s JOIN execution_failures f
    ON f.id = NEW.failure_id WHERE s.run_id = NEW.original_run_id
    AND s.owner_id = NEW.owner_id AND f.owner_id = NEW.owner_id
    AND f.kind = 'reply' AND f.source_id = NEW.original_run_id
)
BEGIN
    SELECT RAISE(ABORT, 'reply recovery original scope differs');
END;
CREATE TRIGGER reply_recovery_scope_update
BEFORE UPDATE ON reply_recovery_admissions
WHEN NEW.original_run_id != OLD.original_run_id OR NEW.owner_id != OLD.owner_id
    OR (NEW.state != OLD.state AND NOT (
        (OLD.state IN ('waiting', 'manual') AND NEW.state='reserved')
        OR (OLD.state='reserved' AND NEW.state IN ('completed', 'exhausted'))
    ))
    OR NEW.failure_id != OLD.failure_id OR NEW.due_at != OLD.due_at
    OR NEW.created_at != OLD.created_at
    OR (OLD.successor_run_id IS NOT NULL AND NEW.successor_run_id IS NOT OLD.successor_run_id)
    OR (NEW.successor_run_id IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM reply_run_scopes s JOIN runs original ON original.id=NEW.original_run_id
        JOIN runs successor ON successor.id=s.run_id
        WHERE s.run_id=NEW.successor_run_id AND s.owner_id=NEW.owner_id
        AND successor.conversation_id=original.conversation_id
    ))
BEGIN
    SELECT RAISE(ABORT, 'reply recovery identity differs');
END;
CREATE TRIGGER reply_recovery_no_delete
BEFORE DELETE ON reply_recovery_admissions
BEGIN
    SELECT RAISE(ABORT, 'reply recovery history is retained');
END;
