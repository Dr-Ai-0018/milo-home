"""Integer gateway accounting and an immutable activity-only billing registration."""

import hashlib
import re
from datetime import datetime
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import Field, StrictBool, model_validator

from .interaction_timing import Epoch, InteractionModel


def month_at(timestamp):
    return datetime.fromtimestamp(timestamp, ZoneInfo("Asia/Shanghai")).strftime("%Y-%m")


def credential_digest(credential):
    return hashlib.sha256(credential.removeprefix("sk-").encode()).hexdigest()


class BillingRegistration(InteractionModel):
    version: int = Field(strict=True, ge=1, le=1)
    source_id: UUID
    token_id: int = Field(strict=True, gt=0)
    key_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reader: Path
    activity_profile: Path
    native_profile: Path
    quota_per_usd: int = Field(strict=True, gt=0, le=10**9)
    monthly_limit_quota: int = Field(strict=True, gt=0, le=10**12)
    max_age_seconds: int = Field(default=10, strict=True, ge=1, le=30)
    settlement_seconds: int = Field(default=30, strict=True, ge=1, le=300)
    enabled: StrictBool = True

    @model_validator(mode="after")
    def canonical_paths(self):
        for path in (self.reader, self.activity_profile, self.native_profile):
            # ServiceDatabase validates records while temporarily using the DB
            # account. Do filesystem identity checks only outside that scope.
            if not path.is_absolute() or ".." in path.parts or any(ord(c) < 32 for c in str(path)):
                raise ValueError("Billing paths must be canonical absolute paths")
        return self


class BillingMonth(InteractionModel):
    month: str = Field(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")
    quota: int = Field(strict=True, ge=0)
    log_count: int = Field(strict=True, ge=0)
    max_log_id: int = Field(strict=True, ge=0)


class BillingSnapshot(InteractionModel):
    version: int = Field(strict=True, ge=1, le=1)
    source_id: UUID
    observed_at: Epoch
    token_id: int = Field(strict=True, gt=0)
    key_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    enabled: StrictBool
    expires_at: int = Field(strict=True, ge=-1)
    unlimited: StrictBool
    available_quota: int = Field(strict=True, ge=0)
    used_quota: int = Field(strict=True, ge=0)
    quota_per_usd: int = Field(strict=True, gt=0)
    months: list[BillingMonth] = Field(max_length=512)
    models: list[str] = Field(max_length=64)

    @model_validator(mode="after")
    def complete_months(self):
        if len({item.month for item in self.months}) != len(self.months):
            raise ValueError("Duplicate billing months")
        if any(not re.fullmatch(r"[^\s\x00-\x1f]{1,200}", model) for model in self.models):
            raise ValueError("Invalid billed model")
        if any(
            item.log_count == 0
            and (item.quota != 0 or item.max_log_id != 0)
            or item.log_count > 0
            and item.max_log_id < item.log_count
            for item in self.months
        ):
            raise ValueError("Billing month counters differ")
        if self.log_count > 0 and not self.models:
            raise ValueError("Billed model evidence is missing")
        if max(self.total, self.log_count, self.used_quota, self.available_quota) > 2**63 - 1:
            raise ValueError("Billing values exceed the persistent integer range")
        return self

    @property
    def total(self):
        return sum(item.quota for item in self.months)

    @property
    def log_count(self):
        return sum(item.log_count for item in self.months)
