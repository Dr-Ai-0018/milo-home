CREATE TABLE autonomous_billing_revisions (
    revision INTEGER PRIMARY KEY CHECK (revision > 0),
    body TEXT NOT NULL,
    database_device INTEGER NOT NULL,
    database_inode INTEGER NOT NULL,
    created_at INTEGER NOT NULL CHECK (created_at >= 0)
);
CREATE TABLE autonomous_billing_policy (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    revision INTEGER NOT NULL REFERENCES autonomous_billing_revisions(revision)
);
CREATE TABLE autonomous_billing_months (
    month TEXT PRIMARY KEY,
    quota INTEGER NOT NULL CHECK (quota >= 0),
    log_count INTEGER NOT NULL CHECK (log_count >= 0),
    max_log_id INTEGER NOT NULL CHECK (max_log_id >= 0),
    observed_at INTEGER NOT NULL CHECK (observed_at >= 0)
);
CREATE TABLE autonomous_billing_observations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    revision INTEGER NOT NULL REFERENCES autonomous_billing_revisions(revision),
    observed_at INTEGER NOT NULL CHECK (observed_at >= 0),
    body TEXT NOT NULL
);
CREATE TABLE autonomous_billing_admissions (
    attempt_id TEXT PRIMARY KEY REFERENCES autonomous_attempts(id),
    observation_id INTEGER NOT NULL REFERENCES autonomous_billing_observations(id),
    month TEXT NOT NULL REFERENCES autonomous_billing_months(month),
    created_at INTEGER NOT NULL CHECK (created_at >= 0),
    authorized_at INTEGER,
    reconciled_by INTEGER REFERENCES autonomous_billing_observations(id)
);
CREATE TRIGGER autonomous_billing_revision_immutable
BEFORE UPDATE ON autonomous_billing_revisions
BEGIN
    SELECT RAISE(ABORT, 'Billing revision is immutable');
END;
CREATE TRIGGER autonomous_billing_observation_immutable
BEFORE UPDATE ON autonomous_billing_observations
BEGIN
    SELECT RAISE(ABORT, 'Billing observation is immutable');
END;
CREATE TRIGGER autonomous_billing_policy_retained
BEFORE DELETE ON autonomous_billing_policy
BEGIN
    SELECT RAISE(ABORT, 'Billing policy cannot be silently unregistered');
END;
CREATE TRIGGER autonomous_billing_revision_retained
BEFORE DELETE ON autonomous_billing_revisions
BEGIN
    SELECT RAISE(ABORT, 'Billing revision must be retained');
END;
CREATE TRIGGER autonomous_billing_observation_retained
BEFORE DELETE ON autonomous_billing_observations
BEGIN
    SELECT RAISE(ABORT, 'Billing observation must be retained');
END;
CREATE TRIGGER autonomous_billing_month_monotone
BEFORE UPDATE ON autonomous_billing_months
WHEN NEW.quota < OLD.quota OR NEW.log_count < OLD.log_count
    OR NEW.max_log_id < OLD.max_log_id OR NEW.observed_at < OLD.observed_at
BEGIN
    SELECT RAISE(ABORT, 'Billing month cannot move backwards');
END;
CREATE TRIGGER autonomous_billing_month_retained
BEFORE DELETE ON autonomous_billing_months
BEGIN
    SELECT RAISE(ABORT, 'Billing month must be retained');
END;
CREATE TRIGGER autonomous_billing_admission_retained
BEFORE DELETE ON autonomous_billing_admissions
BEGIN
    SELECT RAISE(ABORT, 'Billing admission must be retained');
END;
