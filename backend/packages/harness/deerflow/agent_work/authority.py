from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _clean_items(value: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(item.strip() for item in value if item.strip())


class RoleAuthority(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    mission: str = Field(min_length=1, max_length=2000)
    readable_scopes: tuple[str, ...] = ()
    writable_artifact_types: tuple[str, ...] = ()
    allowed_actions: tuple[str, ...] = ()
    approval_required_actions: tuple[str, ...] = ()

    @field_validator("readable_scopes", "writable_artifact_types", "allowed_actions", "approval_required_actions")
    @classmethod
    def normalize_items(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return _clean_items(value)

    def can_write(self, artifact_type: str) -> bool:
        return artifact_type.strip() in self.writable_artifact_types

    def requires_approval(self, action: str) -> bool:
        return action.strip() in self.approval_required_actions
