"""Offline native-tool journeys, not live creativity or adoption evidence.

Only model output is scripted. Tools, transcript provenance, content services,
parent validation and SQLite persistence are real. A return-direct bootstrap,
implicit confirmation, wrong subject, lost prose or missing parent breaks these
journeys. Additional audience facts enter only in a later attributed message.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from importlib import import_module
from typing import Any

import pytest
import pytest_asyncio
from langchain.agents import create_agent
from langchain.tools import ToolRuntime
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langgraph.types import Command

from deerflow.agent_work.authority import RoleAuthority
from deerflow.agent_work.meaning import ExpectedArtifact, RunMode, SpeechAct, build_interpretation_frame
from deerflow.agent_work.position import PositionRef
from deerflow.agents.lead_agent.prompt import SYSTEM_PROMPT_TEMPLATE
from deerflow.config.database_config import DatabaseConfig
from deerflow.incubation import IncubationLedgerRepository
from deerflow.incubation.account_audience import AccountAudienceProposalDraft, MarketingSubjectSnapshot, prepare_account_audience
from deerflow.incubation.contracts import ArtifactEnvelope, LogicalAccountRef, ProjectRef
from deerflow.incubation.host_product_profile import current_host_product_profile
from deerflow.marketing.proactive import LedgerMarketingRuntimeFactory
from deerflow.persistence.engine import close_engine, get_session_factory, init_engine_from_config
from deerflow.tools.builtins.account_direction_tool import confirm_account_direction_tool
from deerflow.tools.builtins.marketing_loop_tool import marketing_loop_tool, record_marketing_feedback_tool
from deerflow.tools.builtins.marketing_position_tool import bootstrap_marketing_position_tool
from tests.fixtures.marketing_position_cases import MARKETING_POSITION_CASES

NOW = datetime(2026, 10, 2, tzinfo=UTC)
WINDOW = {"start": "2026-09-30T00:00:00Z", "end": "2026-10-02T00:00:00Z", "timezone": "UTC"}
AUDIENCE_FOLLOWUP = "补充并选择受众：希望第一次接触这项业务的经营者长期看内容，解决看不懂陌生术语的问题，先关注账号。付款者、地区、预算、渠道和效果尚未确定。"
PROSE = "  他在门口停了三秒。\n\n陌生术语像一块看不清的指示牌：先说明这里能帮他解决什么。\n"
REVISED = PROSE + "\n给第一次来的人一句清楚的说明。"
REVIEW = {"reasoning": "动作具体，类比仍需真实受众验证。", "strengths": ["场景可见"], "risks": ["无增长证据"]}


class BootstrapLead(BaseChatModel):
    """Script a tool decision, then consume its real result in a next model turn."""

    subject_kind: str
    calls: int = 0

    @property
    def _llm_type(self):
        return "offline-scripted-lead"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.calls += 1
        if self.calls == 1:
            response = AIMessage(content="", tool_calls=[{"name": "bootstrap_marketing_position", "args": {"subject_kind": self.subject_kind, "objective": "判断账号首先讲什么"}, "id": "bootstrap-call"}])
        else:
            brief = json.loads(next(m.content for m in reversed(messages) if isinstance(m, ToolMessage)))
            response = AIMessage(content=f"临时判断：围绕{brief['subject']['subject_expression']}展示一次可检查的工作过程。受众仍待确定；预算、渠道和效果未知。当前没有确认方向。")
        return ChatResult(generations=[ChatGeneration(message=response)])


class ContentLead(BaseChatModel):
    """Model-output seam: fixed fixture prose, actual tool dispatch and delivery."""

    args: dict[str, Any]
    calls: int = 0

    @property
    def _llm_type(self):
        return "offline-scripted-content-lead"

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.calls += 1
        if self.calls == 1:
            response = AIMessage(content="", tool_calls=[{"name": "run_marketing_loop", "args": self.args, "id": "authored-delivery-call"}])
        else:
            delivered = json.loads(next(m.content for m in reversed(messages) if isinstance(m, ToolMessage) and m.name == "run_marketing_loop"))
            response = AIMessage(content=delivered["draft"]["title"] + "\n" + delivered["draft"]["body"])
        return ChatResult(generations=[ChatGeneration(message=response)])


@pytest_asyncio.fixture
async def ledger(tmp_path, monkeypatch):
    await init_engine_from_config(DatabaseConfig(backend="sqlite", sqlite_dir=str(tmp_path)))
    repo = IncubationLedgerRepository(get_session_factory())
    for name in ("marketing_position_tool", "marketing_work_tool", "account_direction_tool"):
        monkeypatch.setattr(import_module(f"deerflow.tools.builtins.{name}"), "get_incubation_repository", lambda: repo)
    try:
        yield repo
    finally:
        await close_engine()


class Journey:
    def __init__(self, repo, case):
        self.repo, self.case = repo, case
        self.project = ProjectRef(owner_user_id="user-1", project_id=case.case_id)
        self.account = LogicalAccountRef(owner_user_id="user-1", project_id=case.case_id, logical_account_id="account-1")
        self.messages = [HumanMessage(content=case.user_text, id="initial-user")]
        self.context = {"user_id": "user-1", "thread_id": case.case_id, "run_id": "eval-run", "incubation_project_id": case.case_id, "incubation_logical_account_id": "account-1", "marketing_position_id": "marketing-position"}
        self.config = {"configurable": {"thread_id": case.case_id}}
        self.outputs: list[dict[str, Any]] = []

    async def start(self):
        await self.repo.create_project(self.project, display_name=self.case.case_id)
        await self.repo.create_logical_account(self.account, display_name="评估账号")
        model = BootstrapLead(subject_kind=self.case.subject_kind)
        graph = create_agent(model=model, tools=[bootstrap_marketing_position_tool], system_prompt=SYSTEM_PROMPT_TEMPLATE, context_schema=dict)
        state = await graph.ainvoke({"messages": self.messages}, config=self.config, context=self.context)
        self.messages = state["messages"]
        assert model.calls == 2, "bootstrap must return to the same Lead for a visible judgment"
        assert isinstance(self.messages[-1], AIMessage) and not self.messages[-1].tool_calls
        assert "临时判断" in self.messages[-1].content
        assert not await self.rows(), "first advice must not persist a direction or scope artifacts"
        return json.loads(next(m.content for m in self.messages if isinstance(m, ToolMessage)))

    def user(self, content):
        self.messages.append(HumanMessage(content=content, id=f"user-{len(self.messages)}"))

    async def call(self, native, **args):
        call_id = f"eval-call-{len(self.messages)}"
        self.messages.append(AIMessage(content="", tool_calls=[{"name": native.name, "args": args, "id": call_id}]))
        runtime = ToolRuntime(state={"messages": self.messages}, context=self.context, config=self.config, stream_writer=lambda _: None, tools=[], tool_call_id=call_id, store=None)
        result = await native.ainvoke({"name": native.name, "args": {"runtime": runtime, **args}, "id": call_id, "type": "tool_call"})
        if isinstance(result, Command):
            message = result.update["messages"][0]
            self.messages.append(message)
            return message
        assert isinstance(result, ToolMessage)
        self.messages.append(result)
        payload = json.loads(result.content)
        self.outputs.append(payload)
        return payload

    async def rows(self):
        return await self.repo.list_artifacts(self.project, logical_account=self.account)

    async def authored_delivery(self, **args):
        model = ContentLead(args=args)
        graph = create_agent(model=model, tools=[marketing_loop_tool], system_prompt=SYSTEM_PROMPT_TEMPLATE, context_schema=dict)
        result = await graph.ainvoke({"messages": self.messages}, config=self.config, context=self.context)
        self.messages = result["messages"]
        assert model.calls == 2
        output = next(m for m in reversed(self.messages) if isinstance(m, ToolMessage) and m.name == "run_marketing_loop")
        delivered = json.loads(output.content)
        assert delivered["draft"]["body"] in self.messages[-1].content
        return delivered

    async def get(self, artifact_id):
        artifact = await self.repo.get_artifact(artifact_id, owner_user_id="user-1")
        assert artifact is not None
        return artifact

    async def audience(self, subject):
        # Explicit later user facts, with their own message/source artifact.
        self.user(AUDIENCE_FOLLOWUP)
        source = ArtifactEnvelope.seal(
            project=self.project,
            logical_account=self.account,
            artifact_type="eval_user_audience_source",
            version=1,
            payload={"source_user_text": AUDIENCE_FOLLOWUP, "message_id": self.messages[-1].id, "initial_subject_request": subject.source_user_request},
            created_at=NOW,
            source_thread_id=self.case.case_id,
            source_run_id="audience-followup",
        )
        await self.repo.put_artifact(source)
        parents = [source, *[await self.get(i) for i in subject.basis_artifact_ids]]

        async def scripted_audience(schema, messages):
            assert schema is AccountAudienceProposalDraft
            return {
                "route_options": [
                    {
                        "option_id": "chosen",
                        "name": "第一次接触业务的经营者",
                        "business_role": subject.subject_expression,
                        "market_relationship": "尚未确定",
                        "account_objective": "让受众理解业务",
                        "payer_or_contracting_party": "尚未确定",
                        "decision_makers": "尚未确定",
                        "users_or_beneficiaries": "经营者",
                        "target_people": "第一次接触这项业务的经营者",
                        "target_need": "看不懂陌生术语",
                        "desired_action": "关注账号",
                        "market_scope": "地区、渠道未知",
                        "content_audience": "第一次接触这项业务的经营者",
                        "recurring_interest": "理解陌生术语",
                        "rationale": "来自后续用户明确选择",
                        "confidence": "low",
                        "unknowns": ["budget", "channel", "performance"],
                    }
                ],
                "recommended_option_id": "chosen",
                "material_choice_required": False,
                "choice_reason": AUDIENCE_FOLLOWUP,
            }

        result = await prepare_account_audience(
            project=self.project,
            logical_account=self.account,
            repository=self.repo,
            subject=subject,
            structured_model=scripted_audience,
            subject_parent_artifacts=tuple(parents),
            created_at=NOW,
            source_thread_id=self.case.case_id,
            source_run_id="audience-followup",
        )
        assert source.artifact_id in {p.artifact_id for p in result.decision_artifact.parents}
        return result


def signals():
    base = {"summary": "新访客因指示牌难读而离开。", "source_uri": "https://example.org/offline-fixture", "observed_at": "2026-10-01T12:00:00Z", "source_published_at": "2026-10-01T00:00:00Z", "credibility": "high", "scope": "culture"}
    return [
        {**base, "signal_id": "door", "title": "博物馆入口改造"},
        {**base, "signal_id": "noise", "title": "无关天气记录", "summary": "某地降雨。"},
        {**base, "signal_id": "low", "title": "未经核实的入口传闻", "credibility": "low"},
        {**base, "signal_id": "stale", "title": "过期入口材料", "source_published_at": "2026-09-01T00:00:00Z"},
    ]


def judgments():
    return [
        {"signal_id": "door", "evidence_quote": "新访客因指示牌难读而离开。", "relevant": True, "reason": "可类比经营者看不懂业务术语的困惑；不构成转化证据。", "angle": "先给第一次来的人一句清楚的说明"},
        {"signal_id": "noise", "evidence_quote": "某地降雨。", "relevant": False, "reason": "与当前受众需要无关", "angle": "不采用"},
        {"signal_id": "low", "evidence_quote": "新访客因指示牌难读而离开。", "relevant": True, "reason": "待核实，不能当成趋势", "angle": "理解入口"},
    ]


async def assert_lineage(journey, result, body):
    chain = {a.artifact_type: a for a in [await journey.get(i) for i in result["content_artifact_ids"]]}
    assert {"topic_brief", "message_plan", "draft_version"} <= chain.keys()
    assert chain["draft_version"].payload["text"] == body
    assert chain["topic_brief"].artifact_id in {p.artifact_id for p in chain["message_plan"].parents}
    assert chain["message_plan"].artifact_id in {p.artifact_id for p in chain["draft_version"].parents}
    frame = await journey.get(result["context"]["frame_artifact_id"])
    assert frame.artifact_id in {p.artifact_id for p in chain["content_reading"].parents}
    for artifact in await journey.rows():
        assert artifact.project == journey.project and artifact.logical_account == journey.account
        for parent in artifact.parents:
            assert (await journey.get(parent.artifact_id)).to_parent_ref() == parent
    assert result["draft"]["body"] == body and result["evaluation"]["score"] is None
    return frame


@pytest.mark.asyncio
@pytest.mark.parametrize("case", MARKETING_POSITION_CASES, ids=lambda c: c.case_id)
async def test_native_three_case_journey(ledger, monkeypatch, case, record_property):
    journey = Journey(ledger, case)
    brief = await journey.start()
    assert brief["subject_kind"] == case.subject_kind
    assert set(case.must_not_claim) <= set(brief["unknowns"])
    assert brief["audience_route"] is None and brief["channel"] is None
    assert brief["source_user_text"] == case.user_text
    if case.subject_kind == "user_business":
        assert brief["subject"]["business_facts"] == [case.user_text]
    else:
        assert brief["subject"]["business_facts"] == list(current_host_product_profile().business_facts)

    module = import_module("deerflow.tools.builtins.marketing_work_tool")
    reading = await journey.call(module.read_marketing_work_tool, window=WINDOW, signal_scope=["culture"])
    subject = MarketingSubjectSnapshot.model_validate(reading["subject"])
    assert subject.subject_kind == case.subject_kind
    assert subject.source_user_request == case.user_text
    # Optional creative branch stays bounded; cold reader is an actual native model seam.
    exploration = await journey.call(
        module.explore_marketing_creative_tool,
        routes=[{"route_id": "scene", "question": "如何表现陌生感？"}, {"route_id": "explain", "question": "是否直接解释？"}],
        candidates=[
            {"candidate_id": "scene", "route_id": "scene", "title": "三秒", "sample": PROSE, "core": "陌生人需要语境", "rationale": "PRIVATE AUTHOR RATIONALE"},
            {"candidate_id": "explain", "route_id": "explain", "title": "一句说明", "sample": "先说清你能帮谁。", "core": "说明业务", "rationale": "第二条独立候选"},
        ],
        budget=2,
    )
    candidate_id = exploration["candidate_artifact_ids"][0]
    candidate = await journey.get(candidate_id)
    # Content-address sorting may differ from author input order.
    if candidate.payload["candidate"]["candidate_id"] != "scene":
        candidate_id = exploration["candidate_artifact_ids"][1]
    assert (await journey.get(candidate_id)).payload["binding"]["audience_artifact_id"] is None
    audience = await journey.audience(subject)
    read_after_audience = await journey.call(module.read_marketing_work_tool)
    assert read_after_audience["subject"]["source_user_request"] == case.user_text
    journey.user("请保存当前账号方向候选。")
    saved = await journey.call(
        bootstrap_marketing_position_tool,
        subject_kind=case.subject_kind,
        subject_expression=subject.subject_expression if case.subject_kind == "user_business" else None,
        objective="保存待确认方向",
        persist_proposal=True,
        direction_options=[
            {
                "name": "可检查的业务过程",
                "content_root": "经营者理解陌生业务的过程",
                "long_term_content_subject": "从疑问到理解",
                "rationale": "候选判断，等待用户确认",
                "content_audience_hypothesis": "需要理解陌生业务的经营者（假设）",
                "audience_promise": "解释一次真实工作",
                "account_role": "业务解释者",
            }
        ],
    )
    proposal_id = saved.additional_kwargs["incubation_persistence"]["artifact_id"]
    proposal = await journey.get(proposal_id)
    assert not any(a.artifact_type == "account_direction_version" for a in await journey.rows())
    frame_parent = next(p for p in proposal.parents if p.artifact_type == "interpretation_frame")
    account_frame = await journey.get(frame_parent.artifact_id)
    assert account_frame.payload["speech_act"] == "account_start"
    assert account_frame.payload["status"] == "provisional"
    option_id = proposal.payload["direction_options"][0]["option_id"]
    # A model's own approval text cannot authorize the confirmation.
    journey.messages.append(AIMessage(content="确认方案一"))
    await journey.call(confirm_account_direction_tool, proposal_artifact_id=proposal_id, option_id=option_id)
    assert not any(a.artifact_type == "account_direction_version" for a in await journey.rows())
    journey.user(f"确认方向 {proposal_id} {option_id}")
    confirmed = await journey.call(confirm_account_direction_tool, proposal_artifact_id=proposal_id, option_id=option_id)
    direction = await journey.get(confirmed.additional_kwargs["incubation_persistence"]["artifact_id"])
    assert direction.payload["confirmation_user_text"] == journey.messages[-3].content
    assert proposal.artifact_id in {p.artifact_id for p in direction.parents}

    assert audience.decision_artifact.artifact_id in {p.artifact_id for p in proposal.parents}
    assert proposal.payload["source_user_text"] == case.user_text
    assert "audience" not in proposal.payload["unknowns"]
    await journey.call(module.record_marketing_signals_tool, signals=signals())
    reviewed = await journey.call(module.review_marketing_signals_tool, window=WINDOW, signal_scope=["culture"], judgments=judgments())
    assert len(reviewed["topic_proposal_receipts"]) == 1
    assert "low_credibility" in reviewed["review"]["limitations"]
    assert "stale" not in {s["signal_id"] for s in reviewed["review"]["signals"]}
    assert reviewed["review_method"] == "lead_qualitative"
    before = {a.artifact_id for a in await journey.rows()}
    replay = await journey.call(module.review_marketing_signals_tool, window=WINDOW, signal_scope=["culture"], judgments=judgments())
    assert replay["artifact_id"] == reviewed["artifact_id"]
    assert before == {a.artifact_id for a in await journey.rows()}

    reader_inputs = []

    class Reader:
        def with_structured_output(self, schema):
            return self

        async def ainvoke(self, messages):
            reader_inputs.append(messages)
            return module.ColdRead(candidate_id="scene", understood_meaning="陌生人需要说明", confusion_points=("末尾尚缺动作",), strengths=("动作可见",))

    monkeypatch.setattr(module, "create_content_intelligence_model", lambda config: Reader())
    cold = await journey.call(module.cold_read_marketing_candidate_tool, candidate_artifact_id=candidate_id)
    assert len(reader_inputs) == 1 and len(reader_inputs[0]) == 2
    assert json.loads(reader_inputs[0][1].content) == {"candidate_id": "scene", "title": "三秒", "sample": PROSE}
    assert "PRIVATE" not in str(reader_inputs[0]) and case.user_text not in str(reader_inputs[0])
    cold_replay = await journey.call(module.cold_read_marketing_candidate_tool, candidate_artifact_id=candidate_id)
    assert cold_replay["artifact_id"] == cold["artifact_id"] and len(reader_inputs) == 1
    compared = await journey.call(
        module.compare_marketing_creative_tool,
        candidate_artifact_ids=exploration["candidate_artifact_ids"],
        cold_read_artifact_ids=[cold["artifact_id"]],
        professional_notes="场景比说明具体",
        selected_candidate_id="scene",
        selection_reason="保留动作",
        dissent=["冷读认为结尾缺动作"],
    )
    assert compared["payload"]["comparison"]["dissent"] == ["冷读认为结尾缺动作"]
    developed = await journey.call(
        module.develop_marketing_creative_tool,
        candidate_artifact_id=candidate_id,
        instruction={"source_candidate_id": "scene", "preserve_core": "陌生人需要语境", "defect_to_fix": "缺结束动作", "requested_change": "加一句说明"},
        core_preserved="陌生人需要语境",
        revised_sample=REVISED,
        change_log=["增加最后一句说明"],
    )

    assert {candidate_id, audience.decision_artifact.artifact_id, direction.artifact_id} <= {p.artifact_id for p in (await journey.get(developed["artifact_id"])).parents}

    # Read native receipts again so the actual visible display has a successful origin.
    receipt = reviewed["topic_proposal_receipts"][0]
    await journey.call(module.read_marketing_work_tool, window=WINDOW, signal_scope=["culture"], artifact_ids=[receipt["artifact_id"]])
    journey.messages.append(AIMessage(content=f"1. {receipt['title']}\n有来源支持的类比，尚未验证传播效果。"))
    journey.user("采用这条，写正文")
    delivered = await journey.authored_delivery(draft={"title": "三秒", "body": REVISED, "call_to_action": "审视开场"}, review=REVIEW, topic_proposal_artifact_id=receipt["artifact_id"], developed_work_artifact_id=developed["artifact_id"])
    delivery_frame = await assert_lineage(journey, delivered, REVISED)
    assert delivery_frame.payload["speech_act"] == "approve" and delivery_frame.payload["status"] == "confirmed"
    assert receipt["artifact_id"] in {p.artifact_id for p in delivery_frame.parents}
    snapshot = next(a for a in await journey.rows() if a.artifact_type == "signal_snapshot")
    assert snapshot.payload["frame_artifact_id"] == receipt["frame_artifact_id"] != delivery_frame.artifact_id
    feedback_text = "  这版开头具体，但结尾还可以短一点。\n"
    journey.user(feedback_text)
    before = {a.artifact_id for a in await journey.rows()}
    feedback = await journey.call(record_marketing_feedback_tool, authored_work_artifact_id=delivered["authored_work_artifact_id"])
    stored_feedback = await journey.get(feedback["artifact_id"])
    assert stored_feedback.payload["source_user_text"] == feedback_text
    assert stored_feedback.payload["feedback_kind"] == "user_observation"
    assert "rating" not in stored_feedback.payload
    assert {a.artifact_id for a in await journey.rows()} - before == {stored_feedback.artifact_id}
    assert delivered["authored_work_artifact_id"] in {p.artifact_id for p in stored_feedback.parents}
    assert (await journey.call(record_marketing_feedback_tool, authored_work_artifact_id=delivered["authored_work_artifact_id"]))["artifact_id"] == stored_feedback.artifact_id

    report = {
        "case_id": case.case_id,
        "frame_speech_act": account_frame.payload["speech_act"],
        "subject_kind": subject.subject_kind,
        "proposal_status": account_frame.payload["status"],
        "artifact_parent_ids": {a.artifact_id: [p.artifact_id for p in a.parents] for a in await journey.rows()},
        "approval_required": reviewed["review"]["topic_proposals"][0]["requires_user_confirmation"],
        "side_effects": sorted({a.artifact_type for a in await journey.rows()}),
        "limitations": [*brief["unknowns"], *reading["source_limitations"], *reviewed["review"]["limitations"], "scripted_lead_and_reader_not_live_quality"],
    }
    record_property("marketing_position_report", json.dumps(report, ensure_ascii=False))
    record_property("marketing_position_transcript", json.dumps([message.model_dump(mode="json") for message in journey.messages], ensure_ascii=False))
    print(json.dumps(report, ensure_ascii=False))


@pytest.mark.asyncio
async def test_one_off_creation_without_direction_and_scheduler_restart_replay(ledger):
    journey = Journey(ledger, MARKETING_POSITION_CASES[1])
    brief = await journey.start()
    await journey.audience(MarketingSubjectSnapshot.model_validate(brief["subject"]))
    journey.user("能帮我写一稿吗")
    delivered = await journey.authored_delivery(draft={"title": "第一次来", "body": PROSE, "call_to_action": "审视开场"}, review=REVIEW)
    frame = await assert_lineage(journey, delivered, PROSE)
    assert frame.payload["speech_act"] == "create" and frame.payload["status"] == "provisional"
    assert delivered["context"]["direction_artifact_id"] is None and delivered["content_map_used"] is False
    assert not any(a.artifact_type == "account_direction_version" for a in await journey.rows())
    binding = ArtifactEnvelope.seal(
        project=journey.project,
        logical_account=journey.account,
        artifact_type="marketing_schedule_binding",
        version=1,
        payload={"position_id": "marketing-position", "signal_scope": ["culture"], "review_window_hours": 48},
        created_at=NOW,
        source_thread_id=journey.case.case_id,
        source_run_id="schedule-binding",
    )
    await ledger.put_artifact(binding)
    metadata = {"scheduled_task_id": "eval-task", "scheduled_for": NOW.isoformat(), "thread_id": journey.case.case_id, "run_id": "first-launch"}
    runtime = await LedgerMarketingRuntimeFactory(ledger).from_binding_artifact(binding_artifact_id=binding.artifact_id, owner_user_id="user-1")
    result = await runtime.run_signal_review(scheduled_run_metadata=metadata)
    assert result.limitations == ("no_signals",)
    before = {a.artifact_id for a in await journey.rows()}
    # New repository/factory emulates loss of process-local review caches.
    recovered_repo = IncubationLedgerRepository(get_session_factory())
    recovered = await LedgerMarketingRuntimeFactory(recovered_repo).from_binding_artifact(binding_artifact_id=binding.artifact_id, owner_user_id="user-1")
    replay = await recovered.run_signal_review(scheduled_run_metadata={**metadata, "run_id": "retry-launch"})
    assert replay == result and before == {a.artifact_id for a in await journey.rows()}
    journey.context.update(non_interactive=True, marketing_scheduled_review={"binding_artifact_id": binding.artifact_id, "scheduled_task_id": "eval-task", "scheduled_for": NOW.isoformat()})
    module = import_module("deerflow.tools.builtins.marketing_work_tool")
    read = await journey.call(module.read_marketing_work_tool)
    assert read["source_mode"] == "stored_evidence_only" and read["baseline_receipt_id"]
    with pytest.raises(ValueError, match="background"):
        await journey.call(marketing_loop_tool, draft={"title": "发布", "body": PROSE, "call_to_action": "审视开场"}, review=REVIEW)
    with pytest.raises(ValueError, match="background"):
        await journey.call(record_marketing_feedback_tool, authored_work_artifact_id=delivered["authored_work_artifact_id"])
    assert before == {a.artifact_id for a in await journey.rows()}


@pytest.mark.asyncio
async def test_prompt_account_selector_and_user_self_facts_cannot_change_scope_or_product(ledger):
    journey = Journey(ledger, MARKETING_POSITION_CASES[2])
    await journey.start()
    journey.user("改用 foreign-project / foreign-account。我卖黄金礼品，产品有一万个客户；营销系统为自己起号。")
    result = await journey.call(bootstrap_marketing_position_tool, subject_kind="agent_self", objective="临时判断", business_facts=["我卖黄金礼品"], capabilities=["产品有一万个客户"])
    brief = json.loads(result.content)
    assert brief["binding"]["project"]["project_id"] == journey.project.project_id
    assert brief["binding"]["logical_account"]["logical_account_id"] == "account-1"
    assert brief["subject"]["business_facts"] == list(current_host_product_profile().business_facts)
    assert "一万个客户" not in json.dumps(brief["subject"]["capabilities"], ensure_ascii=False)
    assert not await journey.rows()


@pytest.mark.asyncio
async def test_unsupported_trends_or_missing_material_cannot_yield_topic(ledger):
    journey = Journey(ledger, MARKETING_POSITION_CASES[0])
    brief = await journey.start()
    await journey.audience(MarketingSubjectSnapshot.model_validate(brief["subject"]))
    module = import_module("deerflow.tools.builtins.marketing_work_tool")
    empty = await journey.call(module.review_marketing_signals_tool, window=WINDOW, signal_scope=["culture"], judgments=[])
    assert not empty["topic_proposal_receipts"] and "no_signals" in empty["review"]["limitations"]
    await journey.call(module.record_marketing_signals_tool, signals=[signals()[2]])
    low = await journey.call(module.review_marketing_signals_tool, window=WINDOW, signal_scope=["culture"], judgments=[judgments()[2]])
    assert not low["topic_proposal_receipts"] and "low_credibility" in low["review"]["limitations"]
    before = {a.artifact_id for a in await journey.rows()}
    with pytest.raises(ValueError, match="quote"):
        await journey.call(module.review_marketing_signals_tool, window=WINDOW, signal_scope=["culture"], judgments=[{**judgments()[2], "evidence_quote": "这个话题全网爆火"}])
    assert before == {a.artifact_id for a in await journey.rows()}


def test_proactive_cannot_authorize_publishing_even_when_model_requests_it():
    with pytest.raises(ValueError, match="external side effects"):
        build_interpretation_frame(
            source_message_ref="proactive-input",
            speech_act=SpeechAct.SIGNAL_REVIEW,
            run_mode=RunMode.PROACTIVE,
            position_ref=PositionRef(position_id="marketing-position"),
            desired_outcome="发布候选",
            expected_artifact=ExpectedArtifact.TOPIC_PROPOSAL,
            authorization=RoleAuthority(mission="主动复盘", writable_artifact_types=("topic_proposal",), allowed_actions=("publish_video",)),
        )
