"""Trusted RoleOS identity binding for the native Marketing Lead.

The binding is an admission value owned by the authenticated internal launcher.
It is deliberately separate from :class:`PositionRef`: RoleOS identifies the
employee/runtime, while PositionRef continues to identify the Marketing
position and its existing account/project semantics.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from deerflow.agent_work.position import PositionRef

ROLEOS_BINDING_CONTEXT_KEY = "roleos_binding"
ROLEOS_COMPANY_ID = "roleos"
MARKETING_DEPARTMENT_ID = "marketing"
MARKETING_SOURCE_ROLE = "marketing"
MARKETING_MEMBER_ID = "marketing"
MARKETING_NATIVE_OWNER_ID = "roleos:marketing"
MARKETING_ASSISTANT_ID = "lead_agent"


class RoleOSBinding(BaseModel):
    """Immutable RoleOS identity pinned to one native Marketing run."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    company_id: str = Field(min_length=1, max_length=128)
    department_id: str = Field(min_length=1, max_length=128)
    source_role: str = Field(min_length=1, max_length=128)
    member_id: str = Field(min_length=1, max_length=128)
    native_owner_id: str = Field(min_length=1, max_length=256)
    assistant_id: str = Field(min_length=1, max_length=128)
    thread_id: str = Field(min_length=1, max_length=256)
    source_revision: str = Field(min_length=1, max_length=256)

    @field_validator(
        "company_id",
        "department_id",
        "source_role",
        "member_id",
        "native_owner_id",
        "assistant_id",
        "thread_id",
        "source_revision",
    )
    @classmethod
    def reject_blank_values(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("RoleOS binding fields cannot be blank")
        return value

    def validate_marketing_identity(
        self,
        *,
        thread_id: str,
        assistant_id: str | None,
    ) -> None:
        """Validate fixed Marketing identity and request-level pins."""

        expected = {
            "company_id": ROLEOS_COMPANY_ID,
            "department_id": MARKETING_DEPARTMENT_ID,
            "source_role": MARKETING_SOURCE_ROLE,
            "member_id": MARKETING_MEMBER_ID,
            "native_owner_id": MARKETING_NATIVE_OWNER_ID,
            # Marketing's native employee is always the Lead.  The request
            # assistant may be omitted (the Gateway default), but a caller
            # cannot pair a custom assistant with a matching binding.
            "assistant_id": MARKETING_ASSISTANT_ID,
        }
        if assistant_id is not None and assistant_id != MARKETING_ASSISTANT_ID:
            raise ValueError("RoleOS Marketing runs require the fixed lead_agent assistant")
        for field, expected_value in expected.items():
            if getattr(self, field) != expected_value:
                raise ValueError(f"RoleOS Marketing binding {field} does not match the fixed employee identity")
        if self.thread_id != thread_id:
            raise ValueError("RoleOS Marketing binding thread_id does not match the run thread")

    def to_position_ref(self, position_ref: PositionRef | None = None) -> PositionRef:
        """Map the department onto the existing position ref without replacing it.

        Existing position/account/project fields remain authoritative.  The
        mapping only makes the RoleOS department explicit when the native
        position ref has no department, and rejects contradictory metadata.
        """

        current = position_ref or PositionRef(position_id="marketing-position")
        if current.department_id is not None and current.department_id != self.department_id:
            raise ValueError("RoleOS department does not match the Marketing PositionRef")
        if current.department_id == self.department_id:
            return current
        return current.model_copy(update={"department_id": self.department_id})

    @classmethod
    def from_value(cls, value: Any) -> RoleOSBinding:
        """Validate a trusted launcher value, rejecting arbitrary objects."""

        if isinstance(value, cls):
            return value
        if not isinstance(value, Mapping):
            raise ValueError("roleos_binding must be an object")
        return cls.model_validate(dict(value))


def inject_roleos_binding_context(config: dict[str, Any], binding: RoleOSBinding | None, *, peer_tools=None) -> None:
    """Clear caller copies and inject the server-owned binding into runtime context."""

    config.pop('__roleos_peer_tools', None)
    config.pop(ROLEOS_BINDING_CONTEXT_KEY, None)
    metadata = config.get("metadata")
    if isinstance(metadata, dict):
        metadata.pop('__roleos_peer_tools', None)
        metadata.pop(ROLEOS_BINDING_CONTEXT_KEY, None)
    for section in ("configurable", "context"):
        values = config.setdefault(section, {})
        if not isinstance(values, dict):
            raise TypeError(f"run {section} must be a mapping")
        values.pop('__roleos_peer_tools', None)
        values.pop(ROLEOS_BINDING_CONTEXT_KEY, None)
    if binding is not None:
        config["context"][ROLEOS_BINDING_CONTEXT_KEY] = binding.model_dump(mode="json")
        if peer_tools is not None:
            from roleos.peer_tools import PeerTools
            if not isinstance(peer_tools, PeerTools) or any(getattr(peer_tools.employee, name) != getattr(binding, name) for name in ("company_id", "member_id", "native_owner_id", "thread_id", "source_revision", "assistant_id")):
                raise ValueError("RoleOS peer capability differs from the native host binding")
            config["context"]["__roleos_peer_tools"] = peer_tools


__all__ = [
    "MARKETING_ASSISTANT_ID",
    "MARKETING_DEPARTMENT_ID",
    "MARKETING_MEMBER_ID",
    "MARKETING_NATIVE_OWNER_ID",
    "MARKETING_SOURCE_ROLE",
    "ROLEOS_BINDING_CONTEXT_KEY",
    "ROLEOS_COMPANY_ID",
    "RoleOSBinding",
    "inject_roleos_binding_context",
]
