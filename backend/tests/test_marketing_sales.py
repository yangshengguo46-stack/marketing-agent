from __future__ import annotations

from deerflow.marketing.loop import SalesHandoff
from deerflow.marketing.sales import (
    SalesQualificationInput,
    SalesQualificationStatus,
    qualify_sales_handoff,
)


def ready_handoff() -> SalesHandoff:
    return SalesHandoff(
        status="ready",
        source_opportunity_title="通勤早餐",
        audience="早高峰通勤者",
        need="快速且稳定的早餐咖啡",
        offer="工作日早餐咖啡订阅",
        trigger="用户回复了通勤早餐",
        recommended_follow_up="先确认需求，再介绍订阅",
        qualification_questions=("你现在是否正在解决这个问题？",),
    )


def test_qualification_requires_explicit_need_and_permission() -> None:
    result = qualify_sales_handoff(
        ready_handoff(),
        SalesQualificationInput(
            need_confirmed=True,
            permission_to_explain=True,
            fit_confirmed=True,
            timing="本周",
        ),
    )

    assert result.status is SalesQualificationStatus.QUALIFIED
    assert result.next_step == "present_offer"
    assert result.offer == "工作日早餐咖啡订阅"
    assert result.evidence == ("need_confirmed", "permission_to_explain", "fit_confirmed", "timing")


def test_missing_context_returns_one_bounded_next_question() -> None:
    result = qualify_sales_handoff(
        ready_handoff(),
        SalesQualificationInput(need_confirmed=True),
    )

    assert result.status is SalesQualificationStatus.NEEDS_CONTEXT
    assert result.next_step == "ask_question"
    assert result.next_question == "你愿意先了解一下“工作日早餐咖啡订阅”吗？"
    assert "permission_to_explain" in result.missing_fields


def test_stop_signal_pauses_follow_up_without_offer() -> None:
    result = qualify_sales_handoff(
        ready_handoff(),
        SalesQualificationInput(stop_requested=True),
    )

    assert result.status is SalesQualificationStatus.PAUSED
    assert result.next_step == "stop"
    assert result.offer is None
