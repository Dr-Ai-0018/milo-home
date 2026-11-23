"""Read-only linkage and cross-source occupancy checks, without protocol replay."""

REQUIRED_TRIGGERS = {
    "autonomous_execution_identity_immutable",
    "autonomous_execution_no_delete",
    "autonomous_execution_scope",
    "autonomous_execution_no_replay",
    "autonomous_result_immutable",
    "autonomous_result_no_delete",
    "autonomous_stop_immutable",
    "autonomous_stop_no_delete",
    "execution_blocks_activity_insert",
    "execution_blocks_activity_update",
    "activity_blocks_run_insert",
    "activity_blocks_run_update",
    "activity_blocks_work_insert",
    "activity_blocks_work_update",
    "activity_blocks_main_insert",
    "activity_blocks_main_update",
}


def autonomous_execution_constraints_ok(connection):
    triggers = {
        r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
    }
    if not REQUIRED_TRIGGERS.issubset(triggers):
        return False
    invalid = connection.execute(
        "SELECT 1 FROM autonomous_attempts a WHERE a.state IN "
        "('reserved','running','stopping','needs_reconciliation') AND ("
        "EXISTS (SELECT 1 FROM runs WHERE status IN ('queued','running','stopping')) OR "
        "EXISTS (SELECT 1 FROM execution_windows WHERE state!='closed') OR "
        "EXISTS (SELECT 1 FROM work_main_creations WHERE state!='closed')) "
        "UNION ALL SELECT 1 FROM autonomous_execution e "
        "JOIN autonomous_attempts a ON a.id=e.attempt_id "
        "JOIN work_runtime_bindings b ON b.binding_id=e.binding_id "
        "WHERE e.fingerprint!=b.fingerprint OR e.created_at!=a.created_at "
        "OR (e.authorized_at IS NULL)!=(a.started_at IS NULL) "
        "UNION ALL SELECT 1 FROM autonomous_results r "
        "JOIN autonomous_execution e ON e.attempt_id=r.attempt_id "
        "WHERE e.terminal IS NOT 'completed' OR e.stop_confirmed_at IS NULL "
        "OR e.validated_result_digest IS NOT r.result_digest "
        "OR e.terminal_at IS NOT r.completed_at LIMIT 1"
    ).fetchone()
    return invalid is None
