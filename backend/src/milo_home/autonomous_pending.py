"""Find sealed outcomes needing application; no native input or private journal reads."""


def pending_outputs(connection, *, limit=20):
    return connection.execute(
        "SELECT a.id FROM autonomous_attempts a JOIN autonomous_results r ON r.attempt_id=a.id "
        "WHERE a.state='completed' AND (NOT EXISTS "
        "(SELECT 1 FROM autonomous_applications p WHERE p.attempt_id=a.id) OR "
        "coalesce(json_array_length(r.result,'$.actions'),0) > "
        "(SELECT count(*) FROM autonomous_content_actions c WHERE c.attempt_id=a.id "
        "AND c.state!='needs_reconciliation')) ORDER BY a.sequence LIMIT ?",
        (limit,),
    ).fetchall()
