CREATE TABLE house_alert_revisions (
    revision INTEGER PRIMARY KEY,
    machine_id TEXT NOT NULL,
    owner_id TEXT NOT NULL REFERENCES users(id),
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    credential_hash TEXT NOT NULL,
    body TEXT NOT NULL,
    database_device INTEGER NOT NULL,
    database_inode INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE house_alert_policy (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    revision INTEGER NOT NULL REFERENCES house_alert_revisions(revision)
);

CREATE TABLE house_alert_states (
    source_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    condition TEXT NOT NULL,
    state TEXT NOT NULL,
    incident_id TEXT,
    first_seen_at INTEGER NOT NULL,
    observed_at INTEGER NOT NULL,
    received_at INTEGER NOT NULL,
    notified_state TEXT,
    notified_at INTEGER,
    observation TEXT NOT NULL,
    PRIMARY KEY (source_id, target_id, condition)
);

CREATE TABLE house_alert_events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    revision INTEGER NOT NULL REFERENCES house_alert_revisions(revision),
    incident_id TEXT NOT NULL,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    source_id TEXT NOT NULL,
    target_id TEXT NOT NULL,
    condition TEXT NOT NULL,
    state TEXT NOT NULL,
    observed_at INTEGER NOT NULL,
    first_seen_at INTEGER NOT NULL,
    received_at INTEGER NOT NULL,
    observation TEXT NOT NULL,
    delivery_state TEXT NOT NULL DEFAULT 'pending'
        CHECK (delivery_state IN ('pending', 'running', 'completed', 'blocked', 'expired')),
    retry_at INTEGER NOT NULL DEFAULT 0,
    run_id TEXT REFERENCES runs(id)
);
CREATE INDEX house_alert_pending ON house_alert_events(delivery_state, sequence);

CREATE TABLE house_alert_intake (
    request_id TEXT PRIMARY KEY,
    revision INTEGER NOT NULL REFERENCES house_alert_revisions(revision),
    digest TEXT NOT NULL,
    event_id TEXT REFERENCES house_alert_events(id),
    outcome TEXT NOT NULL,
    received_at INTEGER NOT NULL
);

CREATE TABLE house_alert_run_events (
    run_id TEXT NOT NULL REFERENCES runs(id),
    event_id TEXT NOT NULL REFERENCES house_alert_events(id),
    ordinal INTEGER NOT NULL,
    observation TEXT NOT NULL,
    PRIMARY KEY (run_id, event_id),
    UNIQUE (run_id, ordinal)
);

CREATE TABLE house_alert_receipts (
    run_id TEXT PRIMARY KEY REFERENCES runs(id),
    body TEXT NOT NULL,
    completed_at INTEGER NOT NULL,
    published_at INTEGER NOT NULL
);

CREATE TRIGGER house_alert_revision_immutable BEFORE UPDATE ON house_alert_revisions
BEGIN
    SELECT RAISE(ABORT, 'House alert registration is immutable');
END;
CREATE TRIGGER house_alert_revision_retained BEFORE DELETE ON house_alert_revisions
BEGIN
    SELECT RAISE(ABORT, 'House alert registration is retained');
END;
CREATE TRIGGER house_alert_event_immutable
BEFORE UPDATE OF id, revision, incident_id, conversation_id, source_id, target_id,
    condition, state, observed_at, first_seen_at, received_at, observation ON house_alert_events
BEGIN
    SELECT RAISE(ABORT, 'House alert observation is immutable');
END;
CREATE TRIGGER house_alert_receipt_immutable BEFORE UPDATE ON house_alert_receipts
BEGIN
    SELECT RAISE(ABORT, 'House alert receipt is immutable');
END;
