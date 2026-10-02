"""Atomic scope checks for delayed thread notifications."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langgraph.store.memory import InMemoryStore

from deerflow.persistence.thread_meta import MemoryThreadMetaStore, ThreadMetaRepository


@pytest.fixture(params=["memory", "sqlite"])
async def store(request, tmp_path):
    if request.param == "memory":
        yield MemoryThreadMetaStore(InMemoryStore())
        return
    from deerflow.persistence.engine import close_engine, get_session_factory, init_engine

    await init_engine("sqlite", url=f"sqlite+aiosqlite:///{tmp_path / 'threads.db'}", sqlite_dir=str(tmp_path))
    try:
        yield ThreadMetaRepository(get_session_factory())
    finally:
        await close_engine()


SCOPE = {"incubation_project_id": "project-1", "incubation_logical_account_id": "account-1"}


@pytest.mark.anyio
async def test_conditional_update_merges_without_touching_recency(store):
    await store.create("thread-1", user_id="owner-1", metadata={**SCOPE, "existing": "keep"})
    original = await store.get("thread-1", user_id="owner-1")
    assert await store.update_metadata_if_matches("thread-1", {"notification": "ready"}, expected_metadata=SCOPE, touch=False, user_id="owner-1") is True
    row = await store.get("thread-1", user_id="owner-1")
    assert row["metadata"] == {**SCOPE, "existing": "keep", "notification": "ready"}
    assert row["updated_at"] == original["updated_at"]


@pytest.mark.anyio
@pytest.mark.parametrize("change", ["project", "account", "owner", "deleted", "missing_key"])
async def test_conditional_update_rejects_changed_scope_without_writing(store, change):
    await store.create("thread-1", user_id="owner-1", metadata=SCOPE)
    expected = SCOPE
    if change == "deleted":
        await store.delete("thread-1", user_id="owner-1")
    elif change == "owner":
        await store.update_owner("thread-1", "owner-2", user_id="owner-1")
    elif change == "missing_key":
        # Expected null must not match an absent key.
        expected = {**SCOPE, "absent": None}
    else:
        key = "incubation_project_id" if change == "project" else "incubation_logical_account_id"
        await store.update_metadata("thread-1", {key: "changed"}, user_id="owner-1")
    original = await store.get("thread-1", user_id=None)
    assert await store.update_metadata_if_matches("thread-1", {"notification": "stale"}, expected_metadata=expected, user_id="owner-1") is False
    assert await store.get("thread-1", user_id=None) == original


@pytest.mark.anyio
@pytest.mark.parametrize("rebind", [False, True])
async def test_gateway_notification_checks_scope_at_metadata_write_boundary(store, monkeypatch, rebind):
    from app.gateway.app import run_marketing_review_for_app
    from deerflow.agent_work.position import PositionRef
    from deerflow.incubation.contracts import LogicalAccountRef, ProjectRef
    from deerflow.marketing.position import MarketingPositionBinding
    from deerflow.marketing.proactive import MarketingScheduleBinding
    from deerflow.marketing.signals import SignalReviewRun, SignalWindow

    await store.create("thread-1", user_id="owner-1", metadata=SCOPE)
    binding = MarketingScheduleBinding(binding_artifact_id="binding-1", owner_user_id="owner-1", project_id="project-1", logical_account_id="account-1", position_id="position-1", signal_scope=("training",))
    artifact = SimpleNamespace(
        artifact_id="binding-1",
        artifact_type="marketing_position_binding",
        project=ProjectRef(owner_user_id="owner-1", project_id="project-1"),
        logical_account=LogicalAccountRef(owner_user_id="owner-1", project_id="project-1", logical_account_id="account-1"),
        payload=binding.model_dump(mode="json"),
    )
    review = SignalReviewRun(
        run_id="review-1",
        binding=MarketingPositionBinding(project=artifact.project, logical_account=artifact.logical_account, position_ref=PositionRef(position_id="position-1")),
        frame_artifact_id="frame-1",
        window=SignalWindow(start=datetime(2026, 9, 29, tzinfo=UTC), end=datetime(2026, 10, 1, tzinfo=UTC), timezone="UTC"),
        limitations=("no_signals",),
    )
    # Complete a legal rebind after the callback's preliminary read, immediately
    # before the notification reaches the real store's write transaction.
    ordinary_update = store.update_metadata
    for method in ("update_metadata", "update_metadata_if_matches"):
        original_update = getattr(store, method, None)
        if original_update is None:
            continue

        def at_boundary(update):
            async def write(thread_id, metadata, **kwargs):
                if rebind and "deerflow_marketing_signal_review" in metadata:
                    await ordinary_update(thread_id, {"incubation_logical_account_id": "account-2"}, user_id="owner-1")
                return await update(thread_id, metadata, **kwargs)

            return write

        monkeypatch.setattr(store, method, at_boundary(original_update))
    bridge = SimpleNamespace(publish=AsyncMock())
    app = SimpleNamespace(state=SimpleNamespace(marketing_signal_review_runner=AsyncMock(return_value=review), thread_store=store, incubation_ledger_repo=SimpleNamespace(get_artifact=AsyncMock(return_value=artifact)), stream_bridge=bridge))
    kwargs = {"binding_artifact_id": "binding-1", "scheduled_run_metadata": {"run_id": "run-1", "thread_id": "thread-1", "owner_user_id": "owner-1"}}
    if rebind:
        with pytest.raises(ValueError, match="[Tt]hread"):
            await run_marketing_review_for_app(app, **kwargs)
        row = await store.get("thread-1", user_id="owner-1")
        assert row["metadata"]["incubation_logical_account_id"] == "account-2"
        assert "deerflow_marketing_signal_review" not in row["metadata"]
        bridge.publish.assert_not_awaited()
    else:
        assert await run_marketing_review_for_app(app, **kwargs) is review
        row = await store.get("thread-1", user_id="owner-1")
        assert row["metadata"]["deerflow_marketing_signal_review"]["review"]["run_id"] == "review-1"
        bridge.publish.assert_awaited_once_with("run-1", "custom", {"type": "marketing_signal_review", "review": review.model_dump(mode="json")})
