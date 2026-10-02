from __future__ import annotations

from datetime import UTC, datetime
from importlib import import_module
from unittest.mock import Mock

import pytest
from langchain.tools import ToolRuntime
from langchain_core.messages import HumanMessage
from pydantic import ValidationError

from deerflow.agent_work.authority import RoleAuthority
from deerflow.agent_work.meaning import ExpectedArtifact, RunMode, SpeechAct, build_interpretation_frame
from deerflow.agent_work.position import PositionRef
from deerflow.incubation.account_audience import MarketingSubjectSnapshot
from deerflow.incubation.account_direction import AccountDirectionOptionDraft
from deerflow.incubation.contracts import ArtifactEnvelope, LogicalAccountRef, ProjectRef
from deerflow.incubation.host_product_profile import (
    build_agent_self_subject,
    current_host_product_profile,
    seal_host_product_profile,
)
from deerflow.marketing.bootstrap import MarketingPositionRuntime, build_marketing_bootstrap_brief
from deerflow.marketing.position import MarketingPositionBinding
from deerflow.tools.builtins.marketing_position_tool import bootstrap_marketing_position_tool

tool_module = import_module("deerflow.tools.builtins.marketing_position_tool")


PROJECT = ProjectRef(owner_user_id="user-1", project_id="project-1")
ACCOUNT = LogicalAccountRef(owner_user_id="user-1", project_id="project-1", logical_account_id="account-1")
AUTHORITY = RoleAuthority(
    mission="bootstrap marketing position",
    writable_artifact_types=("direction_proposal",),
)


class MemoryRepository:
    def __init__(self) -> None:
        self.projects: set[ProjectRef] = {PROJECT}
        self.accounts: set[LogicalAccountRef] = {ACCOUNT}
        self.artifacts: dict[str, ArtifactEnvelope] = {}
        self.fail_after_proposal_write = False

    async def commit_bootstrap(self, *, projects, accounts, artifacts):
        before = (self.projects.copy(), self.accounts.copy(), self.artifacts.copy())
        try:
            for project, name in projects.items():
                await self.create_project(project, display_name=name)
            for account, name in accounts.items():
                await self.create_logical_account(account, display_name=name)
            for artifact in artifacts:
                await self.put_artifact(artifact)
        except Exception:
            self.projects, self.accounts, self.artifacts = before
            raise

    async def get_project(self, project):
        return object() if project in self.projects else None

    async def create_project(self, project, *, display_name):
        self.projects.add(project)
        return object()

    async def get_logical_account(self, account):
        return object() if account in self.accounts else None

    async def create_logical_account(self, account, *, display_name):
        self.accounts.add(account)
        return object()

    async def put_artifact(self, artifact):
        self.artifacts.setdefault(artifact.artifact_id, artifact)
        if self.fail_after_proposal_write and artifact.artifact_type == "account_direction_proposal":
            raise RuntimeError("simulated failure after proposal write")
        return self.artifacts[artifact.artifact_id]

    async def list_artifacts(self, project, *, logical_account=None, artifact_type=None, evidence_role=None):
        return [
            artifact
            for artifact in self.artifacts.values()
            if artifact.project == project
            and (logical_account is None or artifact.logical_account == logical_account)
            and (artifact_type is None or artifact.artifact_type == artifact_type)
            and (evidence_role is None or artifact.evidence_role == evidence_role)
        ]

    async def delete_artifact(self, artifact_id, *, project):
        self.artifacts.pop(artifact_id, None)

    async def delete_logical_account(self, account):
        self.accounts.discard(account)

    async def delete_project(self, project):
        self.projects.discard(project)


def _subject(text: str, *, subject_kind: str = "user_business") -> MarketingSubjectSnapshot:
    return MarketingSubjectSnapshot(
        subject_kind=subject_kind,
        subject_expression=text.split("，")[0],
        source_user_request=text,
        business_facts=(text,),
    )


def _frame(*, source: str, position: PositionRef = PositionRef(position_id="marketing-position")):
    return build_interpretation_frame(
        source_message_ref=source,
        speech_act=SpeechAct.ACCOUNT_START,
        run_mode=RunMode.INTERACTIVE,
        position_ref=position,
        desired_outcome="形成一个可供确认的账号方向提案",
        expected_artifact=ExpectedArtifact.DIRECTION_PROPOSAL,
        authorization=AUTHORITY,
        unknowns=("audience", "budget", "channel", "performance"),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("我是做 TikTok 直播机构的，怎么起号？", "user_business"),
        ("我做 FDE 培训，想知道应该怎么起号。", "user_business"),
    ],
)
async def test_user_business_bootstrap_uses_user_text_and_stays_provisional(text, kind):
    repository = MemoryRepository()
    subject = _subject(text, subject_kind=kind)
    binding = MarketingPositionBinding(project=PROJECT, logical_account=ACCOUNT, position_ref=PositionRef(position_id="marketing-position"))
    brief = await build_marketing_bootstrap_brief(
        runtime=MarketingPositionRuntime(binding=binding, authority=AUTHORITY, repository=repository),
        frame=_frame(source="message-1"),
        user_text=text,
        subject=subject,
        audience_route=None,
        channel=None,
        objective="形成方向候选",
        subject_artifacts=(),
        persist_frame=False,
    )
    assert brief.subject_kind == "user_business"
    assert brief.source_user_text == text
    assert brief.frame_artifact_id.startswith("frame-")
    assert brief.proposal_persistence_requested is False
    assert repository.artifacts == {}
    assert {"audience", "budget", "channel", "performance"}.issubset(brief.unknowns)


@pytest.mark.asyncio
async def test_agent_self_bootstrap_uses_server_owned_host_profile():
    repository = MemoryRepository()
    profile_artifact = seal_host_product_profile(
        project=PROJECT,
        logical_account=ACCOUNT,
        profile=current_host_product_profile(),
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="run-1",
    )
    subject = build_agent_self_subject(
        user_request="这个营销系统要如何为自己起号？",
        profile_artifact=profile_artifact,
    )
    binding = MarketingPositionBinding(
        project=PROJECT,
        logical_account=ACCOUNT,
        position_ref=PositionRef(position_id="marketing-position"),
        subject_artifact_ids=(profile_artifact.artifact_id,),
    )
    brief = await build_marketing_bootstrap_brief(
        runtime=MarketingPositionRuntime(binding=binding, authority=AUTHORITY, repository=repository),
        frame=_frame(source="message-1"),
        user_text=subject.source_user_request,
        subject=subject,
        audience_route=None,
        channel=None,
        objective="形成方向候选",
        subject_artifacts=(profile_artifact,),
        persist_frame=False,
    )
    assert brief.subject_kind == "agent_self"
    assert brief.subject_artifact_ids == (profile_artifact.artifact_id,)
    assert subject.business_facts == current_host_product_profile().business_facts
    assert repository.artifacts == {}


@pytest.mark.asyncio
async def test_persisted_frame_has_exact_subject_parent_and_no_direction_version():
    repository = MemoryRepository()
    profile_artifact = seal_host_product_profile(
        project=PROJECT,
        logical_account=ACCOUNT,
        profile=current_host_product_profile(),
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="run-1",
    )
    subject = build_agent_self_subject(user_request="这个营销系统要如何为自己起号？", profile_artifact=profile_artifact)
    binding = MarketingPositionBinding(
        project=PROJECT,
        logical_account=ACCOUNT,
        position_ref=PositionRef(position_id="marketing-position"),
        subject_artifact_ids=(profile_artifact.artifact_id,),
    )
    brief = await build_marketing_bootstrap_brief(
        runtime=MarketingPositionRuntime(binding=binding, authority=AUTHORITY, repository=repository),
        frame=_frame(source="message-1"),
        user_text=subject.source_user_request,
        subject=subject,
        audience_route=None,
        channel=None,
        objective="形成方向候选",
        subject_artifacts=(profile_artifact,),
        persist_frame=True,
    )
    frame_artifact = repository.artifacts[brief.frame_artifact_id]
    assert frame_artifact.artifact_type == "interpretation_frame"
    assert [parent.artifact_id for parent in frame_artifact.parents] == [profile_artifact.artifact_id]
    assert not any(artifact.artifact_type == "account_direction_version" for artifact in repository.artifacts.values())


def test_binding_rejects_cross_project_account():
    with pytest.raises(ValidationError, match="project"):
        MarketingPositionBinding(
            project=PROJECT,
            logical_account=LogicalAccountRef(owner_user_id="other", project_id="project-1", logical_account_id="account-1"),
            position_ref=PositionRef(position_id="marketing-position"),
        )


@pytest.mark.asyncio
async def test_frame_authority_and_position_must_belong_to_binding():
    repository = MemoryRepository()
    binding = MarketingPositionBinding(project=PROJECT, logical_account=ACCOUNT, position_ref=PositionRef(position_id="marketing-position"))
    foreign_authority = RoleAuthority(mission="different", writable_artifact_types=("direction_proposal",))
    frame = build_interpretation_frame(
        source_message_ref="message-1",
        speech_act=SpeechAct.ACCOUNT_START,
        run_mode=RunMode.INTERACTIVE,
        position_ref=PositionRef(position_id="marketing-position"),
        desired_outcome="x",
        expected_artifact=ExpectedArtifact.DIRECTION_PROPOSAL,
        authorization=foreign_authority,
    )
    with pytest.raises(ValueError, match="authority"):
        await build_marketing_bootstrap_brief(
            runtime=MarketingPositionRuntime(binding=binding, authority=AUTHORITY, repository=repository),
            frame=frame,
            user_text="我是做 FDE 培训的",
            subject=_subject("我是做 FDE 培训的"),
            audience_route=None,
            channel=None,
            objective="x",
            subject_artifacts=(),
            persist_frame=False,
        )


def _runtime(text: str) -> ToolRuntime:
    return ToolRuntime(
        state={"messages": [HumanMessage(content=text)]},
        context={"user_id": "user-1", "thread_id": "thread-1", "run_id": "run-1", "incubation_project_id": "project-1", "incubation_logical_account_id": "account-1"},
        config={},
        stream_writer=lambda _: None,
        tools=[],
        tool_call_id="bootstrap-call",
        store=None,
    )


@pytest.mark.asyncio
async def test_tool_provisional_default_does_not_write_direction(monkeypatch):
    repository = MemoryRepository()
    monkeypatch.setattr(tool_module, "get_incubation_repository", Mock(return_value=repository))
    command = await bootstrap_marketing_position_tool.ainvoke(
        {
            "runtime": _runtime("我是做 TikTok 直播机构的，怎么起号？"),
            "subject_kind": "user_business",
            "objective": "形成方向候选",
        }
    )
    assert repository.artifacts == {}
    assert '"proposal_persistence_requested": false' in command.update["messages"][0].content


@pytest.mark.asyncio
async def test_tool_explicit_proposal_persists_proposal_but_never_confirms_direction(monkeypatch):
    repository = MemoryRepository()
    monkeypatch.setattr(tool_module, "get_incubation_repository", Mock(return_value=repository))
    command = await bootstrap_marketing_position_tool.ainvoke(
        {
            "runtime": _runtime("我是做 TikTok 直播机构的，怎么起号？"),
            "subject_kind": "user_business",
            "objective": "形成方向候选",
            "persist_proposal": True,
            "direction_options": [
                AccountDirectionOptionDraft(
                    name="直播机构经营观察",
                    long_term_content_subject="直播机构经营观察",
                    rationale="从用户明确的机构业务出发形成候选方向。",
                )
            ],
        }
    )
    assert "账号方向提案" in command.update["messages"][0].content
    assert any(artifact.artifact_type == "account_direction_proposal" for artifact in repository.artifacts.values())
    assert not any(artifact.artifact_type == "account_direction_version" for artifact in repository.artifacts.values())


@pytest.mark.asyncio
async def test_explicit_proposal_failure_rolls_back_prior_writes(monkeypatch):
    repository = MemoryRepository()
    repository.fail_after_proposal_write = True
    monkeypatch.setattr(tool_module, "get_incubation_repository", Mock(return_value=repository))
    await bootstrap_marketing_position_tool.ainvoke(
        {
            "runtime": _runtime("这个营销系统要如何为自己起号？"),
            "subject_kind": "agent_self",
            "objective": "形成方向候选",
            "persist_proposal": True,
            "direction_options": [
                AccountDirectionOptionDraft(
                    name="产品操盘观察",
                    long_term_content_subject="产品操盘观察",
                    rationale="从产品真实操盘过程形成候选方向。",
                )
            ],
        }
    )
    assert repository.artifacts == {}


@pytest.mark.asyncio
async def test_explicit_proposal_failure_rolls_back_bootstrapped_scope(monkeypatch):
    repository = MemoryRepository()
    repository.projects.clear()
    repository.accounts.clear()
    repository.fail_after_proposal_write = True
    monkeypatch.setattr(tool_module, "get_incubation_repository", Mock(return_value=repository))
    runtime = _runtime("我是做 FDE 培训的，想知道应该怎么起号。")
    runtime.context.pop("incubation_project_id")
    runtime.context.pop("incubation_logical_account_id")
    await bootstrap_marketing_position_tool.ainvoke(
        {
            "runtime": runtime,
            "subject_kind": "user_business",
            "objective": "形成方向候选",
            "persist_proposal": True,
            "direction_options": [
                AccountDirectionOptionDraft(
                    name="培训业务观察",
                    long_term_content_subject="培训业务观察",
                    rationale="从用户明确的培训业务出发形成候选方向。",
                )
            ],
        }
    )
    assert repository.artifacts == {}
    assert repository.projects == set()
    assert repository.accounts == set()


@pytest.mark.asyncio
async def test_tool_position_is_server_owned_and_not_in_model_schema(monkeypatch):
    repository = MemoryRepository()
    monkeypatch.setattr(tool_module, "get_incubation_repository", Mock(return_value=repository))
    runtime = _runtime("我是做 TikTok 直播机构的，怎么起号？")
    runtime.context["marketing_position_ref"] = {"position_id": "server-owned-position"}
    command = await bootstrap_marketing_position_tool.ainvoke(
        {
            "runtime": runtime,
            "subject_kind": "user_business",
            "objective": "形成方向候选",
        }
    )
    assert repository.artifacts == {}
    assert "server-owned-position" in command.update["messages"][0].content
    assert "position_ref" not in bootstrap_marketing_position_tool.tool_call_schema.model_json_schema()["properties"]


@pytest.mark.asyncio
async def test_tool_rejects_forged_user_auxiliary_facts(monkeypatch):
    repository = MemoryRepository()
    monkeypatch.setattr(tool_module, "get_incubation_repository", Mock(return_value=repository))
    command = await bootstrap_marketing_position_tool.ainvoke(
        {
            "runtime": _runtime("我是做 TikTok 直播机构的，怎么起号？"),
            "subject_kind": "user_business",
            "objective": "形成方向候选",
            "capabilities": ["拥有十年行业经验"],
        }
    )
    assert repository.artifacts == {}
    assert "没有通过主体" in command.update["messages"][0].content


@pytest.mark.asyncio
async def test_builder_rejects_forged_self_subject():
    repository = MemoryRepository()
    profile_artifact = seal_host_product_profile(
        project=PROJECT,
        logical_account=ACCOUNT,
        profile=current_host_product_profile(),
        created_at=datetime.now(UTC),
        source_thread_id="thread-1",
        source_run_id="run-1",
    )
    forged = MarketingSubjectSnapshot(
        subject_kind="agent_self",
        subject_expression="伪造产品",
        source_user_request="这个营销系统要如何为自己起号？",
        business_facts=("伪造事实",),
        basis_artifact_ids=(profile_artifact.artifact_id,),
    )
    binding = MarketingPositionBinding(
        project=PROJECT,
        logical_account=ACCOUNT,
        position_ref=PositionRef(position_id="marketing-position"),
        subject_artifact_ids=(profile_artifact.artifact_id,),
    )
    with pytest.raises(ValueError, match="server-owned"):
        await build_marketing_bootstrap_brief(
            runtime=MarketingPositionRuntime(binding=binding, authority=AUTHORITY, repository=repository),
            frame=_frame(source="message-1"),
            user_text=forged.source_user_request,
            subject=forged,
            audience_route=None,
            channel=None,
            objective="形成方向候选",
            subject_artifacts=(profile_artifact,),
            persist_frame=False,
        )


@pytest.mark.asyncio
async def test_builder_rejects_forged_user_auxiliary_fact():
    repository = MemoryRepository()
    forged = _subject("我是做 FDE 培训的")
    forged = forged.model_copy(update={"capabilities": ("拥有十年行业经验",)})
    binding = MarketingPositionBinding(project=PROJECT, logical_account=ACCOUNT, position_ref=PositionRef(position_id="marketing-position"))
    with pytest.raises(ValueError, match="capabilities"):
        await build_marketing_bootstrap_brief(
            runtime=MarketingPositionRuntime(binding=binding, authority=AUTHORITY, repository=repository),
            frame=_frame(source="message-1"),
            user_text=forged.source_user_request,
            subject=forged,
            audience_route=None,
            channel=None,
            objective="形成方向候选",
            subject_artifacts=(),
            persist_frame=False,
        )


@pytest.mark.asyncio
async def test_invalid_explicit_proposal_writes_nothing(monkeypatch):
    repository = MemoryRepository()
    monkeypatch.setattr(tool_module, "get_incubation_repository", Mock(return_value=repository))
    command = await bootstrap_marketing_position_tool.ainvoke(
        {
            "runtime": _runtime("我是做 TikTok 直播机构的，怎么起号？"),
            "subject_kind": "user_business",
            "objective": "形成方向候选",
            "persist_proposal": True,
        }
    )
    assert repository.artifacts == {}
    assert "没有写入营销定位" in command.update["messages"][0].content
