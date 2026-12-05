"""A changed boot requires fresh absence, never an inferred execution outcome."""

from uuid import UUID

from .work_stop import _matches


def boot_observation_supported(identity, observation):
    before = observation.get("boot_before")
    after = observation.get("boot_after")
    if not isinstance(before, str) or before != after:
        return False
    try:
        if str(UUID(before)) != before:
            return False
    except ValueError:
        return False
    if before == identity["boot_id"]:
        return True
    # A former boot cannot retain its process, but a current namesake or
    # lingering cgroup must still prevent an absence claim.
    return observation.get("cgroup") == {
        "exists": False,
        "populated": None,
    } and all(
        isinstance(values, dict)
        and values.get("LoadState") == "not-found"
        and _matches(values, identity)
        for values in (observation.get("systemd_before"), observation.get("systemd_after"))
    )
