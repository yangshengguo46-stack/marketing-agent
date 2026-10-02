from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from langgraph.store.memory import InMemoryStore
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
from deerflow.persistence.thread_meta.memory import MemoryThreadMetaStore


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
    thread_store = MemoryThreadMetaStore(InMemoryStore())
    await thread_store.create("thread-bound", user_id=binding.owner_user_id, metadata={"incubation_project_id": binding.project_id, "incubation_logical_account_id": binding.logical_account_id})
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
@pytest.mark.parametrize("source", ["injected", "ledger", "ledger_empty"])
@pytest.mark.parametrize("project_subject", [False, True])
async def test_configured_ledger_runtime_reads_bound_scope_persists_topics_and_reuses_occurrence(source, project_subject):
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
    subject_artifact = ArtifactEnvelope.seal(
        project=project,
        logical_account=None if project_subject else account,
        artifact_type="marketing_subject",
        version=1,
        payload={"business_facts": ["Creator training"]},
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
        basis_artifact_ids=(subject_artifact.artifact_id,),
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
        parents=(subject_artifact.to_parent_ref(),),
        created_at=due,
        source_thread_id="thread-bound",
        source_run_id="bootstrap",
    )

    class Ledger:
        def __init__(self):
            self.artifacts = {item.artifact_id: item for item in (binding_artifact, subject_artifact, audience_artifact)}
            self.writes = []

        async def get_artifact(self, artifact_id, *, owner_user_id):
            item = self.artifacts.get(artifact_id)
            return item if item and item.project.owner_user_id == owner_user_id else None

        async def list_artifacts(self, project, *, logical_account=None, artifact_type=None):
            return [item for item in self.artifacts.values() if item.project == project and (logical_account is None or item.logical_account == logical_account) and (artifact_type is None or item.artifact_type == artifact_type)]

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
    if source == "ledger":
        signal = {
            "signal_id": "training-1",
            "title": "Creator training demand",
            "summary": "Creators need training",
            "source_uri": "https://example.com/creator-training",
            "observed_at": due.isoformat(),
            "credibility": "high",
            "scope": "creator economy",
        }
        for overrides, scope_project, scope_account in [
            ({}, project, account),
            ({"signal_id": "outside-scope", "scope": "forged prompt scope"}, project, account),
            ({"signal_id": "too-old", "observed_at": (due - timedelta(hours=49)).isoformat()}, project, account),
            ({"signal_id": "future", "observed_at": (due + timedelta(seconds=1)).isoformat()}, project, account),
            ({"signal_id": "malformed", "source_uri": "file:///private"}, project, account),
            ({"signal_id": "other-account"}, project, account.model_copy(update={"logical_account_id": "other"})),
            ({"signal_id": "other-project"}, project.model_copy(update={"project_id": "other"}), account.model_copy(update={"project_id": "other"})),
            ({"signal_id": "other-owner"}, project.model_copy(update={"owner_user_id": "other"}), account.model_copy(update={"owner_user_id": "other"})),
        ]:
            item = ArtifactEnvelope.seal(
                project=scope_project,
                logical_account=scope_account,
                artifact_type="signal_evidence",
                version=1,
                payload={**signal, **overrides},
                parents=(),
                created_at=due,
                source_thread_id="thread-bound",
                source_run_id="collected",
            )
            ledger.artifacts[item.artifact_id] = item
    configured_provider = provider if source == "injected" else None
    metadata = {
        "scheduled_task_id": "task-1",
        "scheduled_task_run_id": "attempt-1",
        "run_id": "run-1",
        "thread_id": "thread-bound",
        "scheduled_for": due.isoformat(),
        "scope": ("forged prompt scope",),
        "subject": {"subject_expression": "forged"},
    }
    runtime = await LedgerMarketingRuntimeFactory(ledger, signal_provider=configured_provider).from_binding_artifact(
        binding_artifact_id=binding_artifact.artifact_id,
        owner_user_id="owner-1",
    )
    review = await runtime.run_signal_review(scheduled_run_metadata=metadata)
    if source == "injected":
        assert len(provider.calls) == 1
        assert set(provider.calls[0][1]) == set(binding.signal_scope)
        assert provider.calls[0][0].end == due
        assert provider.calls[0][0].start == due - timedelta(hours=48)
    if source == "ledger_empty":
        assert review.signals == ()
        assert review.topic_proposals == ()
        assert review.limitations == ("no_signals",)
    else:
        assert [item.signal_id for item in review.signals] == ["training-1"]
        assert len(review.topic_proposals) == 1
        assert review.topic_proposals[0].content_audience == "new creators"
        assert {item.artifact_type for item in ledger.writes} >= {"topic_proposal", "signal_review_run"}
    receipt = next(item for item in ledger.writes if item.artifact_type == "signal_review_run")
    frame = next(item for item in ledger.writes if item.artifact_type == "interpretation_frame")
    assert {parent.artifact_id for parent in frame.parents} == {subject_artifact.artifact_id, audience_artifact.artifact_id}
    assert receipt.payload == review.model_dump(mode="json")
    write_count = len(ledger.writes)
    # A recreated runtime and new attempt must reuse the durable occurrence.
    runtime = await LedgerMarketingRuntimeFactory(ledger, signal_provider=configured_provider).from_binding_artifact(
        binding_artifact_id=binding_artifact.artifact_id,
        owner_user_id="owner-1",
    )
    replay = await runtime.run_signal_review(scheduled_run_metadata={**metadata, "scheduled_task_run_id": "attempt-2", "run_id": "run-2"})
    assert replay == review
    assert len(provider.calls) == (1 if source == "injected" else 0)
    assert len(ledger.writes) == write_count
    assert next(item.artifact_id for item in ledger.writes if item.artifact_type == "signal_review_run") == receipt.artifact_id


@pytest.mark.asyncio
@pytest.mark.parametrize("changed_scope", ["other_account", "other_project", "unbound", "other_owner", "deleted"])
async def test_app_review_rechecks_thread_scope_after_review_before_notification(changed_scope):
    from app.gateway.app import run_marketing_review_for_app

    binding = _binding()
    artifact = SimpleNamespace(
        artifact_id=binding.binding_artifact_id,
        artifact_type="marketing_position_binding",
        project=ProjectRef(owner_user_id="owner-1", project_id="project-1"),
        logical_account=LogicalAccountRef(owner_user_id="owner-1", project_id="project-1", logical_account_id="account-1"),
        payload=binding.model_dump(mode="json"),
    )
    thread_store = MemoryThreadMetaStore(InMemoryStore())
    original_scope = {"incubation_project_id": "project-1", "incubation_logical_account_id": "account-1"}
    await thread_store.create("thread-bound", user_id="owner-1", metadata=original_scope)
    review = SignalReviewRun(
        run_id="signal-review-1",
        binding=MarketingPositionBinding(project=artifact.project, logical_account=artifact.logical_account, position_ref=PositionRef(position_id="position-1")),
        frame_artifact_id="frame-1",
        window=SignalWindow(start=datetime(2026, 9, 29, tzinfo=UTC), end=datetime(2026, 10, 1, tzinfo=UTC), timezone="UTC"),
        limitations=("no_signals",),
    )

    async def review_then_rebind(**kwargs):
        if changed_scope == "deleted":
            await thread_store.delete("thread-bound", user_id="owner-1")
        elif changed_scope == "other_owner":
            await thread_store.create("thread-bound", user_id="owner-2", metadata=original_scope)
        else:
            changes = {
                "other_account": {"incubation_logical_account_id": "account-2"},
                "other_project": {"incubation_project_id": "project-2"},
                "unbound": {"incubation_project_id": None, "incubation_logical_account_id": None},
            }
            await thread_store.update_metadata("thread-bound", changes[changed_scope], user_id="owner-1")
        return review

    bridge = SimpleNamespace(publish=AsyncMock())
    app = SimpleNamespace(state=SimpleNamespace(marketing_signal_review_runner=review_then_rebind, stream_bridge=bridge, thread_store=thread_store, incubation_ledger_repo=_ArtifactRepository(artifact)))
    with pytest.raises(ValueError, match="[Tt]hread"):
        await run_marketing_review_for_app(
            app,
            binding_artifact_id="binding-1",
            scheduled_run_metadata={"run_id": "run-1", "thread_id": "thread-bound", "owner_user_id": "owner-1"},
        )
    thread = await thread_store.get("thread-bound", user_id=None)
    assert thread is None or "deerflow_marketing_signal_review" not in thread["metadata"]
    bridge.publish.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("operation", ["create", "update", "bind_existing", "change_thread"])
@pytest.mark.parametrize("thread_scope", ["matching", "other_project", "other_account", "missing"])
async def test_marketing_schedule_requires_matching_thread_scope(monkeypatch, operation, thread_scope):
    binding = _binding()
    artifact = SimpleNamespace(
        artifact_id=binding.binding_artifact_id,
        artifact_type="marketing_position_binding",
        project=SimpleNamespace(owner_user_id=binding.owner_user_id, project_id=binding.project_id),
        logical_account=SimpleNamespace(logical_account_id=binding.logical_account_id),
        payload=binding.model_dump(mode="json"),
    )
    metadata = {"incubation_project_id": "project-1", "incubation_logical_account_id": "account-1"}
    if thread_scope == "other_project":
        metadata["incubation_project_id"] = "project-2"
    elif thread_scope == "other_account":
        metadata["incubation_logical_account_id"] = "account-2"
    elif thread_scope == "missing":
        metadata = {}
    thread_store = MemoryThreadMetaStore(InMemoryStore())
    await thread_store.create("thread-selected", user_id="owner-1", metadata=metadata)
    tasks = _TaskRepository()
    existing = {
        "id": "task-1",
        "status": "enabled",
        "context_mode": "reuse_thread",
        "thread_id": "thread-original" if operation == "change_thread" else "thread-selected",
        "schedule_type": "cron",
        "marketing_binding_artifact_id": None if operation == "bind_existing" else "binding-1",
    }
    tasks.get = AsyncMock(return_value=existing)
    tasks.update = AsyncMock(side_effect=lambda *args, **kwargs: {**existing, **kwargs["updates"]})
    monkeypatch.setattr(scheduled_tasks, "get_scheduled_task_repo", lambda _: tasks)
    monkeypatch.setattr(scheduled_tasks, "get_incubation_ledger_repo", lambda _: _ArtifactRepository(artifact))
    monkeypatch.setattr(scheduled_tasks, "get_thread_store", lambda _: thread_store)
    monkeypatch.setattr(scheduled_tasks, "get_optional_user_from_request", AsyncMock(return_value=SimpleNamespace(id="owner-1")))
    monkeypatch.setattr(scheduled_tasks, "get_config", lambda: SimpleNamespace(scheduler=SimpleNamespace(min_once_delay_seconds=60)))

    async def invoke():
        if operation == "create":
            body = scheduled_tasks.ScheduledTaskCreateRequest(
                title="Review",
                prompt="Review",
                schedule_type="cron",
                schedule_spec={"cron": "0 9 * * *"},
                timezone="UTC",
                marketing_binding_artifact_id="binding-1",
                context_mode="reuse_thread",
                thread_id="thread-selected",
            )
            return await scheduled_tasks.create_scheduled_task.__wrapped__(request=SimpleNamespace(), body=body)
        body = scheduled_tasks.ScheduledTaskUpdateRequest(title="Edited review", marketing_binding_artifact_id="binding-1" if operation == "bind_existing" else None, thread_id="thread-selected" if operation == "change_thread" else None)
        return await scheduled_tasks.update_scheduled_task.__wrapped__(task_id="task-1", request=SimpleNamespace(), body=body)

    if thread_scope == "matching":
        result = await invoke()
        assert result["marketing_binding_artifact_id"] == "binding-1"
        assert result["prompt"] == FIXED_MARKETING_SIGNAL_REVIEW_PROMPT
    else:
        with pytest.raises(HTTPException) as exc:
            await invoke()
        assert exc.value.status_code == 422
        assert "scope" in exc.value.detail
        assert tasks.kwargs is None
        tasks.update.assert_not_awaited()
