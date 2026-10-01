"""Server-owned scheduled marketing signal reviews.

The scheduler stores only the immutable binding-artifact id.  At dispatch time
the normal Gateway run receives that id as metadata; the marketing runtime then
resolves the artifact again under the authenticated owner before reading any
signals.  This keeps prompts and schedule JSON from becoming a scope selector.
"""

from __future__ import annotations

import inspect
import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator

from deerflow.marketing.position import MarketingPositionRuntime
from deerflow.scheduler.schedules import next_run_at, normalize_cron_expression, validate_timezone

FIXED_MARKETING_SIGNAL_REVIEW_PROMPT = (
    "Review the latest authorized marketing signals for the bound position. Return evidence-backed topic proposals or explicit blockers. Do not confirm directions, publish, message, spend, or take external actions."
)


class MarketingScheduleBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    binding_artifact_id: str = Field(min_length=1, max_length=80)
    owner_user_id: str = Field(min_length=1, max_length=64)
    project_id: str = Field(min_length=1, max_length=64)
    logical_account_id: str = Field(min_length=1, max_length=64)
    position_id: str = Field(min_length=1, max_length=128)
    signal_scope: tuple[str, ...] = Field(min_length=1, max_length=64)
    review_window_hours: int = Field(default=48, ge=1, le=168)
    notify_channel: Literal["thread"] = "thread"

    @field_validator("signal_scope")
    @classmethod
    def normalize_signal_scope(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned = tuple(dict.fromkeys(item.strip() for item in value if item.strip()))
        if not cleaned:
            raise ValueError("signal_scope must contain at least one value")
        return cleaned


class MarketingRuntimeFactory(Protocol):
    async def from_binding_artifact(self, *, binding_artifact_id: str, owner_user_id: str) -> MarketingPositionRuntime: ...


def _artifact_value(artifact: Any, name: str, default: Any = None) -> Any:
    if isinstance(artifact, Mapping):
        return artifact.get(name, default)
    return getattr(artifact, name, default)


async def load_marketing_schedule_binding(
    *,
    binding_artifact_id: str,
    owner_user_id: str,
    artifact_repository: Any,
) -> MarketingScheduleBinding:
    """Resolve and validate one owner-scoped binding artifact.

    The envelope's owner/project/account fields are authoritative.  Payload
    fields are checked against them so a replayed or forged payload cannot
    redirect a task to another account.
    """

    getter = getattr(artifact_repository, "get_artifact", None)
    if getter is None:
        raise ValueError("marketing binding artifacts require an owner-scoped repository")
    artifact = await getter(binding_artifact_id, owner_user_id=owner_user_id)
    if artifact is None:
        raise ValueError("marketing binding artifact is unavailable")
    if _artifact_value(artifact, "artifact_id") != binding_artifact_id:
        raise ValueError("marketing binding artifact id does not match")
    artifact_type = _artifact_value(artifact, "artifact_type")
    if artifact_type not in {"marketing_position_binding", "marketing_schedule_binding"}:
        raise ValueError("artifact is not a marketing position binding")
    envelope_project = _artifact_value(artifact, "project")
    envelope_owner = _artifact_value(envelope_project, "owner_user_id")
    envelope_project_id = _artifact_value(envelope_project, "project_id")
    envelope_account = _artifact_value(artifact, "logical_account")
    envelope_account_id = _artifact_value(envelope_account, "logical_account_id")
    if envelope_owner != owner_user_id:
        raise ValueError("marketing binding artifact owner does not match user")
    payload = _artifact_value(artifact, "payload", {})
    if not isinstance(payload, Mapping):
        raise ValueError("marketing binding artifact payload is invalid")
    values = dict(payload)
    values.setdefault("binding_artifact_id", binding_artifact_id)
    values.setdefault("owner_user_id", envelope_owner)
    values.setdefault("project_id", envelope_project_id)
    values.setdefault("logical_account_id", envelope_account_id)
    binding = MarketingScheduleBinding.model_validate(values)
    if binding.binding_artifact_id != binding_artifact_id or binding.owner_user_id != owner_user_id or binding.project_id != envelope_project_id or binding.logical_account_id != envelope_account_id:
        raise ValueError("marketing binding artifact scope does not match its envelope")
    return binding


async def create_marketing_signal_schedule(
    *,
    user_id: str,
    binding: MarketingScheduleBinding,
    cron: str,
    timezone: str,
    task_repository: Any,
    artifact_repository: Any,
    title: str = "Marketing signal review",
    thread_id: str | None = None,
    context_mode: str = "fresh_thread_per_run",
) -> dict[str, Any]:
    """Create an ordinary scheduled task bound to a server-owned artifact."""

    if binding.owner_user_id != user_id:
        raise ValueError("marketing binding owner does not match user")
    resolved = await load_marketing_schedule_binding(
        binding_artifact_id=binding.binding_artifact_id,
        owner_user_id=user_id,
        artifact_repository=artifact_repository,
    )
    if resolved != binding:
        raise ValueError("marketing binding is not the server-owned artifact")
    if context_mode not in {"fresh_thread_per_run", "reuse_thread"}:
        raise ValueError("unsupported context_mode")
    if context_mode == "reuse_thread" and not thread_id:
        raise ValueError("reuse_thread requires thread_id")
    validate_timezone(timezone)
    normalized_cron = normalize_cron_expression(cron)
    schedule_spec = {"cron": normalized_cron}
    run_at = next_run_at("cron", schedule_spec, timezone, now=datetime.now(UTC))
    task = await task_repository.create(
        task_id=f"task-{uuid.uuid4().hex}",
        user_id=user_id,
        thread_id=thread_id,
        context_mode=context_mode,
        assistant_id="lead_agent",
        title=title,
        prompt=FIXED_MARKETING_SIGNAL_REVIEW_PROMPT,
        schedule_type="cron",
        schedule_spec=schedule_spec,
        timezone=timezone,
        next_run_at=run_at,
        marketing_binding_artifact_id=binding.binding_artifact_id,
    )
    result = dict(task)
    result["marketing_binding_artifact_id"] = binding.binding_artifact_id
    result["review_window_hours"] = binding.review_window_hours
    return result


async def run_scheduled_marketing_signal_review(
    *,
    binding_artifact_id: str,
    scheduled_run_metadata: Mapping[str, Any],
    runtime_factory: MarketingRuntimeFactory,
) -> Any:
    """Resolve a binding and invoke the runtime's bounded review operation."""

    metadata_id = scheduled_run_metadata.get("marketing_binding_artifact_id")
    if metadata_id != binding_artifact_id:
        raise ValueError("scheduled run binding metadata does not match binding artifact")
    trigger = scheduled_run_metadata.get("scheduled_trigger")
    if trigger not in {None, "scheduled"}:
        raise ValueError("marketing signal reviews must run from the scheduler")
    context = scheduled_run_metadata.get("context")
    if isinstance(context, Mapping) and context.get("non_interactive") is False:
        raise ValueError("marketing signal reviews require non-interactive context")
    owner_user_id = scheduled_run_metadata.get("owner_user_id") or scheduled_run_metadata.get("scheduled_owner_user_id")
    if not isinstance(owner_user_id, str) or not owner_user_id.strip():
        raise ValueError("scheduled run is missing its server-owned marketing binding owner")
    runtime = await runtime_factory.from_binding_artifact(
        binding_artifact_id=binding_artifact_id,
        owner_user_id=owner_user_id,
    )
    for method_name in ("run_signal_review", "review_signals", "run_marketing_signal_review"):
        method = getattr(runtime, method_name, None)
        if method is None:
            continue
        if "scheduled_run_metadata" in inspect.signature(method).parameters:
            result = method(scheduled_run_metadata=scheduled_run_metadata)
        else:
            result = method()
        return await result if inspect.isawaitable(result) else result
    raise ValueError("marketing runtime does not provide a signal review operation")


__all__ = [
    "FIXED_MARKETING_SIGNAL_REVIEW_PROMPT",
    "MarketingRuntimeFactory",
    "MarketingScheduleBinding",
    "create_marketing_signal_schedule",
    "load_marketing_schedule_binding",
    "run_scheduled_marketing_signal_review",
]
