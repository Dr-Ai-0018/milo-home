"""Bounded actual content identities for the next round of the same chosen activity."""

import json


def content_context(connection, activity_id):
    if activity_id is None:
        return []
    owners = connection.execute(
        "SELECT c.kind,c.content_id FROM autonomous_content_owners c "
        "JOIN autonomous_attempts a ON a.id=c.origin_attempt_id "
        "JOIN autonomous_opportunities o ON o.id=a.opportunity_id "
        "LEFT JOIN autonomous_applications p ON p.attempt_id=a.id "
        "WHERE coalesce(p.activity_id,o.activity_id)=? "
        "ORDER BY a.sequence DESC,c.content_id LIMIT 16",
        (activity_id,),
    ).fetchall()
    contents = []
    for owner in owners:
        table = "public_notes" if owner["kind"] == "note" else "public_works"
        row = connection.execute(
            f"SELECT version,latest_revision,published_revision FROM {table} WHERE id=?",
            (owner["content_id"],),
        ).fetchone()
        draft = connection.execute(
            "SELECT file_ids FROM autonomous_content_actions WHERE kind=? AND content_id=? "
            "AND revision=? AND operation='draft' AND state='draft' "
            "ORDER BY updated_at DESC LIMIT 1",
            (owner["kind"], owner["content_id"], row["latest_revision"]),
        ).fetchone()
        contents.append(
            {
                **dict(owner),
                **dict(row),
                "file_ids": json.loads(draft["file_ids"]) if draft else None,
            }
        )
    return contents
