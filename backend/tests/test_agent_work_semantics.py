from __future__ import annotations

import pytest
from pydantic import ValidationError

from deerflow.agent_work.authority import RoleAuthority
from deerflow.agent_work.meaning import (
    ExpectedArtifact,
    InterpretationFrame,
    RunMode,
    SpeechAct,
    build_interpretation_frame,
)
from deerflow.agent_work.position import PositionRef


def authority(*, writes=("topic_proposal",), actions=(), approvals=()):
    return RoleAuthority(
        mission="understand and guide the account",
        writable_artifact_types=writes,
        allowed_actions=actions,
        approval_required_actions=approvals,
    )


def test_builds_valid_interactive_frame_and_serializes_deterministically():
    frame = build_interpretation_frame(
        source_message_ref=" msg-1 ",
        speech_act=SpeechAct.RESEARCH,
        run_mode=RunMode.INTERACTIVE,
        position_ref=PositionRef(organization_id=" org-1 "),
        desired_outcome="understand the audience",
        expected_artifact=ExpectedArtifact.ANSWER,
        authorization=authority(writes=()),
        referents={"account": " acct-1 "},
        scope=[" audience ", "content"],
    )
    assert frame.source_message_ref == "msg-1"
    assert frame.position_ref.organization_id == "org-1"
    assert frame.referents == {"account": "acct-1"}
    assert frame.scope == ("audience", "content")
    equivalent = build_interpretation_frame(
        source_message_ref="msg-1",
        speech_act=SpeechAct.RESEARCH,
        run_mode=RunMode.INTERACTIVE,
        position_ref=PositionRef(organization_id="org-1"),
        desired_outcome=" understand the audience ",
        expected_artifact=ExpectedArtifact.ANSWER,
        authorization=authority(writes=()),
        referents={"account": "acct-1"},
        scope=["content", " audience "],
    )
    assert frame.frame_id == equivalent.frame_id
    assert frame.model_dump_json() == equivalent.model_dump_json()

    different_authority = build_interpretation_frame(
        source_message_ref="msg-1",
        speech_act=SpeechAct.RESEARCH,
        run_mode=RunMode.INTERACTIVE,
        position_ref=PositionRef(organization_id="org-1"),
        desired_outcome="understand the audience",
        expected_artifact=ExpectedArtifact.ANSWER,
        authorization=RoleAuthority(mission="different mission"),
        referents={"account": "acct-1"},
        scope=["audience", "content"],
    )
    assert frame.frame_id != different_authority.frame_id


def test_authority_checks_are_membership_checks():
    auth = authority(writes=("topic_proposal",), actions=("publish",), approvals=("publish",))
    assert auth.can_write("topic_proposal")
    assert not auth.can_write("direction_version")
    assert auth.requires_approval("publish")
    assert not auth.requires_approval("message")


def test_blank_ids_are_rejected():
    with pytest.raises(ValidationError):
        PositionRef(organization_id="   ")
    with pytest.raises(ValueError):
        build_interpretation_frame(
            source_message_ref=" ",
            speech_act=SpeechAct.RESEARCH,
            run_mode=RunMode.INTERACTIVE,
            position_ref=PositionRef(organization_id="org"),
            desired_outcome="x",
            expected_artifact=ExpectedArtifact.ANSWER,
            authorization=authority(writes=()),
        )


def test_writable_frame_requires_position_reference():
    with pytest.raises(ValidationError, match="position reference"):
        build_interpretation_frame(
            source_message_ref="msg",
            speech_act=SpeechAct.CREATE,
            run_mode=RunMode.INTERACTIVE,
            position_ref=PositionRef(),
            desired_outcome="draft",
            expected_artifact=ExpectedArtifact.BASE_DRAFT,
            authorization=authority(writes=("base_draft",)),
        )


def test_proactive_frame_is_limited_to_topic_proposal():
    with pytest.raises(ValidationError, match="proactive"):
        build_interpretation_frame(
            source_message_ref="msg",
            speech_act=SpeechAct.EXECUTE,
            run_mode=RunMode.PROACTIVE,
            position_ref=PositionRef(organization_id="org"),
            desired_outcome="publish",
            expected_artifact=ExpectedArtifact.ACTION_RECEIPT,
            authorization=authority(writes=("action_receipt",), actions=("publishing",)),
        )

    frame = build_interpretation_frame(
        source_message_ref="msg",
        speech_act=SpeechAct.RESEARCH,
        run_mode=RunMode.PROACTIVE,
        position_ref=PositionRef(organization_id="org"),
        desired_outcome="suggest a topic",
        expected_artifact=ExpectedArtifact.TOPIC_PROPOSAL,
        authorization=authority(),
    )
    assert frame.expected_artifact is ExpectedArtifact.TOPIC_PROPOSAL


@pytest.mark.parametrize(
    ("speech_act", "expected_artifact"),
    [
        (SpeechAct.RESEARCH, ExpectedArtifact.ACTION_RECEIPT),
        (SpeechAct.APPROVE, ExpectedArtifact.TOPIC_PROPOSAL),
    ],
)
def test_speech_act_and_artifact_must_be_compatible(speech_act, expected_artifact):
    with pytest.raises(ValidationError, match="incompatible"):
        build_interpretation_frame(
            source_message_ref="msg",
            speech_act=speech_act,
            run_mode=RunMode.INTERACTIVE,
            position_ref=PositionRef(organization_id="org"),
            desired_outcome="outcome",
            expected_artifact=expected_artifact,
            authorization=authority(writes=(expected_artifact.value,)),
        )


@pytest.mark.parametrize("action", ["Publish", "publish_account", "Messaging", "spending", "deletion", "identity changes"])
def test_proactive_side_effect_aliases_are_rejected(action):
    with pytest.raises(ValidationError, match="external side effects"):
        build_interpretation_frame(
            source_message_ref="msg",
            speech_act=SpeechAct.RESEARCH,
            run_mode=RunMode.PROACTIVE,
            position_ref=PositionRef(organization_id="org"),
            desired_outcome="suggest a topic",
            expected_artifact=ExpectedArtifact.TOPIC_PROPOSAL,
            authorization=authority(actions=(action,)),
        )


def test_scheduled_frames_require_signal_review():
    with pytest.raises(ValidationError, match="scheduled"):
        build_interpretation_frame(
            source_message_ref="msg",
            speech_act=SpeechAct.RESEARCH,
            run_mode=RunMode.SCHEDULED,
            position_ref=PositionRef(organization_id="org"),
            desired_outcome="research",
            expected_artifact=ExpectedArtifact.ANSWER,
            authorization=authority(writes=()),
        )


def test_scheduled_signal_review_can_produce_an_answer():
    frame = build_interpretation_frame(
        source_message_ref="msg",
        speech_act=SpeechAct.SIGNAL_REVIEW,
        run_mode=RunMode.SCHEDULED,
        position_ref=PositionRef(organization_id="org"),
        desired_outcome="review account signals",
        expected_artifact=ExpectedArtifact.ANSWER,
        authorization=authority(writes=()),
    )
    assert frame.run_mode is RunMode.SCHEDULED


def test_interactive_signal_review_cannot_emit_action_receipt():
    with pytest.raises(ValidationError, match="incompatible"):
        build_interpretation_frame(
            source_message_ref="msg",
            speech_act=SpeechAct.SIGNAL_REVIEW,
            run_mode=RunMode.INTERACTIVE,
            position_ref=PositionRef(organization_id="org"),
            desired_outcome="act on signal",
            expected_artifact=ExpectedArtifact.ACTION_RECEIPT,
            authorization=authority(writes=("action_receipt",)),
        )


def test_revision_invalidation_fields_are_supported():
    frame = InterpretationFrame(
        frame_id="frame-1",
        source_message_ref="msg",
        speech_act=SpeechAct.FEEDBACK,
        run_mode=RunMode.INTERACTIVE,
        position_ref=PositionRef(position_id="position-1"),
        desired_outcome="revise",
        expected_artifact=ExpectedArtifact.ANSWER,
        authorization=authority(writes=()),
        status="confirmed",
        revision=2,
        invalidates=("frame-0",),
    )
    assert frame.revision == 2
