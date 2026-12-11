"""Read backup cadence without importing either collector or the backup engine."""

import hashlib
import re

from .house_collectors import integer
from .house_source_files import json_object

TROUBLED = {"failed", "blocked", "needs_reconciliation", "retry_exhausted", "verification_pending"}
KNOWN_STATUSES = TROUBLED | {"running", "deferred", "verified", "never_verified"}
BACKUP_CLASSES = ("db-core", "app-files", "milo-paired", "host-files")


def backup_policies(content):
    config = json_object(content)
    if type(config.get("version")) is not int or config["version"] != 1:
        raise ValueError("Unsupported backup configuration")
    classes = config.get("classes")
    if not isinstance(classes, dict) or set(classes) != set(BACKUP_CLASSES):
        raise ValueError("Current backup classes are unavailable")
    policies = {}
    for name, policy in classes.items():
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,55}", name) or not isinstance(policy, dict):
            raise ValueError("Invalid backup class")
        interval = integer(policy.get("interval_seconds"), minimum=1)
        stale = integer(policy.get("stale_seconds"), minimum=interval)
        warn = policy.get("warn_when_due", False)
        if type(warn) is not bool:
            raise ValueError("Invalid backup warning policy")
        policies[name] = (interval, stale, warn)
    return hashlib.sha256(content).hexdigest(), policies
