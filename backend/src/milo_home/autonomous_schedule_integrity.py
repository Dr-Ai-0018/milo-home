"""Read-only checks of original choice applications and activity service identity."""

REQUIRED = {
    "autonomous_application_source",
    "autonomous_application_immutable",
    "autonomous_application_no_delete",
    "autonomous_execution_service_immutable",
}


def autonomous_schedule_constraints_ok(connection):
    triggers = {
        r[0] for r in connection.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
    }
    if not REQUIRED.issubset(triggers):
        return False
    return (
        connection.execute(
            "SELECT 1 FROM autonomous_applications p "
            "JOIN autonomous_results r ON r.attempt_id=p.attempt_id "
            "JOIN autonomous_attempts a ON a.id=p.attempt_id "
            "LEFT JOIN autonomous_opportunities o ON o.id=p.next_opportunity_id "
            "WHERE p.result_digest!=r.result_digest OR a.state!='completed' "
            "OR p.applied_at<r.completed_at "
            "OR (p.next_opportunity_id IS NOT NULL AND o.origin_attempt_id IS NOT p.attempt_id) "
            "UNION ALL SELECT 1 FROM autonomous_service s "
            "JOIN work_runtime_bindings b ON b.binding_id=s.binding_id "
            "JOIN work_sessions w ON w.id=b.session_id "
            "WHERE s.owner_id!=w.owner_id OR s.workspace_id!=w.workspace_id "
            "OR s.fingerprint!=b.fingerprint LIMIT 1"
        ).fetchone()
        is None
    )
