from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from app.gateway.routers import scheduled_tasks
from deerflow.agent_work.position import PositionRef
from deerflow.incubation.account_audience import AccountAudienceDecision, AccountAudienceRouteDraft, MarketingSubjectSnapshot
from deerflow.incubation.contracts import ArtifactEnvelope, LogicalAccountRef, ProjectRef
from deerflow.marketing.position import MarketingPositionBinding
from deerflow.marketing.proactive import (
    FIXED_MARKETING_SIGNAL_REVIEW_PROMPT,
    LedgerMarketingRuntimeFactory,
    MarketingScheduleBinding,
    create_marketing_signal_schedule,
    run_scheduled_marketing_signal_review,
)
from deerflow.marketing.signals import SignalReviewRun, SignalWindow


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
        thread_id="thread-bound",
        context_mode="reuse_thread",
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
            thread_id="thread-bound",
            context_mode="reuse_thread",
        )


def test_binding_defaults_and_bounds_review_window():
    assert _binding().review_window_hours == 48
    with pytest.raises(ValidationError):
        _binding(review_window_hours=0)
    with pytest.raises(ValidationError):
        _binding(review_window_hours=169)


@pytest.mark.parametrize("scope_field", ["project_id", "logical_account_id", "position_id"])
def test_schedule_request_rejects_client_scope_fields(scope_field):
    with pytest.raises(ValidationError):
        scheduled_tasks.ScheduledTaskCreateRequest(
            title="Review",
            prompt="project_id=forged",
            schedule_type="cron",
            schedule_spec={"cron": "0 9 * * *"},
            timezone="UTC",
            **{scope_field: "forged-scope"},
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
        thread_id="thread-bound",
        context_mode="reuse_thread",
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
    now = datetime.now(UTC)
    review = SignalReviewRun(
        run_id="review-1",
        binding=MarketingPositionBinding(
            project=ProjectRef(owner_user_id="owner-1", project_id="project-1"),
            logical_account=LogicalAccountRef(owner_user_id="owner-1", project_id="project-1", logical_account_id="account-1"),
            position_ref=PositionRef(position_id="position-1"),
        ),
        frame_artifact_id="frame-1",
        window=SignalWindow(start=now - timedelta(hours=48), end=now, timezone="UTC"),
    )
    runtime.run_signal_review = AsyncMock(return_value=review)

    result = await run_scheduled_marketing_signal_review(
        binding_artifact_id="binding-1",
        scheduled_run_metadata={
            "marketing_binding_artifact_id": "binding-1",
            "scheduled_trigger": "scheduled",
            "scheduled_owner_user_id": "owner-1",
            "owner_user_id": "owner-1",
            "scheduler_provenance": "deerflow.scheduler.v1",
            "scheduler_non_interactive": True,
            "scheduled_task_id": "task-1",
            "scheduled_task_run_id": "task-run-1",
            "thread_id": "thread-bound",
            "scheduled_for": "2026-10-01T12:00:00+00:00",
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


@pytest.mark.asyncio
async def test_run_scheduled_review_fails_closed_without_exact_scheduler_markers():
    factory = SimpleNamespace(from_binding_artifact=AsyncMock())
    metadata = {
        "marketing_binding_artifact_id": "binding-1",
        "scheduled_trigger": "scheduled",
        "scheduled_owner_user_id": "owner-1",
        "owner_user_id": "owner-1",
        "scheduled_task_id": "task-1",
        "scheduled_task_run_id": "task-run-1",
        "thread_id": "thread-bound",
        "scheduled_for": "2026-10-01T12:00:00+00:00",
    }
    with pytest.raises(ValueError, match="provenance"):
        await run_scheduled_marketing_signal_review(
            binding_artifact_id="binding-1",
            scheduled_run_metadata=metadata,
            runtime_factory=factory,
        )
    metadata["scheduler_provenance"] = "deerflow.scheduler.v1"
    with pytest.raises(ValueError, match="positive non-interactive"):
        await run_scheduled_marketing_signal_review(
            binding_artifact_id="binding-1",
            scheduled_run_metadata=metadata,
            runtime_factory=factory,
        )


@pytest.mark.asyncio
async def test_ledger_runtime_persists_blocked_review_receipt():
    project = ProjectRef(owner_user_id="owner-1", project_id="project-1")
    account = LogicalAccountRef(owner_user_id="owner-1", project_id="project-1", logical_account_id="account-1")
    binding = _binding()
    artifact = ArtifactEnvelope.seal(
        project=project,
        logical_account=account,
        artifact_type="marketing_position_binding",
        version=1,
        payload={key: value for key, value in binding.model_dump(mode="json").items() if key != "binding_artifact_id"},
        parents=(),
        created_at=datetime.now(UTC),
        source_thread_id="thread-bound",
        source_run_id="run-bootstrap",
    )

    class _Ledger:
        def __init__(self):
            self.saved = []

        async def get_artifact(self, artifact_id, *, owner_user_id):
            if artifact_id == artifact.artifact_id and owner_user_id == "owner-1":
                return artifact
            return next((item for item in self.saved if item.artifact_id == artifact_id), None)

        async def put_artifact(self, value):
            self.saved.append(value)
            return value

    ledger = _Ledger()
    runtime = await LedgerMarketingRuntimeFactory(ledger).from_binding_artifact(
        binding_artifact_id=artifact.artifact_id,
        owner_user_id="owner-1",
    )
    review = await runtime.run_signal_review(
        scheduled_run_metadata={
            "scheduled_task_id": "task-1",
            "scheduled_task_run_id": "task-run-1",
            "thread_id": "thread-bound",
            "run_id": "run-1",
            "scheduled_for": "2026-10-01T12:00:00+00:00",
        }
    )
    assert review.topic_proposals == ()
    assert review.limitations == ("signal_provider_not_configured",)
    assert ledger.saved[0].artifact_type == "signal_review_run"

    runtime = await LedgerMarketingRuntimeFactory(ledger).from_binding_artifact(
        binding_artifact_id=artifact.artifact_id,
        owner_user_id="owner-1",
    )
    replay = await runtime.run_signal_review(
        scheduled_run_metadata={
            "scheduled_task_id": "task-1",
            "scheduled_task_run_id": "task-run-2",
            "thread_id": "thread-bound",
            "run_id": "run-1",
            "scheduled_for": "2026-10-01T12:00:00+00:00",
        }
    )
    assert replay == review
    assert len(ledger.saved) == 1


@pytest.mark.asyncio
async def test_configured_ledger_runtime_reads_bound_scope_persists_topics_and_reuses_occurrence():
    project = ProjectRef(owner_user_id="owner-1", project_id="project-1")
    account = LogicalAccountRef(owner_user_id="owner-1", project_id="project-1", logical_account_id="account-1")
    due = datetime(2026, 10, 1, 12, tzinfo=UTC)
    binding = _binding()
    binding_artifact = ArtifactEnvelope.seal(
        project=project,
        logical_account=account,
        artifact_type="marketing_position_binding",
        version=1,
        payload=binding.model_dump(mode="json", exclude={"binding_artifact_id"}),
        parents=(),
        created_at=due,
        source_thread_id="thread-bound",
        source_run_id="bootstrap",
    )
    subject = MarketingSubjectSnapshot(
        subject_kind="user_business",
        subject_expression="Creator training",
        source_user_request="We offer creator training",
        business_facts=("Creator training",),
    )
    route = AccountAudienceRouteDraft(
        option_id="creators",
        name="Creators",
        business_role="training",
        market_relationship="training",
        account_objective="help creators",
        payer_or_contracting_party="creators",
        decision_makers="creators",
        users_or_beneficiaries="creators",
        target_people="creators",
        target_need="training",
        desired_action="learn",
        market_scope="creator economy",
        content_audience="new creators",
        recurring_interest="creator training",
        rationale="business scope",
    )
    audience = AccountAudienceDecision(
        revision_number=1,
        decision_status="resolved",
        subject=subject,
        route_options=(route,),
        recommended_option_id="creators",
        selected_option_id="creators",
        choice_reason="one route",
    )
    audience_artifact = ArtifactEnvelope.seal(
        project=project,
        logical_account=account,
        artifact_type="account_audience_decision",
        version=1,
        payload=audience.model_dump(mode="json"),
        parents=(),
        created_at=due,
        source_thread_id="thread-bound",
        source_run_id="bootstrap",
    )

    class Ledger:
        def __init__(self):
            self.artifacts = {item.artifact_id: item for item in (binding_artifact, audience_artifact)}
            self.writes = []

        async def get_artifact(self, artifact_id, *, owner_user_id):
            item = self.artifacts.get(artifact_id)
            return item if item and item.project.owner_user_id == owner_user_id else None

        async def list_artifacts(self, project, *, logical_account=None, artifact_type=None):
            return [item for item in self.artifacts.values() if item.project == project and item.logical_account == logical_account and (artifact_type is None or item.artifact_type == artifact_type)]

        async def put_artifact(self, artifact):
            self.writes.append(artifact)
            self.artifacts[artifact.artifact_id] = artifact
            return artifact

    class Provider:
        def __init__(self):
            self.calls = []

        async def read(self, *, window, scope):
            self.calls.append((window, scope))
            return [
                {
                    "signal_id": "training-1",
                    "title": "Creator training demand",
                    "summary": "Creators need training",
                    "source_uri": "https://example.com/creator-training",
                    "observed_at": due,
                    "credibility": "high",
                    "scope": "creator economy",
                }
            ]

    ledger, provider = Ledger(), Provider()
    metadata = {
        "scheduled_task_id": "task-1",
        "scheduled_task_run_id": "attempt-1",
        "run_id": "run-1",
        "thread_id": "thread-bound",
        "scheduled_for": due.isoformat(),
        "scope": ("forged prompt scope",),
        "subject": {"subject_expression": "forged"},
    }
    runtime = await LedgerMarketingRuntimeFactory(ledger, signal_provider=provider).from_binding_artifact(
        binding_artifact_id=binding_artifact.artifact_id,
        owner_user_id="owner-1",
    )
    review = await runtime.run_signal_review(scheduled_run_metadata=metadata)
    assert len(provider.calls) == 1
    assert set(provider.calls[0][1]) == set(binding.signal_scope)
    assert provider.calls[0][0].end == due
    assert provider.calls[0][0].start == due - timedelta(hours=48)
    assert len(review.topic_proposals) == 1
    assert review.topic_proposals[0].content_audience == "new creators"
    assert {item.artifact_type for item in ledger.writes} >= {"topic_proposal", "signal_review_run"}
    receipt = next(item for item in ledger.writes if item.artifact_type == "signal_review_run")
    assert receipt.payload == review.model_dump(mode="json")
    write_count = len(ledger.writes)
    # A recreated runtime and new attempt must reuse the durable occurrence.
    runtime = await LedgerMarketingRuntimeFactory(ledger, signal_provider=provider).from_binding_artifact(
        binding_artifact_id=binding_artifact.artifact_id,
        owner_user_id="owner-1",
    )
    replay = await runtime.run_signal_review(scheduled_run_metadata={**metadata, "scheduled_task_run_id": "attempt-2", "run_id": "run-2"})
    assert replay == review
    assert len(provider.calls) == 1
    assert len(ledger.writes) == write_count
    assert next(item.artifact_id for item in ledger.writes if item.artifact_type == "signal_review_run") == receipt.artifact_id
