"""An explicit aggregate over immutable authoritative token identities."""

import re
from pathlib import Path
from uuid import UUID

from pydantic import Field, StrictBool, model_validator

from .activity_billing_models import BillingSnapshot
from .interaction_timing import Epoch, InteractionModel


class BillingSource(InteractionModel):
    source_id: UUID
    token_id: int = Field(strict=True, gt=0)
    key_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    reader: Path
    allowed_models: list[str] = Field(min_length=1, max_length=64)

    @property
    def key(self):
        return f"{self.source_id}:{self.token_id}"

    @model_validator(mode="after")
    def canonical_reader(self):
        if (
            not self.reader.is_absolute()
            or ".." in self.reader.parts
            or any(ord(character) < 32 for character in str(self.reader))
        ):
            raise ValueError("Billing reader must have a canonical absolute path")
        if len(set(self.allowed_models)) != len(self.allowed_models) or any(
            not re.fullmatch(r"[^\s\x00-\x1f*?]{1,200}", model) for model in self.allowed_models
        ):
            raise ValueError("Billing models must be unique explicit model identities")
        return self


class SharedBillingRegistration(InteractionModel):
    version: int = Field(strict=True, ge=1, le=1)
    sources: list[BillingSource] = Field(min_length=1, max_length=16)
    quota_per_usd: int = Field(strict=True, gt=0, le=10**9)
    monthly_limit_quota: int = Field(strict=True, gt=0, le=10**12)
    max_age_seconds: int = Field(default=10, strict=True, ge=1, le=30)
    settlement_seconds: int = Field(default=30, strict=True, ge=1, le=300)
    enabled: StrictBool = True

    @model_validator(mode="after")
    def unique_sources(self):
        if len({source.key for source in self.sources}) != len(self.sources) or len(
            {source.key_sha256 for source in self.sources}
        ) != len(self.sources):
            raise ValueError("Billing sources and credential identities must be unique")
        return self


class SharedBillingObservation(InteractionModel):
    version: int = Field(strict=True, ge=1, le=1)
    observed_at: Epoch
    snapshots: list[BillingSnapshot] = Field(min_length=1, max_length=16)
