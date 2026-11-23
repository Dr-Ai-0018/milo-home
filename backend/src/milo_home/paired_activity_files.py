"""Keep existing validated copies even when their activity SQL index still needs saving."""

from .autonomous_results import sealed_result
from .paired_attachment_backup import _read_owned, bounded_index


def recovery_candidates(database, budget):
    with database.snapshot() as connection:
        if connection.execute("PRAGMA user_version").fetchone()[0] < 39:
            return []
        attempts = connection.execute(
            "SELECT r.attempt_id FROM autonomous_results r WHERE NOT EXISTS "
            "(SELECT 1 FROM autonomous_file_batches b WHERE b.attempt_id=r.attempt_id) "
            "ORDER BY r.attempt_id"
        ).fetchall()
        selected = []
        for attempt in attempts:
            result = sealed_result(connection, attempt["attempt_id"])
            selected.extend(
                {
                    "attempt_id": attempt["attempt_id"],
                    "id": str(item.id),
                    "size_bytes": item.size_bytes,
                    "sha256": item.sha256,
                }
                for item in getattr(result, "files", [])
            )
        return bounded_index(selected, budget)


def recovery_file_index(database, store, budget):
    candidates = recovery_candidates(database, budget)
    if store is None:
        if candidates:
            raise ValueError("Pending activity files require their explicitly configured store")
        return []
    result = []
    for item in candidates:
        try:
            _read_owned(store, item)
        except FileNotFoundError:
            continue  # A declared but never sealed file must remain unavailable.
        result.append(item)
    return result


def archived_recovery_files(database, manifest, budget):
    selected = manifest.get("activity_recovery_files", [])
    if manifest["version"] != 5:
        if selected:
            raise ValueError("Historical generation cannot claim activity recovery files")
        return []
    candidates = recovery_candidates(database, budget)
    if not isinstance(selected, list) or any(item not in candidates for item in selected):
        raise ValueError("Activity recovery files differ from their original explicit selections")
    identities = [(item["attempt_id"], item["id"]) for item in selected]
    if len(set(identities)) != len(identities):
        raise ValueError("Activity recovery file identities overlap")
    return bounded_index(selected, budget)
