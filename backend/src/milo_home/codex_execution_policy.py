"""Native execution profiles; the application never makes approval decisions."""

import json
from enum import Enum


class NativeExecutionPolicy(Enum):
    LEGACY_DIRECT = "legacy_direct"
    AUTO_REVIEW = "auto_review"

    def startup_arguments(self):
        if self is not NativeExecutionPolicy.AUTO_REVIEW:
            return []
        settings = {
            "sandbox_mode": "workspace-write",
            "approval_policy": "on-request",
            "approvals_reviewer": "auto_review",
        }
        return [
            part
            for name, value in settings.items()
            for part in ("-c", name + "=" + json.dumps(value))
        ]

    def resume_parameters(self):
        if self is NativeExecutionPolicy.AUTO_REVIEW:
            return {
                "sandbox": "workspace-write",
                "approvalPolicy": "on-request",
                "approvalsReviewer": "auto_review",
            }
        return {
            "sandbox": "danger-full-access",
            "approvalPolicy": "never",
        }

    def matches(self, response):
        sandbox = response.get("sandbox", {})
        if not isinstance(sandbox, dict):
            return False
        if self is NativeExecutionPolicy.AUTO_REVIEW:
            return (
                sandbox.get("type") == "workspaceWrite"
                and response.get("approvalPolicy") == "on-request"
                and response.get("approvalsReviewer") == "auto_review"
            )
        return (
            sandbox.get("type") == "dangerFullAccess" and response.get("approvalPolicy") == "never"
        )
