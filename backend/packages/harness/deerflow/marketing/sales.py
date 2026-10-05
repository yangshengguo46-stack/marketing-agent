"""Deterministic, read-only qualification for a marketing sales handoff."""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from deerflow.marketing.loop import SalesHandoff


class SalesQualificationStatus(StrEnum):
    QUALIFIED = "qualified"
    NEEDS_CONTEXT = "needs_context"
    NOT_A_FIT = "not_a_fit"
    PAUSED = "paused"


class SalesQualificationInput(BaseModel):
    """Explicit facts collected by a sales owner; no free-text inference."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    need_confirmed: bool | None = None
    permission_to_explain: bool | None = None
    fit_confirmed: bool | None = None
    timing: str | None = None
    stop_requested: bool = False

    @field_validator("timing")
    @classmethod
    def normalize_timing(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        return value or None


class SalesContinuation(BaseModel):
    """The next bounded sales action derived from explicit qualification facts."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    status: SalesQualificationStatus
    source_opportunity_title: str = Field(min_length=1)
    audience: str = Field(min_length=1)
    need: str = Field(min_length=1)
    offer: str | None = None
    next_step: Literal["present_offer", "ask_question", "stop"]
    next_question: str | None = None
    missing_fields: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()


def _question_for(handoff: SalesHandoff, field: str) -> str:
    questions = handoff.qualification_questions
    if field == "need_confirmed":
        return questions[0] if questions else f"你现在是否正在解决“{handoff.need}”？"
    if field == "permission_to_explain":
        return f"你愿意先了解一下“{handoff.offer}”吗？"
    if field == "fit_confirmed":
        return questions[1] if len(questions) > 1 else f"如果有合适方案，你希望在什么场景使用{handoff.offer}？"
    return f"你希望在什么时候解决“{handoff.need}”？"


def _base(handoff: SalesHandoff, **values: object) -> SalesContinuation:
    return SalesContinuation(
        source_opportunity_title=handoff.source_opportunity_title,
        audience=handoff.audience,
        need=handoff.need,
        **values,
    )


def qualify_sales_handoff(handoff: SalesHandoff, facts: SalesQualificationInput) -> SalesContinuation:
    """Turn explicit sales facts into one safe next step.

    The function never interprets a free-form message, creates a lead, sends a
    message, or claims conversion. A sales owner must provide the boolean facts
    and timing explicitly before the offer can be presented.
    """

    if facts.stop_requested or facts.permission_to_explain is False:
        evidence = ("stop_requested",) if facts.stop_requested else ("permission_denied",)
        return _base(handoff, status=SalesQualificationStatus.PAUSED, next_step="stop", evidence=evidence)
    if facts.need_confirmed is False or facts.fit_confirmed is False:
        evidence = tuple(field for field, value in (("need_denied", facts.need_confirmed), ("fit_denied", facts.fit_confirmed)) if value is False)
        return _base(handoff, status=SalesQualificationStatus.NOT_A_FIT, next_step="stop", evidence=evidence)
    if handoff.status != "ready":
        return _base(
            handoff,
            status=SalesQualificationStatus.NEEDS_CONTEXT,
            next_step="ask_question",
            next_question="先补充明确的 Offer，再进入销售资格判断。",
            missing_fields=("offer",),
        )

    required = (
        ("need_confirmed", facts.need_confirmed),
        ("permission_to_explain", facts.permission_to_explain),
        ("fit_confirmed", facts.fit_confirmed),
        ("timing", facts.timing),
    )
    missing = tuple(field for field, value in required if value is None or value == "")
    if missing:
        return _base(
            handoff,
            status=SalesQualificationStatus.NEEDS_CONTEXT,
            next_step="ask_question",
            next_question=_question_for(handoff, missing[0]),
            missing_fields=missing,
        )

    evidence = tuple(field for field, _value in required)
    return _base(
        handoff,
        status=SalesQualificationStatus.QUALIFIED,
        offer=handoff.offer,
        next_step="present_offer",
        evidence=evidence,
    )


__all__ = ["SalesContinuation", "SalesQualificationInput", "SalesQualificationStatus", "qualify_sales_handoff"]
