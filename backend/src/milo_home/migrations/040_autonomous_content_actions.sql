CREATE TABLE autonomous_content_owners (
    kind TEXT NOT NULL CHECK (kind IN ('note','work')),
    content_id TEXT NOT NULL,
    origin_attempt_id TEXT NOT NULL REFERENCES autonomous_results(attempt_id),
    PRIMARY KEY(kind,content_id)
);
CREATE TRIGGER autonomous_content_owner_immutable BEFORE UPDATE ON autonomous_content_owners BEGIN
    SELECT RAISE(ABORT, 'Activity content ownership is immutable');
END;
CREATE TRIGGER autonomous_content_owner_no_delete BEFORE DELETE ON autonomous_content_owners BEGIN
    SELECT RAISE(ABORT, 'Activity content ownership cannot be deleted');
END;

CREATE TABLE autonomous_content_actions (
    attempt_id TEXT NOT NULL REFERENCES autonomous_results(attempt_id),
    action_id TEXT NOT NULL,
    request_digest TEXT NOT NULL CHECK(length(request_digest)=64),
    kind TEXT NOT NULL CHECK(kind IN ('note','work')),
    operation TEXT NOT NULL CHECK(operation IN ('draft','publish','withdraw')),
    content_id TEXT NOT NULL,
    state TEXT NOT NULL CHECK(state IN ('draft','published','withdrawn','failed','needs_reconciliation')),
    revision INTEGER CHECK(revision>=1),
    content_version INTEGER CHECK(content_version>=1),
    file_ids TEXT NOT NULL CHECK(json_valid(file_ids) AND json_type(file_ids)='array'),
    reason TEXT,
    updated_at INTEGER NOT NULL CHECK(updated_at>=0),
    PRIMARY KEY(attempt_id,action_id),
    CHECK ((state IN ('draft','published','withdrawn'))=(revision IS NOT NULL)),
    CHECK ((revision IS NULL)=(content_version IS NULL))
);
CREATE INDEX autonomous_action_identity ON autonomous_content_actions(action_id);
CREATE TRIGGER autonomous_content_action_no_delete BEFORE DELETE ON autonomous_content_actions BEGIN
    SELECT RAISE(ABORT, 'Activity content actions cannot be deleted');
END;
CREATE TRIGGER autonomous_content_action_immutable BEFORE UPDATE ON autonomous_content_actions
WHEN OLD.state!='needs_reconciliation'
    OR NEW.attempt_id IS NOT OLD.attempt_id OR NEW.action_id IS NOT OLD.action_id
    OR NEW.request_digest IS NOT OLD.request_digest OR NEW.kind IS NOT OLD.kind
    OR NEW.operation IS NOT OLD.operation OR NEW.content_id IS NOT OLD.content_id
    OR NEW.file_ids IS NOT OLD.file_ids BEGIN
    SELECT RAISE(ABORT, 'Activity content action result is immutable');
END;
