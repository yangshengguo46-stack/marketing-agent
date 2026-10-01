import pytest

from tests.fixtures.marketing_position_cases import MARKETING_POSITION_CASES


@pytest.mark.parametrize("case", MARKETING_POSITION_CASES, ids=lambda case: case.case_id)
def test_acceptance_cases_declare_distinct_subject_and_work_semantics(case):
    assert case.expected_speech_act == "account_start"
    assert case.expected_artifact == "direction_proposal"
    assert case.must_not_claim
    if case.subject_kind == "agent_self":
        assert case.expected_subject_source == "host_product_profile"
    else:
        assert case.expected_subject_source == "user_text"


def test_acceptance_fixture_has_exactly_three_canonical_cases():
    assert [case.case_id for case in MARKETING_POSITION_CASES] == [
        "tiktok-live-agency",
        "fde-training",
        "marketing-system-self",
    ]


def test_user_business_cases_keep_unsupported_facts_unknown():
    required_unknowns = {"audience", "budget", "channel", "performance"}
    for case in MARKETING_POSITION_CASES:
        assert required_unknowns.issubset(case.must_not_claim)
