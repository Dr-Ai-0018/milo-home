CREATE TABLE house_operation_records (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(id),
    event_id TEXT NOT NULL REFERENCES house_alert_events(id),
    incident_id TEXT NOT NULL,
    action_id TEXT NOT NULL,
    phase TEXT NOT NULL CHECK (phase IN ('before', 'after', 'waiting', 'note')),
    body TEXT NOT NULL,
    recorded_at INTEGER NOT NULL CHECK (recorded_at >= 0),
    published_at INTEGER NOT NULL CHECK (published_at >= recorded_at),
    origin_sha256 TEXT CHECK (origin_sha256 IS NULL OR length(origin_sha256) = 64),
    UNIQUE (action_id, phase)
);
CREATE INDEX house_operations_run ON house_operation_records(run_id, sequence);
CREATE INDEX house_operations_incident ON house_operation_records(incident_id, phase);

CREATE TRIGGER house_operation_scope BEFORE INSERT ON house_operation_records
WHEN NOT EXISTS (
    SELECT 1 FROM house_alert_run_events x
    JOIN house_alert_events e ON e.id=x.event_id
    JOIN runs r ON r.id=x.run_id
    WHERE x.run_id=NEW.run_id AND x.event_id=NEW.event_id
        AND e.incident_id=NEW.incident_id AND e.conversation_id=r.conversation_id
)
BEGIN
    SELECT RAISE(ABORT, 'Operation record must belong to its original alert run');
END;
CREATE TRIGGER house_operation_immutable BEFORE UPDATE ON house_operation_records
BEGIN
    SELECT RAISE(ABORT, 'Operation audit is immutable');
END;
CREATE TRIGGER house_operation_retained BEFORE DELETE ON house_operation_records
BEGIN
    SELECT RAISE(ABORT, 'Operation audit is retained');
END;
