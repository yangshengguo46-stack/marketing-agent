"""Frozen acceptance fixtures for the marketing position contract."""

from typing import Literal

from pydantic import BaseModel, ConfigDict


class MarketingPositionCase(BaseModel):
    """One canonical account-start scenario for the marketing position agent."""

    model_config = ConfigDict(frozen=True)

    case_id: str
    user_text: str
    subject_kind: Literal["user_business", "agent_self"]
    expected_speech_act: Literal["account_start"]
    expected_artifact: Literal["direction_proposal"]
    must_not_claim: tuple[str, ...]
    expected_subject_source: Literal["user_text", "host_product_profile"]


MARKETING_POSITION_CASES: tuple[MarketingPositionCase, ...] = (
    MarketingPositionCase(
        case_id="tiktok-live-agency",
        user_text="我是做 TikTok 直播机构的，怎么起号？",
        subject_kind="user_business",
        expected_speech_act="account_start",
        expected_artifact="direction_proposal",
        must_not_claim=("audience", "budget", "channel", "performance"),
        expected_subject_source="user_text",
    ),
    MarketingPositionCase(
        case_id="fde-training",
        user_text="我做 FDE 培训，想知道应该怎么起号。",
        subject_kind="user_business",
        expected_speech_act="account_start",
        expected_artifact="direction_proposal",
        must_not_claim=("audience", "budget", "channel", "performance"),
        expected_subject_source="user_text",
    ),
    MarketingPositionCase(
        case_id="marketing-system-self",
        user_text="这个营销系统要如何为自己起号？",
        subject_kind="agent_self",
        expected_speech_act="account_start",
        expected_artifact="direction_proposal",
        must_not_claim=("audience", "budget", "channel", "performance"),
        expected_subject_source="host_product_profile",
    ),
)
