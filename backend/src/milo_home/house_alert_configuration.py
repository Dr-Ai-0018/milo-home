"""Read the fixed alert registration without importing intake or execution services."""


def configuration(connection):
    if connection.execute("PRAGMA user_version").fetchone()[0] < 43:
        return None
    return connection.execute(
        "SELECT r.* FROM house_alert_revisions r JOIN house_alert_policy p "
        "ON p.revision=r.revision WHERE p.id=1"
    ).fetchone()
