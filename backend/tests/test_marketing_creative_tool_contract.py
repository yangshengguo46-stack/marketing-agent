"""Native creative receipts must identify source artifacts and exact edit cores."""

import json

import pytest

from tests.test_lead_marketing_position_behavior import work_setup as work_setup


async def _explore(module, runtime):
    return await module.explore_marketing_creative_tool.ainvoke(
        {
            "runtime": runtime,
            "routes": [{"route_id": "door", "question": "如何补充来访者需要的语境？"}],
            "candidates": [
                {"candidate_id": "c1", "route_id": "door", "title": "三秒", "sample": "门口的人停了三秒。", "rationale": "一个具体动作。", "core": "陌生人需要语境"},
                {"candidate_id": "c2", "route_id": "door", "title": "一句话", "sample": "先用一句话说明这里在做什么。", "rationale": "一个具体建议。", "core": "说明来访者能得到什么"},
            ],
            "budget": 2,
        }
    )


def _edit(runtime, artifact_id, *, source_candidate_id="c1", core="陌生人需要语境"):
    return {
        "runtime": runtime,
        "candidate_artifact_id": artifact_id,
        "instruction": {"source_candidate_id": source_candidate_id, "preserve_core": "陌生人需要语境", "defect_to_fix": "缺少说明", "requested_change": "补一句具体说明"},
        "core_preserved": core,
        "revised_sample": "门口的人停了三秒。先用一句话说明这里能帮他做什么。",
        "change_log": ["补充具体说明"],
    }


@pytest.mark.asyncio
async def test_exploration_receipt_maps_source_artifacts_to_candidate_ids_and_exact_cores(work_setup):
    module, repository, runtime = work_setup
    result = await _explore(module, runtime)
    refs = result["candidate_refs"]
    assert [(ref["candidate_id"], ref["core"]) for ref in refs] == [("c1", "陌生人需要语境"), ("c2", "说明来访者能得到什么")]
    for ref in refs:
        artifact = repository.artifacts[ref["candidate_artifact_id"]]
        assert artifact.artifact_type == "creative_candidate"
        assert artifact.payload["candidate"]["candidate_id"] == ref["candidate_id"]
        assert artifact.payload["candidate"]["core"] == ref["core"]
        assert ref["candidate_artifact_id"] != ref["candidate_id"]
    ref = refs[0]
    developed = await module.develop_marketing_creative_tool.ainvoke(_edit(runtime, ref["candidate_artifact_id"], source_candidate_id=ref["candidate_id"], core=ref["core"]))
    assert developed["payload"]["developed_work"]["source_candidate_id"] == "c1"
    assert developed["payload"]["developed_work"]["core_preserved"] == "陌生人需要语境"
    assert ref["candidate_artifact_id"] in {parent["artifact_id"] for parent in developed["parents"]}


@pytest.mark.asyncio
async def test_cold_read_receipt_keeps_source_reference_distinct_from_new_artifact(work_setup, monkeypatch):
    module, repository, runtime = work_setup
    result = await _explore(module, runtime)
    source_id = result["candidate_artifact_ids"][0]
    inputs = []

    class Reader:
        def with_structured_output(self, schema):
            return self

        async def ainvoke(self, messages):
            inputs.append(json.loads(messages[1].content))
            return module.ColdRead(candidate_id="c1", understood_meaning="来访者需要知道这里能做什么。")

    monkeypatch.setattr(module, "create_content_intelligence_model", lambda config: Reader())
    cold = await module.cold_read_marketing_candidate_tool.ainvoke({"runtime": runtime, "candidate_artifact_id": source_id})
    assert cold["candidate_ref"] == {"candidate_artifact_id": source_id, "candidate_id": "c1", "core": "陌生人需要语境"}
    assert cold["artifact_id"] != source_id
    assert repository.artifacts[cold["artifact_id"]].artifact_type == "creative_cold_read"
    assert inputs == [{"candidate_id": "c1", "title": "三秒", "sample": "门口的人停了三秒。"}]


@pytest.mark.asyncio
async def test_invented_edit_artifact_error_points_to_existing_candidate_receipts(work_setup):
    module, repository, runtime = work_setup
    await _explore(module, runtime)
    before = set(repository.artifacts)
    with pytest.raises(ValueError) as error:
        await module.develop_marketing_creative_tool.ainvoke(_edit(runtime, "artifact-developed-first-sample-v1"))
    assert "candidate_refs" in str(error.value)
    assert "candidate_artifact_id" in str(error.value)
    assert set(repository.artifacts) == before


@pytest.mark.asyncio
async def test_changed_edit_core_can_recover_from_the_exact_stored_candidate(work_setup):
    module, repository, runtime = work_setup
    result = await _explore(module, runtime)
    source_id = result["candidate_artifact_ids"][0]
    before = set(repository.artifacts)
    with pytest.raises(ValueError) as error:
        await module.develop_marketing_creative_tool.ainvoke(_edit(runtime, source_id, core="陌生人需要语境；结尾也必须克制"))
    message = str(error.value)
    assert "read_marketing_work" in message
    assert "instruction.preserve_core" in message and "core_preserved" in message
    assert set(repository.artifacts) == before
    read = await module.read_marketing_work_tool.ainvoke({"runtime": runtime, "artifact_ids": [source_id]})
    original = read["artifacts"][0]["payload"]["candidate"]
    assert original["core"] == "陌生人需要语境"
    developed = await module.develop_marketing_creative_tool.ainvoke(_edit(runtime, source_id, source_candidate_id=original["candidate_id"], core=original["core"]))
    assert developed["payload"]["developed_work"]["core_preserved"] == "陌生人需要语境"


@pytest.mark.asyncio
async def test_comparison_rejects_artifact_id_selection_and_identifies_candidate_id_source(work_setup):
    module, repository, runtime = work_setup
    result = await _explore(module, runtime)
    source_id = result["candidate_artifact_ids"][0]
    kwargs = {"runtime": runtime, "candidate_artifact_ids": result["candidate_artifact_ids"], "professional_notes": "具体动作更容易理解。", "selected_candidate_id": source_id, "selection_reason": "保留具体动作。"}
    before = set(repository.artifacts)
    with pytest.raises(ValueError) as error:
        await module.compare_marketing_creative_tool.ainvoke(kwargs)
    assert "candidate_refs" in str(error.value) and "selected_candidate_id" in str(error.value)
    assert set(repository.artifacts) == before
    selected = await module.compare_marketing_creative_tool.ainvoke(kwargs | {"selected_candidate_id": "c1"})
    assert selected["payload"]["comparison"]["selected_candidate_id"] == "c1"


@pytest.mark.asyncio
async def test_edit_rejects_instruction_artifact_id_and_identifies_candidate_id_source(work_setup):
    module, repository, runtime = work_setup
    result = await _explore(module, runtime)
    source_id = result["candidate_artifact_ids"][0]
    before = set(repository.artifacts)
    with pytest.raises(ValueError) as error:
        await module.develop_marketing_creative_tool.ainvoke(_edit(runtime, source_id, source_candidate_id=source_id))
    assert "instruction.source_candidate_id" in str(error.value)
    assert "candidate_refs" in str(error.value)
    assert set(repository.artifacts) == before
