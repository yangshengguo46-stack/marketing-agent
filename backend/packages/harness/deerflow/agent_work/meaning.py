from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .authority import RoleAuthority
from .position import PositionRef


class SpeechAct(StrEnum):
    ACCOUNT_START = "account_start"
    RESEARCH = "research"
    CREATE = "create"
    REVISE = "revise"
    APPROVE = "approve"
    EXECUTE = "execute"
    FEEDBACK = "feedback"
    SIGNAL_REVIEW = "signal_review"


class RunMode(StrEnum):
    INTERACTIVE = "interactive"
    SCHEDULED = "scheduled"
    PROACTIVE = "proactive"


class ExpectedArtifact(StrEnum):
    ANSWER = "answer"
    DIRECTION_PROPOSAL = "direction_proposal"
    DIRECTION_VERSION = "direction_version"
    TOPIC_PROPOSAL = "topic_proposal"
    TOPIC_BRIEF = "topic_brief"
    MESSAGE_PLAN = "message_plan"
    BASE_DRAFT = "base_draft"
    ACTION_RECEIPT = "action_receipt"


_SPEECH_ARTIFACTS: dict[SpeechAct, frozenset[ExpectedArtifact]] = {
    SpeechAct.ACCOUNT_START: frozenset({ExpectedArtifact.ANSWER, ExpectedArtifact.DIRECTION_PROPOSAL}),
    SpeechAct.RESEARCH: frozenset({ExpectedArtifact.ANSWER, ExpectedArtifact.TOPIC_PROPOSAL, ExpectedArtifact.TOPIC_BRIEF}),
    SpeechAct.CREATE: frozenset({ExpectedArtifact.ANSWER, ExpectedArtifact.DIRECTION_PROPOSAL, ExpectedArtifact.TOPIC_PROPOSAL, ExpectedArtifact.TOPIC_BRIEF, ExpectedArtifact.MESSAGE_PLAN, ExpectedArtifact.BASE_DRAFT}),
    SpeechAct.REVISE: frozenset({ExpectedArtifact.ANSWER, ExpectedArtifact.TOPIC_BRIEF, ExpectedArtifact.MESSAGE_PLAN, ExpectedArtifact.BASE_DRAFT}),
    SpeechAct.APPROVE: frozenset({ExpectedArtifact.ANSWER, ExpectedArtifact.DIRECTION_VERSION, ExpectedArtifact.TOPIC_BRIEF, ExpectedArtifact.MESSAGE_PLAN, ExpectedArtifact.BASE_DRAFT}),
    SpeechAct.EXECUTE: frozenset({ExpectedArtifact.ANSWER, ExpectedArtifact.ACTION_RECEIPT}),
    SpeechAct.FEEDBACK: frozenset({ExpectedArtifact.ANSWER, ExpectedArtifact.TOPIC_PROPOSAL, ExpectedArtifact.BASE_DRAFT}),
    SpeechAct.SIGNAL_REVIEW: frozenset({ExpectedArtifact.ANSWER, ExpectedArtifact.TOPIC_PROPOSAL}),
}


def _canonical_action(action: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", action.casefold()).strip("_")


def _is_forbidden_proactive_action(action: str) -> bool:
    canonical = _canonical_action(action)
    return canonical.startswith(("publish", "messag", "spend", "delet", "identity_change", "change_identity"))


class InterpretationFrame(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    frame_id: str = Field(min_length=1, max_length=128)
    source_message_ref: str = Field(min_length=1, max_length=256)
    speech_act: SpeechAct
    run_mode: RunMode
    position_ref: PositionRef
    referents: dict[str, str] = Field(default_factory=dict)
    scope: tuple[str, ...] = ()
    desired_outcome: str = Field(min_length=1, max_length=4000)
    expected_artifact: ExpectedArtifact
    authorization: RoleAuthority
    pending_obligations: tuple[str, ...] = ()
    unknowns: tuple[str, ...] = ()
    selected_senses: tuple[str, ...] = ()
    alternatives: tuple[str, ...] = ()
    status: Literal["provisional", "confirmed", "blocked"] = "provisional"
    revision: int = Field(default=1, ge=1)
    invalidates: tuple[str, ...] = ()

    @field_validator("referents")
    @classmethod
    def normalize_referents(cls, value: dict[str, str]) -> dict[str, str]:
        result: dict[str, str] = {}
        for key, item in value.items():
            key, item = key.strip(), item.strip()
            if not key or not item:
                raise ValueError("referent keys and values cannot be blank")
            result[key] = item
        return dict(sorted(result.items()))

    @field_validator("scope", "pending_obligations", "unknowns", "selected_senses", "alternatives", "invalidates")
    @classmethod
    def normalize_sequences(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(sorted(item.strip() for item in value if item.strip()))

    @model_validator(mode="after")
    def validate_authority(self) -> InterpretationFrame:
        if self.run_mode is RunMode.SCHEDULED and self.speech_act is not SpeechAct.SIGNAL_REVIEW:
            raise ValueError("scheduled frames must use signal_review speech act")
        if self.run_mode in {RunMode.SCHEDULED, RunMode.PROACTIVE} and self.speech_act is SpeechAct.SIGNAL_REVIEW and self.expected_artifact not in {ExpectedArtifact.ANSWER, ExpectedArtifact.TOPIC_PROPOSAL}:
            raise ValueError("scheduled and proactive signal_review frames may only produce answer or topic_proposal")
        if self.run_mode is RunMode.PROACTIVE and self.expected_artifact not in {ExpectedArtifact.ANSWER, ExpectedArtifact.TOPIC_PROPOSAL}:
            raise ValueError("proactive frames may only produce answer or topic_proposal")
        if self.expected_artifact not in _SPEECH_ARTIFACTS[self.speech_act]:
            raise ValueError(f"speech act {self.speech_act.value} is incompatible with {self.expected_artifact.value}")
        writable = self.expected_artifact is not ExpectedArtifact.ANSWER
        if writable and not self.authorization.can_write(self.expected_artifact.value):
            raise ValueError(f"authority cannot write {self.expected_artifact.value}")
        if writable and not self.position_ref.has_reference():
            raise ValueError("writable frame requires a position reference")
        if self.run_mode is RunMode.PROACTIVE:
            forbidden_artifacts = {ExpectedArtifact.DIRECTION_VERSION, ExpectedArtifact.ACTION_RECEIPT}
            if forbidden_artifacts.intersection(ExpectedArtifact(item) for item in self.authorization.writable_artifact_types if item in ExpectedArtifact._value2member_map_):
                raise ValueError("proactive frames cannot authorize direction_version or action_receipt")
            if any(_is_forbidden_proactive_action(action) for action in self.authorization.allowed_actions):
                raise ValueError("proactive frames cannot authorize external side effects")
        return self


def _clean_sequence(values: Sequence[str]) -> tuple[str, ...]:
    return tuple(sorted(value.strip() for value in values if value.strip()))


def build_interpretation_frame(
    *,
    source_message_ref: str,
    speech_act: SpeechAct,
    run_mode: RunMode,
    position_ref: PositionRef,
    desired_outcome: str,
    expected_artifact: ExpectedArtifact,
    authorization: RoleAuthority,
    referents: Mapping[str, str] | None = None,
    scope: Sequence[str] = (),
    pending_obligations: Sequence[str] = (),
    unknowns: Sequence[str] = (),
) -> InterpretationFrame:
    source_message_ref = source_message_ref.strip()
    desired_outcome = desired_outcome.strip()
    if not source_message_ref:
        raise ValueError("source_message_ref cannot be blank")
    if not desired_outcome:
        raise ValueError("desired_outcome cannot be blank")
    payload = {
        "source_message_ref": source_message_ref,
        "speech_act": speech_act.value,
        "run_mode": run_mode.value,
        "position_ref": position_ref.model_dump(),
        "desired_outcome": desired_outcome,
        "expected_artifact": expected_artifact.value,
        "referents": dict(sorted((key.strip(), value.strip()) for key, value in (referents or {}).items())),
        "scope": _clean_sequence(scope),
        "pending_obligations": _clean_sequence(pending_obligations),
        "unknowns": _clean_sequence(unknowns),
        "authorization": authorization.model_dump(),
    }
    frame_id = "frame-" + hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()[:24]
    return InterpretationFrame(
        frame_id=frame_id,
        source_message_ref=source_message_ref,
        speech_act=speech_act,
        run_mode=run_mode,
        position_ref=position_ref,
        desired_outcome=desired_outcome,
        expected_artifact=expected_artifact,
        authorization=authorization,
        referents=referents or {},
        scope=scope,
        pending_obligations=pending_obligations,
        unknowns=unknowns,
    )
