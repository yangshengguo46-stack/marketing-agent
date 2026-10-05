import pytest

from deerflow.incubation.contracts import LogicalAccountRef
from tests.test_lead_marketing_position_behavior import indirect_judgment, record_indirect, seal
from tests.test_lead_marketing_position_behavior import work_setup as _work_setup
from tests.test_marketing_signal_review import _window

work_setup = _work_setup


@pytest.mark.asyncio
async def test_exact_signal_scope_receipt_recovers_review_without_prefix_matching(work_setup):
    module, repo, runtime = work_setup
    recorded = await record_indirect(module, runtime)
    assert recorded["recorded_signals"] == [{"artifact_id": recorded["artifact_ids"][0], "signal_id": "museum", "scope": "culture"}]
    assert recorded["review_signal_scope"] == ["culture"]

    wrong = {"runtime": runtime, "window": _window(), "signal_scope": ["culture.museum"]}
    read = await module.read_marketing_work_tool.ainvoke(wrong)
    assert read["signals"] == []
    assert read["available_signal_scopes"] == ["culture"]
    with pytest.raises(ValueError, match="culture"):
        await module.review_marketing_signals_tool.ainvoke({**wrong, "judgments": [indirect_judgment()]})
    assert not any(a.artifact_type == "signal_review_refinement" for a in repo.artifacts.values())

    recovered = await module.review_marketing_signals_tool.ainvoke({**wrong, "signal_scope": recorded["review_signal_scope"], "judgments": [indirect_judgment()]})
    assert recovered["review"]["signals"][0]["signal_id"] == "museum"


@pytest.mark.asyncio
async def test_scope_recovery_inventory_excludes_other_accounts_and_expired_evidence(work_setup):
    module, repo, runtime = work_setup
    recorded = await record_indirect(module, runtime)
    original = repo.artifacts[recorded["artifact_ids"][0]]
    foreign_account = LogicalAccountRef(owner_user_id=original.project.owner_user_id, project_id=original.project.project_id, logical_account_id="other-account")
    foreign = seal("signal_evidence", {**original.payload, "signal_id": "foreign", "scope": "private-other-account"}, account=foreign_account)
    expired = seal("signal_evidence", {**original.payload, "signal_id": "expired", "scope": "expired", "source_published_at": "2026-09-01T00:00:00Z"})
    repo.artifacts.update({foreign.artifact_id: foreign, expired.artifact_id: expired})
    read = await module.read_marketing_work_tool.ainvoke({"runtime": runtime, "window": _window()})
    assert read["available_signal_scopes"] == ["culture"]
    assert read["signals"] == []
