"""Contract-first observations: access, intention, execution and service are separate."""

from typing import Literal
from uuid import UUID

from pydantic import Field, model_validator

from .interaction_timing import Epoch, InteractionModel, Revision


class AutonomousObservation(InteractionModel):
    observed_at: Epoch
    expires_at: Epoch

    @model_validator(mode="after")
    def observation_interval(self):
        if self.expires_at < self.observed_at:
            raise ValueError("An observation cannot expire before it was made")
        return self


class AutonomousAccessView(AutonomousObservation):
    state: Literal["granted", "denied", "unknown"]


class AutonomousPublicationPolicy(InteractionModel):
    mode: Literal["draft_only", "publish_authorized"]
    kinds: list[Literal["note", "work"]] = Field(max_length=2)
    sources: list[Literal["activity_output"]] = Field(max_length=1)

    @model_validator(mode="after")
    def explicit_authorization(self):
        if len(set(self.kinds)) != len(self.kinds):
            raise ValueError("Duplicate publication kinds")
        authorized = self.mode == "publish_authorized"
        if authorized != bool(self.kinds) or authorized != bool(self.sources):
            raise ValueError("Publication requires explicit kinds and sources")
        return self


class AutonomousPolicyView(InteractionModel):
    revision: Revision
    enabled: bool
    starts_paused: bool
    purpose: str = Field(min_length=1, max_length=2000)
    publication: AutonomousPublicationPolicy
    updated_at: Epoch


class AutonomousOpportunityView(InteractionModel):
    id: UUID
    revision: Revision
    policy_revision: Revision
    source: Literal["free_choice", "activity"]
    activity_id: UUID | None
    activity_revision: Revision | None
    state: Literal["scheduled", "claimed", "consumed", "cancelled"]
    due_at: Epoch

    @model_validator(mode="after")
    def real_source(self):
        if self.source == "activity":
            if self.activity_id is None or self.activity_revision is None:
                raise ValueError("An activity opportunity needs its frozen source")
        elif self.activity_id is not None or self.activity_revision is not None:
            raise ValueError("A free choice opportunity is not a fabricated activity")
        return self


class AutonomousAttemptView(AutonomousObservation):
    id: UUID
    sequence: Revision
    revision: Revision
    opportunity_id: UUID
    activity_id: UUID | None
    state: Literal[
        "reserved",
        "running",
        "stopping",
        "completed",
        "failed",
        "cancelled",
        "timed_out",
        "needs_reconciliation",
    ]
    created_at: Epoch
    started_at: Epoch | None
    ended_at: Epoch | None
    deadline_at: Epoch | None
    failure_reason: (
        Literal[
            "execution_failed",
            "invalid_result",
            "host_cpu_limit",
            "output_limit",
            "configuration_error",
            "interrupted",
        ]
        | None
    )

    @model_validator(mode="after")
    def execution_evidence(self):
        terminal = self.state in {"completed", "failed", "cancelled", "timed_out"}
        if terminal != (self.ended_at is not None):
            raise ValueError("Only confirmed terminal attempts have an end time")
        if self.state in {"running", "stopping"} and self.started_at is None:
            raise ValueError("Running attempts require a recorded start")
        return self


class AutonomousActivityView(InteractionModel):
    id: UUID
    sequence: Revision
    revision: Revision
    title: str = Field(min_length=1, max_length=120)
    summary: str = Field(min_length=1, max_length=500)
    state: Literal["planned", "set_aside", "completed", "closed"]
    created_at: Epoch
    updated_at: Epoch


class AutonomousActivityDetail(AutonomousActivityView):
    description: str = Field(min_length=1, max_length=8000)
    next_opportunity: AutonomousOpportunityView | None
    latest_attempt: AutonomousAttemptView | None


class AutonomousActivityPage(InteractionModel):
    activities: list[AutonomousActivityView] = Field(max_length=50)
    next_before: Revision | None


class AutonomousAttemptPage(InteractionModel):
    attempts: list[AutonomousAttemptView] = Field(max_length=50)
    next_before: Revision | None


class AutonomousServiceView(AutonomousObservation):
    state: Literal["scheduled", "disabled", "faulted", "unknown", "cooldown"]
    reason: (
        Literal[
            "not_registered",
            "unavailable",
            "last_start_failed",
            "dependency_cooldown",
            "dependency_blocked",
        ]
        | None
    )
    failure_category: str | None = None
    failure_at: Epoch | None = None
    retry_at: Epoch | None = None


class AutonomousReadiness(InteractionModel):
    state: Literal["ready", "waiting", "blocked", "unknown"]
    reason: (
        Literal[
            "not_due",
            "no_opportunity",
            "schedule",
            "budget",
            "occupancy",
            "paused",
            "disabled",
            "capacity",
            "service_unavailable",
        ]
        | None
    )


class AutonomousOverview(AutonomousObservation):
    policy: AutonomousPolicyView | None
    service: AutonomousServiceView | None
    readiness: AutonomousReadiness
    next_opportunity: AutonomousOpportunityView | None
    current_attempt: AutonomousAttemptView | None


class AutonomousControlInput(InteractionModel):
    action: Literal["pause", "resume"]
    expected_revision: Revision


class AutonomousControlReceipt(InteractionModel):
    operation_id: UUID
    action: Literal["pause", "resume"]
    policy_revision: Revision
    starts_paused: bool
    applied_at: Epoch

    @model_validator(mode="after")
    def pause_is_not_stop(self):
        if self.starts_paused != (self.action == "pause"):
            raise ValueError("Control receipts must reflect the confirmed future-start policy")
        return self


class AutonomousStopInput(InteractionModel):
    expected_revision: Revision


class AutonomousStopReceipt(InteractionModel):
    operation_id: UUID
    attempt_id: UUID
    state: Literal["requested", "confirmed"]
    requested_at: Epoch
    confirmed_at: Epoch | None

    @model_validator(mode="after")
    def confirmed_stop(self):
        if (self.state == "confirmed") != (self.confirmed_at is not None):
            raise ValueError("A stop request is not confirmation of termination")
        if self.confirmed_at is not None and self.confirmed_at < self.requested_at:
            raise ValueError("Stop confirmation cannot precede its request")
        return self
