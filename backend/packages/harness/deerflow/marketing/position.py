"""Marketing position projections built on the shared incubation contracts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import Field, field_validator, model_validator

from deerflow.agent_work.authority import RoleAuthority
from deerflow.agent_work.position import PositionRef
from deerflow.incubation.account_audience import AccountAudienceRouteDraft
from deerflow.incubation.account_direction import AccountDirectionRepository
from deerflow.incubation.contracts import IncubationContract, LogicalAccountRef, ProjectRef


def _clean_ids(value: tuple[str, ...]) -> tuple[str, ...]:
    cleaned = tuple(item.strip() for item in value if item.strip())
    if len(set(cleaned)) != len(cleaned):
        raise ValueError("artifact ids must be unique")
    return tuple(sorted(cleaned))


class MarketingPositionBinding(IncubationContract):
    """The owner/project/account scope used by one marketing position run."""

    project: ProjectRef
    logical_account: LogicalAccountRef
    position_ref: PositionRef
    subject_artifact_ids: tuple[str, ...] = ()
    audience_artifact_id: str | None = None
    direction_artifact_id: str | None = None

    @field_validator("subject_artifact_ids")
    @classmethod
    def normalize_subject_artifact_ids(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _clean_ids(value)

    @field_validator("audience_artifact_id", "direction_artifact_id")
    @classmethod
    def normalize_optional_artifact_id(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @model_validator(mode="after")
    def validate_scope(self) -> MarketingPositionBinding:
        if self.logical_account.owner_user_id != self.project.owner_user_id:
            raise ValueError("logical account owner must match marketing position project")
        if self.logical_account.project_id != self.project.project_id:
            raise ValueError("logical account project must match marketing position project")
        return self


@dataclass(frozen=True, slots=True)
class MarketingPositionRuntime:
    """The authority and repository bound to one marketing position run."""

    binding: MarketingPositionBinding
    authority: RoleAuthority
    repository: AccountDirectionRepository


class MarketingBootstrapBrief(IncubationContract):
    """A provisional account-start projection with references to shared facts."""

    source_user_text: str = Field(min_length=1, max_length=8_000)
    subject_kind: Literal["user_business", "agent_self"]
    channel: str | None = None
    objective: str = Field(min_length=1, max_length=2_000)
    audience_route: AccountAudienceRouteDraft | None = None
    binding: MarketingPositionBinding
    frame_artifact_id: str = Field(min_length=1, max_length=128)
    subject_artifact_ids: tuple[str, ...]
    unknowns: tuple[str, ...] = ()
    proposal_persistence_requested: bool = False

    @field_validator("source_user_text", "objective")
    @classmethod
    def normalize_required_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("brief text cannot be blank")
        return value

    @field_validator("channel")
    @classmethod
    def normalize_channel(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None

    @field_validator("subject_artifact_ids")
    @classmethod
    def normalize_brief_subject_ids(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _clean_ids(value)

    @field_validator("unknowns")
    @classmethod
    def normalize_unknowns(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned = tuple(item.strip() for item in value if item.strip())
        return tuple(dict.fromkeys(cleaned))

    @model_validator(mode="after")
    def validate_subject_lineage(self) -> MarketingBootstrapBrief:
        if self.subject_artifact_ids != self.binding.subject_artifact_ids:
            raise ValueError("brief subject artifacts must match the marketing position binding")
        return self


__all__ = ["MarketingBootstrapBrief", "MarketingPositionBinding", "MarketingPositionRuntime"]
