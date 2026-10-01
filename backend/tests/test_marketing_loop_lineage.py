from __future__ import annotations

from datetime import UTC, datetime

import pytest
from langchain.tools import ToolRuntime

from deerflow.agent_work.authority import RoleAuthority
from deerflow.agent_work.meaning import ExpectedArtifact, RunMode, SpeechAct, build_interpretation_frame
from deerflow.agent_work.position import PositionRef
from deerflow.incubation.account_direction import AccountDirectionOption, AccountDirectionVersion
from deerflow.incubation.contracts import ArtifactEnvelope, LogicalAccountRef, ProjectRef
from deerflow.marketing import (
    InputAudienceAdapter,
    InputBusinessContextAdapter,
    InputTrendAdapter,
    MarketingLoop,
    MarketingPositionBinding,
    MarketingRunContext,
)
from deerflow.marketing.opportunities import TopicProposal
from deerflow.marketing.signals import SignalWindow

PROJECT = ProjectRef(owner_user_id="owner-1", project_id="project-1")
ACCOUNT = LogicalAccountRef(owner_user_id="owner-1", project_id="project-1", logical_account_id="account-1")
POSITION = PositionRef(position_id="marketing-position")
AUTHORITY = RoleAuthority(mission="write topic", writable_artifact_types=("topic_proposal",))


class MemoryRepository:
    def __init__(self, artifacts: tuple[ArtifactEnvelope, ...] = ()) -> None:
        self.artifacts = {artifact.artifact_id: artifact for artifact in artifacts}

    async def put_artifact(self, artifact: ArtifactEnvelope) -> ArtifactEnvelope:
        self.artifacts.setdefault(artifact.artifact_id, artifact)
        return self.artifacts[artifact.artifact_id]

    async def list_artifacts(self, project, *, logical_account=None, artifact_type=None):
        return [
            artifact for artifact in self.artifacts.values() if artifact.project == project and (logical_account is None or artifact.logical_account == logical_account) and (artifact_type is None or artifact.artifact_type == artifact_type)
        ]


def _context() -> tuple[MarketingRunContext, MemoryRepository]:
    subject = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="subject_snapshot",
        version=1,
        payload={"subject": "直播机构"},
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="run-1",
    )
    frame = build_interpretation_frame(
        source_message_ref="message-1",
        speech_act=SpeechAct.APPROVE,
        run_mode=RunMode.INTERACTIVE,
        position_ref=POSITION,
        desired_outcome="create one topic",
        expected_artifact=ExpectedArtifact.BASE_DRAFT,
        authorization=RoleAuthority(mission="draft", writable_artifact_types=("topic_brief", "message_plan", "base_draft")),
    ).model_copy(update={"status": "confirmed"})
    frame_artifact = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="interpretation_frame",
        version=frame.revision,
        payload=frame.model_dump(mode="json"),
        parents=(subject.to_parent_ref(),),
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="run-1",
    )
    proposal = TopicProposal(
        candidate_id="candidate-1",
        signal_ids=("signal-1",),
        title="直播开场如何留住新主播",
        angle="从直播开场切入",
        relevance_reason="连接直播机构和新主播需求",
        content_audience="新主播",
        evidence_artifact_ids=(frame_artifact.artifact_id,),
        suggested_next_action="ask_user",
    )
    proposal_artifact = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="topic_proposal",
        version=1,
        payload=proposal.model_dump(mode="json"),
        parents=(frame_artifact.to_parent_ref(),),
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="run-1",
    )
    binding = MarketingPositionBinding(
        project=PROJECT,
        logical_account=ACCOUNT,
        position_ref=POSITION,
        subject_artifact_ids=(subject.artifact_id,),
    )
    context = MarketingRunContext(
        binding=binding,
        frame_artifact_id=frame_artifact.artifact_id,
        subject_artifact_ids=(subject.artifact_id,),
        topic_proposal_artifact_id=proposal_artifact.artifact_id,
    )
    return context, MemoryRepository((subject, frame_artifact, proposal_artifact))


def _loop(repository: MemoryRepository) -> MarketingLoop:
    return MarketingLoop(
        business=InputBusinessContextAdapter({"name": "直播机构", "promise": "帮助新主播稳定开播"}),
        audience=InputAudienceAdapter({"primary": "新主播", "need": "直播开场和留存"}),
        trends=InputTrendAdapter([{"title": "直播开场", "signal": "新主播关注开场"}]),
        repository=repository,
    )


@pytest.mark.asyncio
async def test_topic_request_seals_exact_position_lineage_and_feedback() -> None:
    context, repository = _context()
    result = await _loop(repository).run(context=context, feedback={"rating": 1, "comment": "清楚"})

    assert result.context == context
    assert result.feedback_artifact_id
    assert {repository.artifacts[item].artifact_type for item in result.content_artifact_ids} == {
        "content_reading",
        "content_map_candidate",
        "topic_brief",
        "message_plan",
        "draft_version",
    }
    reading = next(repository.artifacts[item] for item in result.content_artifact_ids if repository.artifacts[item].artifact_type == "content_reading")
    assert context.frame_artifact_id in {parent.artifact_id for parent in reading.parents}
    assert context.subject_artifact_ids[0] in {parent.artifact_id for parent in reading.parents}
    feedback = repository.artifacts[result.feedback_artifact_id]
    assert context.frame_artifact_id in {parent.artifact_id for parent in feedback.parents}


@pytest.mark.asyncio
async def test_bound_content_replay_reuses_content_artifacts() -> None:
    context, repository = _context()
    loop = _loop(repository)
    first = await loop.run(context=context)
    put_ids = set(repository.artifacts)
    second = await loop.run(context=context)

    assert second.run_id == first.run_id
    assert second.content_artifact_ids == first.content_artifact_ids
    assert set(repository.artifacts) == put_ids


@pytest.mark.asyncio
async def test_optional_map_root_mismatch_does_not_block_topic_delivery() -> None:
    context, repository = _context()
    result = await _loop(repository).run(context=context, content_map={"content_root": "an unrelated optional hint"})

    assert result.content_artifact_ids


@pytest.mark.asyncio
async def test_confirmed_direction_keeps_optional_map_annotation_non_blocking_and_checks_envelope_revision() -> None:
    context, repository = _context()
    proposal_parent = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="account_direction_proposal",
        version=1,
        payload={"proposal": "direction"},
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="direction",
    )
    direction = AccountDirectionVersion(
        revision_number=1,
        proposal_artifact_id=proposal_parent.artifact_id,
        source_user_text="做直播机构",
        confirmation_user_text="确认方向",
        marketing_subject="直播机构",
        selected_option=AccountDirectionOption(
            option_id="direction_1",
            name="直播机构经营观察",
            long_term_content_subject="直播机构经营观察",
            rationale="从业务观察内容",
            content_root="直播机构经营观察",
        ),
    )
    direction_artifact = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="account_direction_version",
        version=1,
        payload=direction.model_dump(mode="json"),
        parents=(proposal_parent.to_parent_ref(),),
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="direction",
    )
    repository.artifacts[direction_artifact.artifact_id] = direction_artifact
    binding = context.binding.model_copy(update={"direction_artifact_id": direction_artifact.artifact_id})
    directed = context.model_copy(update={"binding": binding, "direction_artifact_id": direction_artifact.artifact_id})
    result = await _loop(repository).run(context=directed, content_map={"content_root": "stale optional hint"})
    assert result.content_artifact_ids

    tampered = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="account_direction_version",
        version=2,
        payload=direction.model_dump(mode="json"),
        parents=(proposal_parent.to_parent_ref(),),
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="tampered",
    )
    repository.artifacts[tampered.artifact_id] = tampered
    tampered_context = directed.model_copy(update={"binding": binding.model_copy(update={"direction_artifact_id": tampered.artifact_id}), "direction_artifact_id": tampered.artifact_id})
    with pytest.raises(ValueError, match="version must match"):
        await _loop(repository).run(context=tampered_context)


@pytest.mark.asyncio
async def test_stale_signal_snapshot_is_rejected_and_unrelated_snapshot_is_not_attached() -> None:
    context, repository = _context()
    frame = repository.artifacts[context.frame_artifact_id]
    proposal_artifact = repository.artifacts[context.topic_proposal_artifact_id]
    stale_window = SignalWindow(
        start=datetime(2026, 9, 1, tzinfo=UTC),
        end=datetime(2026, 9, 2, tzinfo=UTC),
        timezone="Asia/Shanghai",
    )
    requested_window = SignalWindow(
        start=datetime(2026, 9, 25, tzinfo=UTC),
        end=datetime(2026, 10, 2, tzinfo=UTC),
        timezone="Asia/Shanghai",
    )
    stale = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="signal_snapshot",
        version=1,
        payload={"frame_artifact_id": frame.artifact_id, "window": stale_window.model_dump(mode="json"), "signals": []},
        parents=(frame.to_parent_ref(),),
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="stale",
    )
    unrelated = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="signal_snapshot",
        version=1,
        payload={"frame_artifact_id": "other-frame", "window": requested_window.model_dump(mode="json"), "signals": []},
        parents=(frame.to_parent_ref(),),
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="unrelated",
    )
    proposal = TopicProposal.model_validate(proposal_artifact.payload | {"evidence_artifact_ids": (stale.artifact_id,)})
    replacement = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="topic_proposal",
        version=1,
        payload=proposal.model_dump(mode="json"),
        parents=(frame.to_parent_ref(),),
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="run-1",
    )
    repository.artifacts = {artifact.artifact_id: artifact for artifact in (*repository.artifacts.values(), stale, unrelated, replacement)}
    context = context.model_copy(update={"topic_proposal_artifact_id": replacement.artifact_id})
    with pytest.raises(ValueError, match="signal snapshot falls outside"):
        await _loop(repository).run(context=context, signal_window=requested_window)
    fresh = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="signal_snapshot",
        version=1,
        payload={"frame_artifact_id": frame.artifact_id, "window": requested_window.model_dump(mode="json"), "signals": []},
        parents=(frame.to_parent_ref(),),
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="fresh",
    )
    fresh_proposal = TopicProposal.model_validate(proposal.model_copy(update={"evidence_artifact_ids": (fresh.artifact_id,)}))
    fresh_proposal_artifact = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="topic_proposal",
        version=1,
        payload=fresh_proposal.model_dump(mode="json"),
        parents=(frame.to_parent_ref(),),
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="fresh",
    )
    repository.artifacts.update({fresh.artifact_id: fresh, fresh_proposal_artifact.artifact_id: fresh_proposal_artifact})
    fresh_context = context.model_copy(update={"topic_proposal_artifact_id": fresh_proposal_artifact.artifact_id})
    result = await _loop(repository).run(context=fresh_context, signal_window=requested_window)
    reading_id = next(item for item in result.content_artifact_ids if repository.artifacts[item].artifact_type == "content_reading")
    reading_parent_ids = {parent.artifact_id for parent in repository.artifacts[reading_id].parents}
    assert fresh.artifact_id in reading_parent_ids
    assert unrelated.artifact_id not in reading_parent_ids


@pytest.mark.asyncio
async def test_context_is_validated_before_business_or_content_reads() -> None:
    context, repository = _context()
    broken = context.model_copy(update={"frame_artifact_id": "missing-frame"})
    with pytest.raises(ValueError, match="frame artifact is unavailable"):
        await _loop(repository).run(context=broken)


@pytest.mark.asyncio
async def test_content_frame_must_authorize_the_complete_chain() -> None:
    context, repository = _context()
    original = repository.artifacts[context.frame_artifact_id]
    weak_frame = original.payload | {"authorization": RoleAuthority(mission="draft", writable_artifact_types=("base_draft",)).model_dump(mode="json")}
    weak_artifact = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="interpretation_frame",
        version=1,
        payload=weak_frame,
        parents=original.parents,
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="weak",
    )
    repository.artifacts[weak_artifact.artifact_id] = weak_artifact
    original_proposal = repository.artifacts[context.topic_proposal_artifact_id]
    weak_proposal = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="topic_proposal",
        version=1,
        payload=original_proposal.payload,
        parents=(weak_artifact.to_parent_ref(),),
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="weak",
    )
    repository.artifacts[weak_proposal.artifact_id] = weak_proposal
    broken = context.model_copy(update={"frame_artifact_id": weak_artifact.artifact_id, "topic_proposal_artifact_id": weak_proposal.artifact_id})
    with pytest.raises(ValueError, match="cannot write the complete content chain"):
        await _loop(repository).run(context=broken)


@pytest.mark.asyncio
async def test_unconfirmed_topic_proposal_cannot_start_content_delivery() -> None:
    context, repository = _context()
    original = repository.artifacts[context.frame_artifact_id]
    provisional_payload = original.payload | {"status": "provisional"}
    provisional = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="interpretation_frame",
        version=1,
        payload=provisional_payload,
        parents=original.parents,
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="provisional",
    )
    proposal = repository.artifacts[context.topic_proposal_artifact_id]
    proposal_payload = proposal.payload
    provisional_proposal = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="topic_proposal",
        version=1,
        payload=proposal_payload,
        parents=(provisional.to_parent_ref(),),
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="provisional",
    )
    repository.artifacts.update({provisional.artifact_id: provisional, provisional_proposal.artifact_id: provisional_proposal})
    broken = context.model_copy(update={"frame_artifact_id": provisional.artifact_id, "topic_proposal_artifact_id": provisional_proposal.artifact_id})
    with pytest.raises(ValueError, match="requires an explicit approval frame"):
        await _loop(repository).run(context=broken)


@pytest.mark.asyncio
async def test_unbound_loop_requires_explicit_test_adapter() -> None:
    loop = MarketingLoop(
        business=InputBusinessContextAdapter({"name": "工作室", "promise": "帮助创作者交付"}),
        audience=InputAudienceAdapter({"primary": "创作者", "need": "降低焦虑"}),
        trends=InputTrendAdapter([]),
    )
    with pytest.raises(ValueError, match="run context is required"):
        await loop.run()


def _runtime() -> ToolRuntime:
    return ToolRuntime(
        state={"messages": []},
        context={
            "user_id": PROJECT.owner_user_id,
            "thread_id": "thread-1",
            "incubation_project_id": PROJECT.project_id,
            "incubation_logical_account_id": ACCOUNT.logical_account_id,
            "marketing_position_id": POSITION.position_id,
        },
        config={},
        stream_writer=lambda _: None,
        tools=[],
        tool_call_id="marketing-loop",
        store=None,
    )


@pytest.mark.asyncio
async def test_native_tool_uses_server_repository_and_rejects_forged_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    context, repository = _context()
    import importlib

    tool_module = importlib.import_module("deerflow.tools.builtins.marketing_loop_tool")
    monkeypatch.setattr(tool_module, "get_incubation_repository", lambda: repository)
    kwargs = {
        "context": context.model_dump(mode="json"),
        "business": {"name": "直播机构", "promise": "帮助新主播稳定开播"},
        "audience": {"primary": "新主播", "need": "直播开场和留存"},
        "trends": [{"title": "直播开场", "signal": "新主播关注开场"}],
        "runtime": _runtime(),
    }
    result = await tool_module._run_marketing_loop(**kwargs)
    assert result["content_artifact_ids"]

    forged_project = PROJECT.model_copy(update={"project_id": "other-project"})
    forged_account = ACCOUNT.model_copy(update={"project_id": "other-project"})
    forged = context.model_copy(update={"binding": context.binding.model_copy(update={"project": forged_project, "logical_account": forged_account})})
    with pytest.raises(ValueError, match="outside the authenticated runtime scope"):
        await tool_module._run_marketing_loop(**{**kwargs, "context": forged.model_dump(mode="json")})
