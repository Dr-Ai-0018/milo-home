"""A fixed administrator-installed read-only gateway observation, never a shell command."""

import os
import stat
import subprocess

from .activity_billing_models import BillingSnapshot
from .errors import ApiError


def unavailable(code="activity_billing_unavailable"):
    return ApiError(503, code, "活动费用尚未核清，暂不领取下一轮；原结果仍可读取。")


def read_snapshot(registration):
    try:
        path = registration.reader
        metadata = path.lstat()
        if (
            path.resolve() != path
            or not stat.S_ISREG(metadata.st_mode)
            or metadata.st_uid != os.geteuid()
            or metadata.st_mode & 0o022
            or not os.access(path, os.X_OK)
        ):
            raise ValueError("Untrusted billing reader")
        # Do not inherit provider credentials, proxy settings or Python path overrides.
        result = subprocess.run(
            [str(path)],
            capture_output=True,
            timeout=6,
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
            check=False,
        )
        if result.returncode or len(result.stdout) > 64 * 1024:
            raise ValueError("Billing observation failed")
        return BillingSnapshot.model_validate_json(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        # Upstream stderr and malformed bodies are never included in user errors.
        raise unavailable() from None
