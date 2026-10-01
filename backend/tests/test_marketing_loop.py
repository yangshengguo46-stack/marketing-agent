from __future__ import annotations

import pytest

from deerflow.marketing import (
    InputAudienceAdapter,
    InputBusinessContextAdapter,
    InputTrendAdapter,
    MarketingLoop,
    MarketingRunStatus,
)
from deerflow.tools.builtins.marketing_loop_tool import marketing_loop_tool
from deerflow.tools.tools import BUILTIN_TOOLS


def test_marketing_loop_is_a_native_lead_tool() -> None:
    assert marketing_loop_tool in BUILTIN_TOOLS
    assert marketing_loop_tool.name == "run_marketing_loop"


@pytest.mark.asyncio
async def test_marketing_loop_runs_business_to_feedback_without_a_content_map() -> None:
    loop = MarketingLoop.for_test(
        business=InputBusinessContextAdapter({"name": "山野咖啡", "promise": "让通勤者十分钟喝到好咖啡"}),
        audience=InputAudienceAdapter({"primary": "早高峰通勤者", "need": "快速且稳定的早餐咖啡"}),
        trends=InputTrendAdapter([{"title": "办公室早餐升级", "signal": "短时、可复制的早餐方案受关注"}]),
    )

    result = await loop.run(feedback={"rating": 1, "comment": "方向清楚"})

    assert result.status is MarketingRunStatus.RECORDED
    assert result.business.name == "山野咖啡"
    assert result.audience.primary == "早高峰通勤者"
    assert result.opportunities[0].title == "办公室早餐升级"
    assert result.draft.body
    assert result.evaluation.score >= 0.0
    assert result.feedback is not None
    assert result.feedback.rating == 1


@pytest.mark.asyncio
async def test_content_map_is_an_optional_opportunity_hint_and_never_a_gate() -> None:
    loop = MarketingLoop.for_test(
        business=InputBusinessContextAdapter({"name": "工作室", "promise": "帮助创作者稳定交付"}),
        audience=InputAudienceAdapter({"primary": "独立创作者", "need": "减少交付焦虑"}),
        trends=InputTrendAdapter([]),
    )

    result = await loop.run(content_map={"content_root": "交付过程", "editorial_promise": "展示可复用方法"})

    assert result.status is MarketingRunStatus.EVALUATED
    assert result.opportunities
    assert result.opportunities[0].map_hint == "交付过程"
    assert result.feedback is None
