ALTER TABLE autonomous_execution ADD COLUMN result_version INTEGER NOT NULL DEFAULT 1
    CHECK (result_version IN (1,2));
CREATE TRIGGER autonomous_result_version_immutable BEFORE UPDATE OF result_version
ON autonomous_execution BEGIN
    SELECT RAISE(ABORT, 'Activity result version is immutable');
END;

CREATE TABLE autonomous_file_batches (
    attempt_id TEXT PRIMARY KEY REFERENCES autonomous_results(attempt_id),
    result_digest TEXT NOT NULL CHECK (length(result_digest)=64),
    state TEXT NOT NULL CHECK (state IN ('none','available')),
    sealed_at INTEGER NOT NULL CHECK (sealed_at>=0)
);
CREATE TABLE autonomous_files (
    attempt_id TEXT NOT NULL REFERENCES autonomous_file_batches(attempt_id),
    id TEXT NOT NULL,
    filename TEXT NOT NULL CHECK (length(filename) BETWEEN 1 AND 160),
    size_bytes INTEGER NOT NULL CHECK (size_bytes BETWEEN 0 AND 33554432),
    sha256 TEXT NOT NULL CHECK (length(sha256)=64),
    PRIMARY KEY(attempt_id,id),
    UNIQUE(attempt_id,filename)
);
CREATE TRIGGER autonomous_files_immutable BEFORE UPDATE ON autonomous_files BEGIN
    SELECT RAISE(ABORT, 'Activity sealed files are immutable');
END;
CREATE TRIGGER autonomous_files_no_delete BEFORE DELETE ON autonomous_files BEGIN
    SELECT RAISE(ABORT, 'Activity sealed files cannot be deleted');
END;
CREATE TRIGGER autonomous_file_batches_immutable BEFORE UPDATE ON autonomous_file_batches BEGIN
    SELECT RAISE(ABORT, 'Activity file batch is immutable');
END;
CREATE TRIGGER autonomous_file_batches_no_delete BEFORE DELETE ON autonomous_file_batches BEGIN
    SELECT RAISE(ABORT, 'Activity file batch cannot be deleted');
END;
