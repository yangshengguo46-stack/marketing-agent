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


@pytest.mark.asyncio
async def test_marketing_loop_ranks_opportunities_and_builds_sales_handoff() -> None:
    loop = MarketingLoop.for_test(
        business=InputBusinessContextAdapter(
            {
                "name": "山野咖啡",
                "promise": "让通勤者十分钟喝到好咖啡",
                "offer": "工作日早餐咖啡订阅",
            }
        ),
        audience=InputAudienceAdapter(
            {
                "primary": "早高峰通勤者",
                "need": "快速且稳定的早餐咖啡",
                "situation": "赶地铁时没有时间排队",
            }
        ),
        trends=InputTrendAdapter(
            [
                {"title": "泛生活方式", "signal": "大家讨论周末慢生活"},
                {"title": "通勤早餐", "signal": "早高峰通勤者寻找快速且稳定的早餐咖啡"},
            ]
        ),
    )

    result = await loop.run()

    assert result.opportunities[0].title == "通勤早餐"
    assert result.opportunities[0].fit_score > result.opportunities[1].fit_score
    assert result.opportunities[0].next_step == "draft"
    assert result.sales_handoff is not None
    assert result.sales_handoff.status == "ready"
    assert result.sales_handoff.offer == "工作日早餐咖啡订阅"
    assert result.sales_handoff.source_opportunity_title == "通勤早餐"
    assert result.sales_handoff.qualification_questions
