from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.gateway.routers import scheduled_tasks
from deerflow.marketing.proactive import (
    FIXED_MARKETING_SIGNAL_REVIEW_PROMPT,
    MarketingScheduleBinding,
    create_marketing_signal_schedule,
    run_scheduled_marketing_signal_review,
)


def _binding(**overrides):
    values = {
        "binding_artifact_id": "binding-1",
        "owner_user_id": "owner-1",
        "project_id": "project-1",
        "logical_account_id": "account-1",
        "position_id": "position-1",
        "signal_scope": ("training", "creator economy"),
    }
    values.update(overrides)
    return MarketingScheduleBinding.model_validate(values)


class _TaskRepository:
    def __init__(self):
        self.kwargs = None

    async def create(self, **kwargs):
        self.kwargs = kwargs
        return {"id": kwargs["task_id"], **kwargs}


class _ArtifactRepository:
    def __init__(self, artifact=None):
        self.artifact = artifact

    async def get_artifact(self, artifact_id: str, *, owner_user_id: str):
        if self.artifact is None or artifact_id != self.artifact.artifact_id:
            return None
        if owner_user_id != self.artifact.project.owner_user_id:
            return None
        return self.artifact


@pytest.mark.asyncio
async def test_create_marketing_signal_schedule_uses_server_owned_binding_and_default_window():
    binding = _binding()
    artifact = SimpleNamespace(
        artifact_id=binding.binding_artifact_id,
        artifact_type="marketing_position_binding",
        project=SimpleNamespace(owner_user_id=binding.owner_user_id, project_id=binding.project_id),
        logical_account=SimpleNamespace(logical_account_id=binding.logical_account_id),
        payload=binding.model_dump(mode="json"),
    )
    tasks = _TaskRepository()
    created = await create_marketing_signal_schedule(
        user_id=binding.owner_user_id,
        binding=binding,
        cron="0 9 * * *",
        timezone="UTC",
        task_repository=tasks,
        artifact_repository=_ArtifactRepository(artifact),
    )

    assert created["marketing_binding_artifact_id"] == binding.binding_artifact_id
    assert created["review_window_hours"] == 48
    assert tasks.kwargs["marketing_binding_artifact_id"] == binding.binding_artifact_id
    assert tasks.kwargs["prompt"] == FIXED_MARKETING_SIGNAL_REVIEW_PROMPT
    assert tasks.kwargs["schedule_type"] == "cron"


@pytest.mark.asyncio
async def test_create_marketing_signal_schedule_rejects_forged_scope():
    binding = _binding()
    with pytest.raises(ValueError, match="owner"):
        await create_marketing_signal_schedule(
            user_id="different-owner",
            binding=binding,
            cron="0 9 * * *",
            timezone="UTC",
            task_repository=_TaskRepository(),
            artifact_repository=_ArtifactRepository(),
        )


def test_binding_defaults_and_bounds_review_window():
    assert _binding().review_window_hours == 48
    with pytest.raises(ValidationError):
        _binding(review_window_hours=0)
    with pytest.raises(ValidationError):
        _binding(review_window_hours=169)


def test_schedule_request_rejects_client_scope_fields():
    with pytest.raises(ValidationError):
        scheduled_tasks.ScheduledTaskCreateRequest(
            title="Review",
            prompt="project_id=forged",
            schedule_type="cron",
            schedule_spec={"cron": "0 9 * * *"},
            timezone="UTC",
            project_id="forged-project",
        )


@pytest.mark.asyncio
async def test_router_marketing_schedule_overrides_client_prompt():
    binding = _binding()
    artifact = SimpleNamespace(
        artifact_id=binding.binding_artifact_id,
        artifact_type="marketing_position_binding",
        project=SimpleNamespace(owner_user_id=binding.owner_user_id, project_id=binding.project_id),
        logical_account=SimpleNamespace(logical_account_id=binding.logical_account_id),
        payload=binding.model_dump(mode="json"),
    )
    tasks = _TaskRepository()
    request = SimpleNamespace()
    body = scheduled_tasks.ScheduledTaskCreateRequest(
        title="Client title",
        prompt="forged project/account scope",
        schedule_type="cron",
        schedule_spec={"cron": "0 9 * * *"},
        timezone="UTC",
        marketing_binding_artifact_id=binding.binding_artifact_id,
    )
    user = SimpleNamespace(id=binding.owner_user_id)
    config = SimpleNamespace(scheduler=SimpleNamespace(min_once_delay_seconds=60))
    thread_store = SimpleNamespace(check_access=AsyncMock(return_value=True))
    old = (
        scheduled_tasks.get_scheduled_task_repo,
        scheduled_tasks.get_incubation_ledger_repo,
        scheduled_tasks.get_thread_store,
        scheduled_tasks.get_config,
        scheduled_tasks.get_optional_user_from_request,
    )
    try:
        scheduled_tasks.get_scheduled_task_repo = lambda _request: tasks
        scheduled_tasks.get_incubation_ledger_repo = lambda _request: _ArtifactRepository(artifact)
        scheduled_tasks.get_thread_store = lambda _request: thread_store
        scheduled_tasks.get_config = lambda: config
        scheduled_tasks.get_optional_user_from_request = AsyncMock(return_value=user)
        created = await scheduled_tasks.create_scheduled_task.__wrapped__(request=request, body=body)
    finally:
        (
            scheduled_tasks.get_scheduled_task_repo,
            scheduled_tasks.get_incubation_ledger_repo,
            scheduled_tasks.get_thread_store,
            scheduled_tasks.get_config,
            scheduled_tasks.get_optional_user_from_request,
        ) = old

    assert created["prompt"] == FIXED_MARKETING_SIGNAL_REVIEW_PROMPT
    assert created["marketing_binding_artifact_id"] == binding.binding_artifact_id


@pytest.mark.asyncio
async def test_run_scheduled_review_requires_server_metadata_and_delegates_to_factory():
    runtime = SimpleNamespace()
    factory = SimpleNamespace(from_binding_artifact=AsyncMock(return_value=runtime))
    review = SimpleNamespace(run_id="review-1")
    runtime.run_signal_review = AsyncMock(return_value=review)

    result = await run_scheduled_marketing_signal_review(
        binding_artifact_id="binding-1",
        scheduled_run_metadata={
            "marketing_binding_artifact_id": "binding-1",
            "scheduled_trigger": "scheduled",
            "scheduled_owner_user_id": "owner-1",
            "context": {"non_interactive": True},
        },
        runtime_factory=factory,
    )

    assert result is review
    factory.from_binding_artifact.assert_awaited_once_with(binding_artifact_id="binding-1", owner_user_id="owner-1")
    runtime.run_signal_review.assert_awaited_once()


@pytest.mark.asyncio
async def test_run_scheduled_review_rejects_metadata_binding_mismatch():
    factory = SimpleNamespace(from_binding_artifact=AsyncMock())
    with pytest.raises(ValueError, match="binding"):
        await run_scheduled_marketing_signal_review(
            binding_artifact_id="binding-1",
            scheduled_run_metadata={"marketing_binding_artifact_id": "other-binding"},
            runtime_factory=factory,
        )
