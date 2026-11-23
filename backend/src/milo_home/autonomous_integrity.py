"""Read-only checks of frozen activity sources and their revision references."""

REQUIRED_OBJECTS = {
    "autonomous_policy_revision_immutable",
    "autonomous_policy_revision_no_delete",
    "autonomous_activity_identity_immutable",
    "autonomous_activity_no_delete",
    "autonomous_activity_revision_immutable",
    "autonomous_activity_revision_no_delete",
    "autonomous_single_free_opportunity",
    "autonomous_single_activity_opportunity",
    "autonomous_opportunity_identity_immutable",
    "autonomous_opportunity_no_reopen",
    "autonomous_opportunity_no_delete",
    "autonomous_single_active_attempt",
    "autonomous_attempt_source_insert",
    "autonomous_attempt_identity_immutable",
    "autonomous_attempt_no_reopen",
    "autonomous_attempt_no_delete",
    "autonomous_control_immutable",
    "autonomous_control_no_delete",
}


def autonomous_constraints_ok(connection):
    names = {row[0] for row in connection.execute("SELECT name FROM sqlite_master")}
    if not REQUIRED_OBJECTS.issubset(names):
        return False
    invalid = connection.execute(
        "SELECT 1 FROM autonomous_policy p WHERE p.revision IS NOT "
        "(SELECT max(revision) FROM autonomous_policy_revisions) "
        "UNION ALL SELECT 1 FROM autonomous_policy_revisions "
        "WHERE NOT EXISTS (SELECT 1 FROM autonomous_policy) "
        "UNION ALL SELECT 1 FROM autonomous_activities a "
        "LEFT JOIN autonomous_activity_revisions r ON r.activity_id=a.id AND r.revision=a.revision "
        "WHERE r.activity_id IS NULL OR a.revision IS NOT "
        "(SELECT max(revision) FROM autonomous_activity_revisions WHERE activity_id=a.id) "
        "OR a.title IS NOT r.title OR a.summary IS NOT r.summary "
        "OR a.description IS NOT r.description OR a.state IS NOT r.state "
        "OR a.updated_at IS NOT r.updated_at "
        "UNION ALL SELECT 1 FROM autonomous_opportunities o "
        "JOIN autonomous_activities a ON a.id=o.activity_id WHERE o.state='scheduled' "
        "AND (a.revision!=o.activity_revision OR a.state!='planned') "
        "UNION ALL SELECT 1 FROM autonomous_attempts a "
        "JOIN autonomous_opportunities o ON o.id=a.opportunity_id "
        "WHERE a.opportunity_revision>o.revision LIMIT 1"
    ).fetchone()
    return invalid is None
