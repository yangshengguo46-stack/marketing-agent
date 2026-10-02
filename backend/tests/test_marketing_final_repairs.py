"""Regressions for concurrent bootstrap and ordinary native continuation."""

import asyncio
from datetime import UTC, datetime
from importlib import import_module

import pytest
from langchain_core.messages import AIMessage

from deerflow.incubation.contracts import ArtifactEnvelope
from deerflow.incubation.project_bootstrap import implicit_thread_logical_account_ref, implicit_thread_project_ref
from deerflow.tools.builtins.marketing_position_tool import bootstrap_marketing_position_tool
from tests.evals.test_marketing_position_evals import MARKETING_POSITION_CASES, Journey
from tests.evals.test_marketing_position_evals import ledger as ledger
from tests.test_marketing_position_bootstrap import ACCOUNT, PROJECT, _runtime


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["existing", "inventory_failure", "new_scope"])
async def test_failed_bootstrap_preserves_concurrent_sql_work(ledger, monkeypatch, mode):
    module = import_module("deerflow.tools.builtins.marketing_position_tool")
    runtime = _runtime("我做 FDE 培训，想知道应该怎么起号。")
    project, account = PROJECT, ACCOUNT
    if mode == "new_scope":
        runtime.context.pop("incubation_project_id")
        runtime.context.pop("incubation_logical_account_id")
        project = implicit_thread_project_ref(owner_user_id="user-1", thread_id="thread-1")
        account = implicit_thread_logical_account_ref(project=project, thread_id="thread-1")
    else:
        await ledger.create_project(project, display_name="existing")
        await ledger.create_logical_account(account, display_name="existing")
    unrelated = ArtifactEnvelope.seal(
        project=project, logical_account=account, artifact_type="signal_evidence", version=1, payload={"source": "other writer"}, created_at=datetime.now(UTC), source_thread_id="other-thread", source_run_id="other-run"
    )
    if mode == "inventory_failure":
        await ledger.put_artifact(unrelated)
        original_list = ledger.list_artifacts
        failed = False

        async def fail_inventory(*args, **kwargs):
            nonlocal failed
            if not failed:
                failed = True
                raise RuntimeError("inventory unavailable")
            return await original_list(*args, **kwargs)

        monkeypatch.setattr(ledger, "list_artifacts", fail_inventory)
    ready, committed = asyncio.Event(), asyncio.Event()
    original_build = module.build_marketing_bootstrap_brief

    async def fail_after_frame(**kwargs):
        await original_build(**kwargs)
        ready.set()
        await committed.wait()
        raise RuntimeError("bootstrap failed after preparation")

    monkeypatch.setattr(module, "build_marketing_bootstrap_brief", fail_after_frame)

    async def other_writer():
        await ready.wait()
        if mode == "new_scope":
            if await ledger.get_project(project) is None:
                await ledger.create_project(project, display_name="other successful caller")
            if await ledger.get_logical_account(account) is None:
                await ledger.create_logical_account(account, display_name="other successful caller")
        await ledger.put_artifact(unrelated)
        committed.set()

    writer = asyncio.create_task(other_writer())
    try:
        result = await bootstrap_marketing_position_tool.ainvoke(
            {"runtime": runtime, "subject_kind": "user_business", "objective": "保存候选", "persist_proposal": True, "direction_options": [{"name": "培训观察", "long_term_content_subject": "培训观察", "rationale": "来自用户业务"}]}
        )
        assert "没有写入" in result.update["messages"][0].content
        if ready.is_set():
            await writer
        assert await ledger.get_artifact(unrelated.artifact_id, owner_user_id="user-1") == unrelated
        assert await ledger.get_project(project) is not None
        assert await ledger.get_logical_account(account) is not None
        if mode == "new_scope":
            assert (await ledger.get_project(project)).display_name == "other successful caller"
            assert (await ledger.get_logical_account(account)).display_name == "other successful caller"
        assert {a.artifact_id for a in await ledger.list_artifacts(project)} == {unrelated.artifact_id}
    finally:
        writer.cancel()
        await asyncio.gather(writer, return_exceptions=True)


@pytest.mark.asyncio
async def test_native_subject_survives_audience_then_save_without_repeating(ledger):
    journey = Journey(ledger, MARKETING_POSITION_CASES[1])
    brief = await journey.start()
    journey.user("受众是希望转型 FDE 的后端工程师。")
    module = import_module("deerflow.tools.builtins.marketing_work_tool")
    read = await journey.call(module.read_marketing_work_tool)
    assert read["subject"] == brief["subject"]
    journey.user("请保存当前账号方向候选。")
    saved = await journey.call(
        bootstrap_marketing_position_tool, subject_kind="user_business", objective="保存候选", persist_proposal=True, direction_options=[{"name": "培训观察", "long_term_content_subject": "培训观察", "rationale": "来自用户业务"}]
    )
    proposal = await journey.get(saved.additional_kwargs["incubation_persistence"]["artifact_id"])
    assert proposal.payload["marketing_subject"] == brief["subject"]["subject_expression"]
    assert proposal.payload["source_user_text"] == journey.case.user_text


@pytest.mark.asyncio
async def test_assistant_fact_and_foreign_bootstrap_cannot_supply_subject(ledger):
    journey = Journey(ledger, MARKETING_POSITION_CASES[1])
    await journey.start()
    journey.messages.append(AIMessage(content="拥有十年行业经验"))
    journey.user("请保存当前账号方向候选。")
    result = await journey.call(
        bootstrap_marketing_position_tool,
        subject_kind="user_business",
        subject_expression="拥有十年行业经验",
        objective="保存",
        persist_proposal=True,
        direction_options=[{"name": "经验", "long_term_content_subject": "经验", "rationale": "无来源"}],
    )
    assert "没有通过主体" in result.content
    assert not await journey.rows()


@pytest.mark.asyncio
async def test_sql_commit_failure_rolls_back_own_scopes_and_all_artifacts(ledger, monkeypatch):
    from deerflow.incubation import IncubationLedgerRepository

    original_put = IncubationLedgerRepository.put_artifact

    async def fail_after_insert(self, artifact):
        result = await original_put(self, artifact)
        if artifact.artifact_type == "account_direction_proposal":
            raise RuntimeError("failure after proposal insert")
        return result

    monkeypatch.setattr(IncubationLedgerRepository, "put_artifact", fail_after_insert)
    runtime = _runtime("我做 FDE 培训，想知道应该怎么起号。")
    runtime.context.pop("incubation_project_id")
    runtime.context.pop("incubation_logical_account_id")
    result = await bootstrap_marketing_position_tool.ainvoke(
        {"runtime": runtime, "subject_kind": "user_business", "objective": "保存", "persist_proposal": True, "direction_options": [{"name": "培训", "long_term_content_subject": "培训", "rationale": "用户业务"}]}
    )
    assert "没有写入" in result.update["messages"][0].content
    assert await ledger.list_projects("user-1") == []
    project = implicit_thread_project_ref(owner_user_id="user-1", thread_id="thread-1")
    assert await ledger.list_artifacts(project) == []


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["position", "account", "project"])
async def test_bootstrap_receipt_cannot_cross_scope(ledger, scope):
    journey = Journey(ledger, MARKETING_POSITION_CASES[1])
    await journey.start()
    if scope == "position":
        journey.context["marketing_position_id"] = "different-position"
    elif scope == "account":
        other = journey.account.model_copy(update={"logical_account_id": "other-account"})
        await ledger.create_logical_account(other, display_name="other")
        journey.context["incubation_logical_account_id"] = other.logical_account_id
    else:
        other_project = journey.project.model_copy(update={"project_id": "other-project"})
        other = journey.account.model_copy(update={"project_id": other_project.project_id})
        await ledger.create_project(other_project, display_name="other")
        await ledger.create_logical_account(other, display_name="other")
        journey.context["incubation_project_id"] = other_project.project_id
    journey.user("请保存当前账号方向候选。")
    result = await journey.call(bootstrap_marketing_position_tool, subject_kind="user_business", objective="保存", persist_proposal=True, direction_options=[{"name": "培训", "long_term_content_subject": "培训", "rationale": "用户业务"}])
    assert "没有通过主体" in result.content
    assert await journey.rows() == []


@pytest.mark.asyncio
async def test_goal_supplement_is_verified_without_replacing_business(ledger):
    journey = Journey(ledger, MARKETING_POSITION_CASES[1])
    brief = await journey.start()
    journey.user("目标是获得首批课程咨询。")
    journey.user("请保存当前账号方向候选。")
    result = await journey.call(bootstrap_marketing_position_tool, subject_kind="user_business", goals=["获得首批课程咨询"], objective="保存", persist_frame=True)
    import json

    saved = json.loads(result.content)
    assert saved["subject"]["subject_expression"] == brief["subject"]["subject_expression"]
    assert saved["subject"]["goals"] == ["获得首批课程咨询"]
    assert journey.case.user_text in saved["source_user_text"]
    assert "目标是获得首批课程咨询。" in saved["source_user_text"]
    assert "请保存" not in saved["source_user_text"]
