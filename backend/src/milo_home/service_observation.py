"""Read timer evidence without trusting configuration or one finite invocation."""

import subprocess

from .automatic_services import SERVICE_TTL, observation_current
from .reply_status import ReplyServiceView


def timer_active(unit):
    try:
        result = subprocess.run(
            ["systemctl", "show", unit, "-p", "ActiveState", "-p", "Triggers", "-p", "LoadState"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    values = dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)
    return bool(
        result.returncode == 0
        and values.get("LoadState") == "loaded"
        and values.get("ActiveState") == "active"
        and unit.removesuffix(".timer") + ".service" in values.get("Triggers", "").split()
    )


def reply_service_view(row, owner, now, boot, *, network=None, publication=None):
    if row is None or row["owner_id"] != owner:
        return ReplyServiceView()
    if not observation_current(row, now, boot):
        invalid = (
            (row["checked_boot"] is not None and row["checked_boot"] != boot)
            or row["updated_at"] > now
            or (row["checked_at"] or 0) > now
        )
        return ReplyServiceView(
            reason="clock_or_boot_invalid" if invalid else "observation_expired"
        )
    values = {
        "observed_at": row["checked_at"],
        "valid_until": row["checked_at"] + SERVICE_TTL,
    }
    if network:
        values.update(
            failure_category=network["category"],
            failure_at=network["failed_at"],
            retry_at=network["retry_at"],
        )
    if row["fault_code"]:
        if row["fault_code"] == "publication_pending":
            return ReplyServiceView(
                state="faulted",
                reason="publication_exhausted"
                if publication and publication["attempts"] >= 3
                else "publication_pending",
                **values,
            )
        return ReplyServiceView(state="faulted", reason="execution_fault", **values)
    if not row["enabled"]:
        return ReplyServiceView(state="disabled", reason="explicitly_disabled", **values)
    if network and network["clock_invalid"]:
        return ReplyServiceView(reason="clock_or_boot_invalid")
    if network and network["blocked_reason"]:
        return ReplyServiceView(state="faulted", reason="dependency_blocked", **values)
    if network and network["retry_at"]:
        values["valid_until"] = min(values["valid_until"], network["retry_at"])
        return ReplyServiceView(state="cooldown", reason="dependency_cooldown", **values)
    if row["timer_active"]:
        return ReplyServiceView(state="scheduled", reason="check_current", **values)
    return ReplyServiceView(reason="observation_missing")
