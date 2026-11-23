"""Read-only activity delivery ownership and exact content receipt checks."""


def autonomous_delivery_constraints_ok(connection):
    required = {
        "autonomous_result_version_immutable",
        "autonomous_files_immutable",
        "autonomous_files_no_delete",
        "autonomous_file_batches_immutable",
        "autonomous_file_batches_no_delete",
    }
    triggers = {
        row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
    }
    if not required.issubset(triggers):
        return False
    invalid = connection.execute(
        "SELECT 1 FROM autonomous_file_batches b JOIN autonomous_results r "
        "ON r.attempt_id=b.attempt_id "
        "WHERE b.result_digest!=r.result_digest OR b.sealed_at<r.completed_at "
        "OR (b.state='available') != EXISTS (SELECT 1 FROM autonomous_files f "
        "WHERE f.attempt_id=b.attempt_id) "
        "OR (SELECT count(*) FROM autonomous_files f WHERE f.attempt_id=b.attempt_id) "
        "!= coalesce(json_array_length(r.result,'$.files'),0) "
        "UNION ALL SELECT 1 FROM autonomous_files f JOIN autonomous_results r "
        "ON r.attempt_id=f.attempt_id "
        "WHERE NOT EXISTS (SELECT 1 FROM json_each(r.result,'$.files') j "
        "WHERE json_extract(j.value,'$.id')=f.id AND json_extract(j.value,'$.filename')=f.filename "
        "AND json_extract(j.value,'$.size_bytes')=f.size_bytes "
        "AND json_extract(j.value,'$.sha256')=f.sha256) LIMIT 1"
    ).fetchone()
    return invalid is None


def autonomous_content_constraints_ok(connection):
    required = {
        "autonomous_content_owner_immutable",
        "autonomous_content_owner_no_delete",
        "autonomous_content_action_no_delete",
        "autonomous_content_action_immutable",
    }
    triggers = {
        row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='trigger'")
    }
    if not required.issubset(triggers):
        return False
    invalid = connection.execute(
        "SELECT 1 FROM autonomous_content_owners o WHERE "
        "(o.kind='note' AND NOT EXISTS(SELECT 1 FROM public_notes n WHERE n.id=o.content_id)) OR "
        "(o.kind='work' AND NOT EXISTS(SELECT 1 FROM public_works w WHERE w.id=o.content_id)) "
        "UNION ALL SELECT 1 FROM autonomous_content_actions a JOIN autonomous_results r "
        "ON r.attempt_id=a.attempt_id "
        "WHERE NOT EXISTS (SELECT 1 FROM json_each(r.result,'$.actions') j "
        "WHERE json_extract(j.value,'$.action_id')=a.action_id) "
        "OR (a.state IN ('draft','published','withdrawn') AND NOT EXISTS "
        "(SELECT 1 FROM autonomous_content_owners o "
        "WHERE o.kind=a.kind AND o.content_id=a.content_id)) LIMIT 1"
    ).fetchone()
    return invalid is None
