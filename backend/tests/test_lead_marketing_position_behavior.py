import json
from datetime import UTC, datetime
from importlib import import_module

import pytest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from deerflow.incubation.contracts import ArtifactEnvelope
from deerflow.tools.builtins.marketing_loop_tool import marketing_loop_tool
from deerflow.tools.builtins.marketing_position_tool import bootstrap_marketing_position_tool
from tests.test_marketing_position_bootstrap import ACCOUNT, PROJECT, MemoryRepository, _runtime
from tests.test_marketing_signal_review import _audience, _window


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["user_business", "agent_self"])
async def test_first_use_provisional_brief_continues_same_lead_without_writes(monkeypatch, kind):
    repo = MemoryRepository()
    repo.projects.clear()
    repo.accounts.clear()
    monkeypatch.setattr(import_module("deerflow.tools.builtins.marketing_position_tool"), "get_incubation_repository", lambda: repo)
    runtime = _runtime("我是做 FDE 培训的，怎么起号？")
    runtime.context.pop("incubation_project_id")
    runtime.context.pop("incubation_logical_account_id")
    result = await bootstrap_marketing_position_tool.ainvoke({"runtime": runtime, "subject_kind": kind, "objective": "方向候选"})
    message = result.update["messages"][0]
    brief = json.loads(message.content)
    assert brief["subject"]["subject_kind"] == kind
    assert brief["unknowns"]
    assert not bootstrap_marketing_position_tool.return_direct
    assert not message.additional_kwargs.get("deerflow_direct_response")
    assert not repo.projects and not repo.accounts and not repo.artifacts


def test_native_tool_schema_excludes_model_identity_and_requires_authored_work():
    props = marketing_loop_tool.tool_call_schema.model_json_schema()["properties"]
    assert "context" not in props and "business" not in props and "audience" not in props
    assert {"draft", "review"} <= props.keys()
    module = import_module("deerflow.tools.builtins.marketing_work_tool")
    for native in module.MARKETING_WORK_TOOLS:
        props = native.tool_call_schema.model_json_schema()["properties"]
        assert not {"runtime", "binding", "frame", "owner_user_id", "project_id", "position_ref"} & props.keys()


def test_runtime_rules_are_separate_from_identity():
    from deerflow.agents.lead_agent.agent_core_contract import PRODUCTION_AGENT_KERNEL
    from deerflow.agents.lead_agent.prompt import MARKETING_POSITION_RUNTIME_RULES, SYSTEM_PROMPT_TEMPLATE

    assert MARKETING_POSITION_RUNTIME_RULES in SYSTEM_PROMPT_TEMPLATE
    assert MARKETING_POSITION_RUNTIME_RULES not in PRODUCTION_AGENT_KERNEL
    assert "HostProductProfile" in MARKETING_POSITION_RUNTIME_RULES
    assert "provisional" in MARKETING_POSITION_RUNTIME_RULES


@pytest.mark.asyncio
async def test_proactive_cannot_confirm_even_with_historical_approval(monkeypatch):
    module = import_module("deerflow.tools.builtins.account_direction_tool")
    repo = MemoryRepository()
    monkeypatch.setattr(module, "get_incubation_repository", lambda: repo)
    runtime = _runtime("确认方案一")
    runtime.context["non_interactive"] = True
    called = []

    async def forbidden(**kwargs):
        called.append(kwargs)
        raise RuntimeError("must not enter confirmation")

    monkeypatch.setattr(module, "confirm_account_direction", forbidden)
    await module.confirm_account_direction_tool.ainvoke({"runtime": runtime, "proposal_artifact_id": "old", "option_id": "one"})
    assert not called


class WorkRepository(MemoryRepository):
    async def get_artifact(self, artifact_id, *, owner_user_id):
        a = self.artifacts.get(artifact_id)
        return a if a and a.project.owner_user_id == owner_user_id else None


def seal(kind, payload, *, parents=(), account=ACCOUNT, version=1):
    return ArtifactEnvelope.seal(
        project=PROJECT, logical_account=account, artifact_type=kind, version=version, payload=payload, parents=parents, created_at=datetime(2026, 10, 1, tzinfo=UTC), source_thread_id="thread-1", source_run_id="run-1"
    )


@pytest.fixture
def work_setup(monkeypatch):
    module = import_module("deerflow.tools.builtins.marketing_work_tool")
    repo = WorkRepository()
    audience = _audience()
    a = seal("account_audience_decision", audience.model_dump(mode="json"), version=2)
    repo.artifacts[a.artifact_id] = a
    monkeypatch.setattr(module, "get_incubation_repository", lambda: repo)
    runtime = _runtime("请写一个关于留住第一次来访者的短文")
    runtime.context["marketing_position_id"] = "marketing-position"
    return module, repo, runtime


async def record_indirect(module, runtime):
    return await module.record_marketing_signals_tool.ainvoke(
        {
            "runtime": runtime,
            "signals": [
                {
                    "signal_id": "museum",
                    "title": "博物馆入口改造",
                    "summary": "新访客因指示牌难读而离开。",
                    "source_uri": "https://example.org/museum",
                    "observed_at": "2026-10-01T00:00:00Z",
                    "source_published_at": "2026-10-01T00:00:00Z",
                    "credibility": "high",
                    "scope": "culture",
                }
            ],
        }
    )


def indirect_judgment(**overrides):
    return {
        "signal_id": "museum",
        "evidence_quote": "新访客因指示牌难读而离开。",
        "relevant": True,
        "reason": "新访客看不懂入口提示的困惑，可作为新观众进入直播间时缺少语境的类比；不是效果证据。",
        "angle": "第一次来到这里的人，能否知道接下来会发生什么？",
        **overrides,
    }


@pytest.mark.asyncio
async def test_native_signal_review_preserves_evidence_bound_indirect_relevance(work_setup):
    module, repo, runtime = work_setup
    await record_indirect(module, runtime)
    args = {"runtime": runtime, "window": _window(), "signal_scope": ["culture"]}
    read = await module.read_marketing_work_tool.ainvoke(args)
    assert read["signals"][0]["signal_id"] == "museum"
    result = await module.review_marketing_signals_tool.ainvoke({**args, "judgments": [indirect_judgment()]})
    assert result["review"]["topic_proposals"][0]["relevance_reason"] == indirect_judgment()["reason"]
    receipt = repo.artifacts[result["artifact_id"]]
    assert receipt.payload["review_method"] == "lead_qualitative"
    with pytest.raises(ValueError, match="quote"):
        await module.review_marketing_signals_tool.ainvoke({**args, "judgments": [indirect_judgment(evidence_quote="made up")]})


@pytest.mark.asyncio
async def test_native_creative_cold_reader_is_blind_and_revision_is_exact(work_setup, monkeypatch):
    module, repo, runtime = work_setup
    prose = "  门口的人停了三秒。\n\n他不是不感兴趣，只是不知道这里正在发生什么。\n"
    result = await module.explore_marketing_creative_tool.ainvoke(
        {
            "runtime": runtime,
            "routes": [{"route_id": "door", "question": "如何表现缺少语境？"}],
            "candidates": [{"candidate_id": "c1", "route_id": "door", "title": "三秒", "sample": prose, "rationale": "SECRET AUTHOR INTENT", "core": "陌生人需要语境"}],
            "budget": 1,
        }
    )
    candidate_id = result["candidate_artifact_ids"][0]
    calls = []

    class Reader:
        def with_structured_output(self, schema):
            assert schema is module.ColdRead
            return self

        async def ainvoke(self, messages):
            calls.extend(messages)
            return module.ColdRead(candidate_id="c1", understood_meaning="陌生人缺少语境", strengths=("可见的动作",))

    monkeypatch.setattr(module, "create_content_intelligence_model", lambda config: Reader())
    cold = await module.cold_read_marketing_candidate_tool.ainvoke({"runtime": runtime, "candidate_artifact_id": candidate_id})
    assert len(calls) == 2
    assert set(json.loads(calls[1].content)) == {"candidate_id", "title", "sample"}
    assert "SECRET" not in str(calls)
    compared = await module.compare_marketing_creative_tool.ainvoke(
        {"runtime": runtime, "candidate_artifact_ids": [candidate_id], "cold_read_artifact_ids": [cold["artifact_id"]], "professional_notes": "动作具体，但结尾可更克制", "selected_candidate_id": "c1", "selection_reason": "保留动作"}
    )
    assert compared["payload"]["comparison"]["selected_candidate_id"] == "c1"
    revised = prose + "\n先给他一句清楚的说明。"
    developed = await module.develop_marketing_creative_tool.ainvoke(
        {
            "runtime": runtime,
            "candidate_artifact_id": candidate_id,
            "instruction": {"source_candidate_id": "c1", "preserve_core": "陌生人需要语境", "defect_to_fix": "缺少结束动作", "requested_change": "补一条动作"},
            "core_preserved": "陌生人需要语境",
            "revised_sample": revised,
            "change_log": ["增加说明动作"],
        }
    )
    loop = await marketing_loop_tool.ainvoke(
        {
            "runtime": runtime,
            "draft": {"title": "三秒", "body": revised, "call_to_action": "想想你的开场"},
            "review": {"reasoning": "动作具象，类比仍需要真实观众反馈验证", "strengths": ["具体"], "risks": ["类比不等于转化证明"]},
            "developed_work_artifact_id": developed["artifact_id"],
        }
    )
    chain = {repo.artifacts[i].artifact_type: repo.artifacts[i] for i in loop["content_artifact_ids"]}
    assert {"topic_brief", "message_plan", "draft_version"}.issubset(chain)
    assert chain["draft_version"].payload["text"] == revised
    assert chain["topic_brief"].payload["question"] == "三秒"
    assert chain["topic_brief"].payload["mechanism"] == "陌生人需要语境"
    assert chain["message_plan"].payload["topic_title"] == "三秒"
    assert chain["message_plan"].payload["point_of_view"] == revised.strip()
    assert chain["message_plan"].artifact_id in {p.artifact_id for p in chain["draft_version"].parents}
    assert chain["topic_brief"].artifact_id in {p.artifact_id for p in chain["message_plan"].parents}
    content_frame = repo.artifacts[loop["context"]["frame_artifact_id"]]
    assert developed["artifact_id"] in {p.artifact_id for p in content_frame.parents}
    assert content_frame.artifact_id in {p.artifact_id for p in chain["content_reading"].parents}
    assert loop["context"]["direction_artifact_id"] is None
    assert loop["content_map_used"] is False
    assert not any(a.artifact_type == "account_direction_version" for a in repo.artifacts.values())
    assert loop["draft"]["body"] == revised
    assert loop["evaluation"]["score"] is None
    stored = repo.artifacts[loop["authored_work_artifact_id"]]
    assert stored.payload["qualitative_review"]["reasoning"] == "动作具象，类比仍需要真实观众反馈验证"
    assert developed["artifact_id"] in {p.artifact_id for p in stored.parents}


@pytest.mark.asyncio
async def test_approved_topic_preserves_original_review_and_new_content_frames(work_setup):
    module, repo, runtime = work_setup
    await record_indirect(module, runtime)
    reviewed = await module.review_marketing_signals_tool.ainvoke({"runtime": runtime, "window": _window(), "signal_scope": ["culture"], "judgments": [indirect_judgment()]})
    proposal = next(a for a in repo.artifacts.values() if a.artifact_type == "topic_proposal")
    snapshot = next(a for a in repo.artifacts.values() if a.artifact_type == "signal_snapshot")
    args = {
        "runtime": runtime,
        "draft": {"title": "三秒", "body": "陌生人需要一句说明。", "call_to_action": "审视开场"},
        "review": {"reasoning": "类比可用，尚未验证", "strengths": ["具体"], "risks": ["待验证"]},
        "topic_proposal_artifact_id": proposal.artifact_id,
    }
    with pytest.raises(ValueError, match="latest user approval"):
        await marketing_loop_tool.ainvoke(args)
    runtime.state["messages"].append(HumanMessage(content=f"批准选题 {proposal.artifact_id}"))
    result = await marketing_loop_tool.ainvoke(args)
    assert result["content_artifact_ids"]
    new_frame = repo.artifacts[result["context"]["frame_artifact_id"]]
    assert new_frame.artifact_id != reviewed["review"]["frame_artifact_id"]
    assert snapshot.payload["frame_artifact_id"] == reviewed["review"]["frame_artifact_id"]
    assert proposal.artifact_id in {p.artifact_id for p in new_frame.parents}


@pytest.mark.asyncio
async def test_scheduled_native_tools_read_only_bound_window_scope_and_refine(work_setup):
    module, repo, runtime = work_setup
    await record_indirect(module, runtime)
    binding = seal("marketing_schedule_binding", {"position_id": "marketing-position", "signal_scope": ["culture"], "review_window_hours": 48})
    repo.artifacts[binding.artifact_id] = binding
    runtime.context.update(non_interactive=True, marketing_scheduled_review={"binding_artifact_id": binding.artifact_id, "scheduled_for": "2026-10-02T00:00:00+00:00", "scheduled_task_id": "task-1"})
    read = await module.read_marketing_work_tool.ainvoke({"runtime": runtime})
    assert read["signals"][0]["signal_id"] == "museum"
    result = await module.review_marketing_signals_tool.ainvoke({"runtime": runtime, "judgments": [indirect_judgment()]})
    receipt = repo.artifacts[result["artifact_id"]]
    assert binding.artifact_id in {p.artifact_id for p in receipt.parents}
    assert receipt.payload["scheduled_slot"]["scheduled_task_id"] == "task-1"
    for extra in ({"signal_scope": ["other"]}, {"window": _window()}):
        with pytest.raises(ValueError, match="server-owned"):
            await module.read_marketing_work_tool.ainvoke({"runtime": runtime, **extra})
    runtime.context["marketing_position_id"] = "other"
    with pytest.raises(ValueError, match="scope"):
        await module.read_marketing_work_tool.ainvoke({"runtime": runtime})


def test_gateway_scrubs_forged_scheduled_context():
    from app.gateway.services import merge_run_context_overrides, strip_internal_context_keys

    value = {"marketing_scheduled_review": {"binding_artifact_id": "forged"}, "non_interactive": True}
    config = {"context": dict(value), "configurable": dict(value)}
    merge_run_context_overrides(config, value, internal=False)
    strip_internal_context_keys(config)
    assert all("marketing_scheduled_review" not in config[k] for k in ("context", "configurable"))


@pytest.mark.asyncio
async def test_fresh_implicit_account_can_read_and_explore_without_audience_gate(work_setup):
    module, repo, runtime = work_setup
    repo.artifacts.clear()
    repo.projects.clear()
    repo.accounts.clear()
    runtime.context.pop("incubation_project_id")
    runtime.context.pop("incubation_logical_account_id")
    read = await module.read_marketing_work_tool.ainvoke({"runtime": runtime})
    assert read["audience"] is None and "audience" in read["unknowns"]
    assert not repo.artifacts and not repo.projects
    explored = await module.explore_marketing_creative_tool.ainvoke(
        {
            "runtime": runtime,
            "routes": [{"route_id": "one", "question": "呈现一个可见动作"}],
            "candidates": [{"candidate_id": "one", "route_id": "one", "title": "第一次", "sample": "他停在门口。", "rationale": "临时创意，受众未知"}],
            "budget": 1,
        }
    )
    assert explored["candidate_artifact_ids"]
    assert repo.projects and repo.accounts
    assert {a.artifact_type for a in repo.artifacts.values()} == {"marketing_subject_snapshot", "interpretation_frame", "creative_candidate"}


@pytest.mark.asyncio
@pytest.mark.parametrize("latest", ["先查资料吧", "我不确认第一个方向。", "他说“我确认第一个方向。”", "如果合适我会确认第一个方向"])
async def test_latest_unrelated_denied_quoted_or_conditional_message_cannot_confirm(monkeypatch, latest):
    from tests.test_account_direction_tool import _proposal_args, _Repository
    from tests.test_account_direction_tool import _runtime as direction_runtime

    module = import_module("deerflow.tools.builtins.account_direction_tool")
    repo = _Repository()
    monkeypatch.setattr(module, "get_incubation_repository", lambda: repo)
    runtime = direction_runtime(messages=[HumanMessage(content="我是做黄金礼品的，我要怎么起号？")])
    await module.propose_account_direction_tool.ainvoke(_proposal_args(runtime))
    proposal = next(a for a in repo.artifacts.values() if a.artifact_type == "account_direction_proposal")
    runtime.state["messages"].extend([HumanMessage(content="我确认第一个方向。"), HumanMessage(content=latest)])
    result = await module.confirm_account_direction_tool.ainvoke({"runtime": runtime, "proposal_artifact_id": proposal.artifact_id, "option_id": "direction_1"})
    assert "没有确认" in result.update["messages"][0].content
    assert not any(a.artifact_type == "account_direction_version" for a in repo.artifacts.values())


@pytest.mark.asyncio
async def test_self_bootstrap_continues_into_creative_with_host_profile(work_setup, monkeypatch):
    module, repo, runtime = work_setup
    repo.artifacts.clear()
    monkeypatch.setattr(import_module("deerflow.tools.builtins.marketing_position_tool"), "get_incubation_repository", lambda: repo)
    runtime.state["messages"].append(AIMessage(content="", tool_calls=[{"id": runtime.tool_call_id, "name": "bootstrap_marketing_position", "args": {"subject_kind": "agent_self"}}]))
    bootstrap = await bootstrap_marketing_position_tool.ainvoke({"runtime": runtime, "subject_kind": "agent_self", "objective": "为这个产品写一段自我介绍"})
    runtime.state["messages"].extend(bootstrap.update["messages"])
    await module.explore_marketing_creative_tool.ainvoke(
        {
            "runtime": runtime,
            "routes": [{"route_id": "self", "question": "如何说明产品作用"}],
            "candidates": [{"candidate_id": "self", "route_id": "self", "title": "我们在做什么", "sample": "让营销判断可验证。", "rationale": "先讲事实"}],
            "budget": 1,
        }
    )
    subject = next(a for a in repo.artifacts.values() if a.artifact_type == "marketing_subject_snapshot")
    profile = next(a for a in repo.artifacts.values() if a.artifact_type == "host_product_profile")
    assert subject.payload["subject_kind"] == "agent_self"
    assert profile.artifact_id in subject.payload["basis_artifact_ids"]
    assert profile.artifact_id in {p.artifact_id for p in subject.parents}


def test_artifact_payload_preserves_whitespace_and_metadata_parent_roundtrip():
    artifact = ArtifactEnvelope.seal(
        project=PROJECT,
        logical_account=ACCOUNT,
        artifact_type="  creative_candidate  ",
        version=1,
        payload={"nested": {"sample": "  line one\n\nline two\n"}},
        parents=(),
        created_at=datetime.now(UTC),
        source_thread_id=" thread ",
        source_run_id=" run ",
    )
    assert artifact.payload["nested"]["sample"] == "  line one\n\nline two\n"
    assert (artifact.artifact_type, artifact.source_thread_id, artifact.source_run_id) == ("creative_candidate", "thread", "run")
    validated = ArtifactEnvelope.model_validate(artifact.model_dump(mode="json"))
    assert validated.to_parent_ref() == artifact.to_parent_ref()
    child = seal("child", {"text": " next "}, parents=(artifact.to_parent_ref(),))
    assert child.parents[0].artifact_type == artifact.artifact_type


@pytest.mark.parametrize("field", ["artifact_type", "source_thread_id", "source_run_id"])
def test_artifact_metadata_cannot_be_whitespace_only(field):
    kwargs = {"project": PROJECT, "logical_account": ACCOUNT, "artifact_type": "sample", "version": 1, "payload": {"text": " x "}, "created_at": datetime.now(UTC), "source_thread_id": "thread", "source_run_id": "run"}
    kwargs[field] = "  "
    with pytest.raises(ValueError, match="blank"):
        ArtifactEnvelope.seal(**kwargs)


@pytest.mark.asyncio
async def test_scheduled_collection_uses_only_bound_evidence_scope_window(work_setup):
    module, repo, runtime = work_setup
    binding = seal("marketing_schedule_binding", {"position_id": "marketing-position", "signal_scope": ["culture"], "review_window_hours": 48})
    repo.artifacts[binding.artifact_id] = binding
    runtime.context.update(non_interactive=True, marketing_scheduled_review={"binding_artifact_id": binding.artifact_id, "scheduled_for": "2026-10-02T00:00:00+00:00", "scheduled_task_id": "task-1"})
    await record_indirect(module, runtime)
    read = await module.read_marketing_work_tool.ainvoke({"runtime": runtime})
    assert read["source_mode"] == "stored_evidence_only"
    assert read["source_limitations"] == ["web_search_not_available_in_this_run"]
    assert read["signals"][0]["signal_id"] == "museum"
    signal = read["signals"][0]
    for override in ({"scope": "unbound"}, {"observed_at": "2026-10-03T00:00:00Z", "source_published_at": "2026-10-03T00:00:00Z"}):
        with pytest.raises(ValueError, match="server-owned window and signal scope"):
            await module.record_marketing_signals_tool.ainvoke({"runtime": runtime, "signals": [{**signal, **override}]})


@pytest.mark.asyncio
async def test_after_due_collection_uses_supported_source_time_without_rewriting_observation(work_setup):
    module, repo, runtime = work_setup
    binding = seal("marketing_schedule_binding", {"position_id": "marketing-position", "signal_scope": ["culture"], "review_window_hours": 48})
    repo.artifacts[binding.artifact_id] = binding
    runtime.context.update(non_interactive=True, marketing_scheduled_review={"binding_artifact_id": binding.artifact_id, "scheduled_for": "2026-10-02T00:00:00+00:00", "scheduled_task_id": "task-1"})
    signal = {
        "signal_id": "museum",
        "title": "博物馆入口改造",
        "summary": "新访客因指示牌难读而离开。",
        "source_uri": "https://example.org/museum",
        "observed_at": "2026-10-02T00:05:00Z",
        "source_published_at": "2026-10-01T12:00:00Z",
        "credibility": "high",
        "scope": "culture",
    }
    await module.record_marketing_signals_tool.ainvoke({"runtime": runtime, "signals": [signal]})
    read = await module.read_marketing_work_tool.ainvoke({"runtime": runtime})
    assert read["signals"][0]["observed_at"] == "2026-10-02T00:05:00Z"
    assert read["signals"][0]["source_published_at"] == "2026-10-01T12:00:00Z"
    result = await module.review_marketing_signals_tool.ainvoke({"runtime": runtime, "judgments": [indirect_judgment()]})
    assert result["review"]["topic_proposals"]
    with pytest.raises(ValueError, match="server-owned window"):
        await module.record_marketing_signals_tool.ainvoke({"runtime": runtime, "signals": [{**signal, "signal_id": "undated", "source_published_at": None}]})
    # A prior observation remains storable, but without source time is not a
    # verified recent publication and cannot become an unqualified topic.
    undated = {**signal, "signal_id": "undated", "source_published_at": None, "observed_at": "2026-10-01T23:00:00Z"}
    await module.record_marketing_signals_tool.ainvoke({"runtime": runtime, "signals": [undated]})
    result = await module.review_marketing_signals_tool.ainvoke({"runtime": runtime, "judgments": [indirect_judgment(signal_id="undated")]})
    assert not result["review"]["topic_proposals"]
    assert "source_publication_time_unknown" in result["review"]["limitations"]


def authored_args(runtime, **extra):
    return {
        "runtime": runtime,
        "draft": {"title": "陌生人的三秒", "body": "第一次来到这里，先给人一句清楚的说明。", "call_to_action": "重读你的开场"},
        "review": {"reasoning": "可见动作，有待验证", "strengths": ["具体"], "risks": ["没有效果数据"]},
        **extra,
    }


async def show_review(module, runtime, *, second=False):
    await record_indirect(module, runtime)
    judgments = [indirect_judgment()]
    if second:
        await module.record_marketing_signals_tool.ainvoke(
            {
                "runtime": runtime,
                "signals": [
                    {
                        "signal_id": "library",
                        "title": "图书馆指引",
                        "summary": "读者看不清指示，走错了入口。",
                        "source_uri": "https://example.org/library",
                        "observed_at": "2026-10-01T00:00:00Z",
                        "source_published_at": "2026-10-01T00:00:00Z",
                        "credibility": "high",
                        "scope": "culture",
                    }
                ],
            }
        )
        judgments.append(indirect_judgment(signal_id="library", evidence_quote="读者看不清指示，走错了入口。"))
    runtime.state["messages"].append(AIMessage(content="", tool_calls=[{"id": "review-visible", "name": "review_marketing_signals", "args": {}}]))
    message = await module.review_marketing_signals_tool.ainvoke(
        {"name": "review_marketing_signals", "args": {"runtime": runtime, "window": _window(), "signal_scope": ["culture"], "judgments": judgments}, "id": "review-visible", "type": "tool_call"}
    )
    assert isinstance(message, ToolMessage)
    output = json.loads(message.content)
    receipts = output["topic_proposal_receipts"]
    runtime.state["messages"].extend([message, AIMessage(id="shown-proposals", content="\n".join(f"{i}. **{r['title']}**" for i, r in enumerate(reversed(receipts), 1)))])
    return list(reversed(receipts))


@pytest.mark.asyncio
@pytest.mark.parametrize("approval", ["采用这条，写正文", "用《博物馆入口改造》写正文", "采用第一条，写正文"])
async def test_natural_topic_adoption_resolves_real_shown_receipt(work_setup, approval):
    module, repo, runtime = work_setup
    shown = await show_review(module, runtime)
    runtime.state["messages"].append(HumanMessage(id="user-adopt", content=approval))
    result = await marketing_loop_tool.ainvoke(authored_args(runtime, topic_proposal_artifact_id=shown[0]["artifact_id"]))
    assert result["content_artifact_ids"]
    frame = repo.artifacts[result["context"]["frame_artifact_id"]]
    assert frame.payload["referents"]["approval_user_message_ref"] == "user-adopt"
    assert frame.payload["referents"]["proposal_display_message_ref"] == "shown-proposals"
    assert shown[0]["artifact_id"] in {p.artifact_id for p in frame.parents}


@pytest.mark.asyncio
async def test_natural_ordinal_uses_display_order_and_rejects_different_model_id(work_setup):
    module, repo, runtime = work_setup
    shown = await show_review(module, runtime, second=True)
    runtime.state["messages"].append(HumanMessage(content="采用第二条，写正文"))
    with pytest.raises(ValueError, match="approval"):
        await marketing_loop_tool.ainvoke(authored_args(runtime, topic_proposal_artifact_id=shown[0]["artifact_id"]))
    result = await marketing_loop_tool.ainvoke(authored_args(runtime, topic_proposal_artifact_id=shown[1]["artifact_id"]))
    assert result["context"]["topic_proposal_artifact_id"] == shown[1]["artifact_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("approval", ["不采用这条，写正文", "如果可行就采用这条，写正文", "他说“采用这条，写正文”", "先查一下天气", "采用这条，先别写正文"])
async def test_natural_adoption_rejects_nonapproval_latest_messages(work_setup, approval):
    module, repo, runtime = work_setup
    shown = await show_review(module, runtime)
    runtime.state["messages"].append(HumanMessage(content=approval))
    before = set(repo.artifacts)
    with pytest.raises(ValueError, match="approval"):
        await marketing_loop_tool.ainvoke(authored_args(runtime, topic_proposal_artifact_id=shown[0]["artifact_id"]))
    assert set(repo.artifacts) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["ambiguous", "missing_display", "failed_tool", "forged_hash", "missing_origin", "foreign_scope"])
async def test_natural_adoption_requires_unambiguous_successful_real_display(work_setup, mode):
    module, repo, runtime = work_setup
    shown = await show_review(module, runtime, second=mode == "ambiguous")
    if mode == "missing_display":
        runtime.state["messages"][-1] = AIMessage(content="我已经完成研究。")
    elif mode == "failed_tool":
        runtime.state["messages"][-2] = runtime.state["messages"][-2].model_copy(update={"status": "error"})
    elif mode == "forged_hash":
        message = runtime.state["messages"][-2]
        payload = json.loads(message.content)
        payload["topic_proposal_receipts"][0]["content_sha256"] = "0" * 64
        runtime.state["messages"][-2] = message.model_copy(update={"content": json.dumps(payload)})
    elif mode == "missing_origin":
        runtime.state["messages"].pop(-3)
    elif mode == "foreign_scope":
        runtime.context["marketing_position_id"] = "other-position"
    runtime.state["messages"].append(HumanMessage(content="采用这条，写正文"))
    with pytest.raises(ValueError, match="approval"):
        await marketing_loop_tool.ainvoke(authored_args(runtime, topic_proposal_artifact_id=shown[0]["artifact_id"]))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "user_request",
    [
        "先查资料",
        "不要写正文",
        "如果资料充分再写正文",
        "他说“请写正文”",
        "写正文了吗？",
        "生成式 AI 是什么？",
        "写正文，但先别生成。",
        "请写正文，但先别动手。",
        "请写正文，但不要生成任何内容给我。",
        "请写正文，等我确认后再动手。",
        "请写正文，语气轻松但先别动手。",
        "请写正文，但是",
    ],
)
@pytest.mark.parametrize("implicit_scope", [False, True])
async def test_standalone_formal_delivery_requires_latest_real_create_request(work_setup, user_request, implicit_scope):
    module, repo, runtime = work_setup
    runtime.state["messages"].append(HumanMessage(content=user_request))
    before = set(repo.artifacts)
    before_scope = (set(repo.projects), set(repo.accounts))
    # Invalid CREATE must fail before resolving or persisting any scope.
    if implicit_scope:
        runtime.context.pop("incubation_project_id", None)
        runtime.context.pop("incubation_logical_account_id", None)
    with pytest.raises(ValueError, match="create request"):
        await marketing_loop_tool.ainvoke(authored_args(runtime))
    assert set(repo.artifacts) == before
    assert (repo.projects, repo.accounts) == before_scope


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "user_request",
    [
        "帮我写一稿",
        "请写正文",
        "能帮我写一稿吗",
        "能帮我写一稿吗？",
        "请写一篇关于生成式 AI 的短文",
        "写一稿，包含原话“先别生成”。",
        "请写正文，引用“如果明天下雨就取消”。",
        "写正文，但不要写成广告。",
        "请写一篇关于留住新访客的短文，语气轻松，300字左右。",
        "请写正文，主题是“等待确认”，引用“不要生成任何内容给我”。",
        "帮我写一稿，可以吗？",
    ],
)
async def test_clear_creation_requests_do_not_require_another_confirmation(work_setup, user_request):
    module, repo, runtime = work_setup
    runtime.state["messages"].append(HumanMessage(id="explicit-create", content=user_request))
    result = await marketing_loop_tool.ainvoke(authored_args(runtime))
    kinds = {repo.artifacts[i].artifact_type for i in result["content_artifact_ids"]}
    assert {"topic_brief", "message_plan", "draft_version"} <= kinds
    frame = repo.artifacts[result["context"]["frame_artifact_id"]]
    assert frame.payload["referents"]["create_user_message_ref"] == "explicit-create"


async def delivered_work(runtime):
    runtime.state["messages"].append(AIMessage(content="", tool_calls=[{"id": "delivered", "name": "run_marketing_loop", "args": {}}]))
    message = await marketing_loop_tool.ainvoke({"name": "run_marketing_loop", "args": authored_args(runtime), "id": "delivered", "type": "tool_call"})
    result = json.loads(message.content)
    runtime.state["messages"].extend([message, AIMessage(content=f"{result['draft']['title']}\n{result['draft']['body']}")])
    return result


@pytest.mark.asyncio
async def test_native_feedback_records_latest_user_words_without_new_draft(work_setup):
    module, repo, runtime = work_setup
    loop_module = import_module("deerflow.tools.builtins.marketing_loop_tool")
    delivered = await delivered_work(runtime)
    runtime.state["messages"].append(HumanMessage(id="feedback-user", content="  这版开头太慢，保留最后一句。\n"))
    before = set(repo.artifacts)
    result = await loop_module.record_marketing_feedback_tool.ainvoke({"runtime": runtime, "authored_work_artifact_id": delivered["authored_work_artifact_id"]})
    added = [repo.artifacts[i] for i in set(repo.artifacts) - before]
    assert [a.artifact_type for a in added] == ["marketing_feedback"]
    feedback = repo.artifacts[result["artifact_id"]]
    assert feedback.payload["source_user_text"] == "  这版开头太慢，保留最后一句。\n"
    assert feedback.payload["run_id"] == delivered["run_id"]
    assert feedback.payload["feedback_kind"] == "user_observation"
    assert "qualitative_review" not in feedback.payload
    assert {delivered["authored_work_artifact_id"], delivered["context"]["frame_artifact_id"], *delivered["context"]["subject_artifact_ids"]}.issubset({p.artifact_id for p in feedback.parents})
    assert "feedback" not in loop_module.record_marketing_feedback_tool.tool_call_schema.model_json_schema()["properties"]
    replay = await loop_module.record_marketing_feedback_tool.ainvoke({"runtime": runtime, "authored_work_artifact_id": delivered["authored_work_artifact_id"]})
    assert replay["artifact_id"] == result["artifact_id"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["unrelated", "not_delivered", "background", "foreign_work"])
async def test_native_feedback_requires_real_delivered_work_and_current_user(work_setup, mode):
    module, repo, runtime = work_setup
    loop_module = import_module("deerflow.tools.builtins.marketing_loop_tool")
    delivered = await delivered_work(runtime)
    if mode == "not_delivered":
        runtime.state["messages"].pop(-2)
    if mode == "background":
        runtime.context["non_interactive"] = True
    if mode == "foreign_work":
        runtime.context["marketing_position_id"] = "other-position"
    runtime.state["messages"].append(HumanMessage(content="今天什么天气？" if mode == "unrelated" else "这版开头很好，保留。"))
    before = set(repo.artifacts)
    with pytest.raises(ValueError):
        await loop_module.record_marketing_feedback_tool.ainvoke({"runtime": runtime, "authored_work_artifact_id": delivered["authored_work_artifact_id"]})
    assert set(repo.artifacts) == before


def test_native_feedback_is_registered_without_model_supplied_feedback_text():
    from deerflow.tools.tools import BUILTIN_TOOLS

    feedback = next(t for t in BUILTIN_TOOLS if t.name == "record_marketing_feedback")
    assert set(feedback.tool_call_schema.model_json_schema()["properties"]) == {"authored_work_artifact_id"}
