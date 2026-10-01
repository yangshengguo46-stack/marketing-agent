from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class PositionRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    organization_id: str | None = Field(default=None, max_length=128)
    department_id: str | None = Field(default=None, max_length=128)
    position_template_id: str | None = Field(default=None, max_length=128)
    position_id: str | None = Field(default=None, max_length=128)
    assignment_id: str | None = Field(default=None, max_length=128)

    @field_validator("organization_id", "department_id", "position_template_id", "position_id", "assignment_id")
    @classmethod
    def reject_blank_ids(cls, value: str | None) -> str | None:
        if value is not None and not value:
            raise ValueError("position IDs cannot be blank")
        return value

    def has_reference(self) -> bool:
        return any(value is not None for value in self.model_dump().values())

    @model_validator(mode="after")
    def reject_empty_reference(self) -> PositionRef:
        # An empty PositionRef is useful for read-only interpretation, but a
        # writable frame enforces has_reference() at the frame boundary.
        return self
