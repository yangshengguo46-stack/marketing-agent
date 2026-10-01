"""Bootstrap the marketing position from existing subject and ledger facts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from deerflow.agent_work.authority import RoleAuthority
from deerflow.agent_work.meaning import ExpectedArtifact, InterpretationFrame, SpeechAct
from deerflow.incubation.account_audience import (
    AccountAudienceRouteDraft,
    MarketingSubjectSnapshot,
)
from deerflow.incubation.account_direction import AccountDirectionRepository
from deerflow.incubation.contracts import ArtifactEnvelope
from deerflow.incubation.host_product_profile import HostProductProfile, build_agent_self_subject
from deerflow.marketing.position import MarketingBootstrapBrief, MarketingPositionBinding


@dataclass(frozen=True, slots=True)
class MarketingPositionRuntime:
    binding: MarketingPositionBinding
    authority: RoleAuthority
    repository: AccountDirectionRepository


def _subject_artifact_map(subject_artifacts: tuple[ArtifactEnvelope, ...]) -> dict[str, ArtifactEnvelope]:
    result: dict[str, ArtifactEnvelope] = {}
    for artifact in subject_artifacts:
        if artifact.artifact_id in result:
            raise ValueError("subject artifacts must have unique ids")
        result[artifact.artifact_id] = artifact
    return result


def _validate_subject_artifacts(
    *,
    runtime: MarketingPositionRuntime,
    subject: MarketingSubjectSnapshot,
    subject_artifacts: tuple[ArtifactEnvelope, ...],
) -> tuple[str, ...]:
    binding = runtime.binding
    by_id = _subject_artifact_map(subject_artifacts)
    requested_ids = tuple(binding.subject_artifact_ids)
    if any(artifact_id not in by_id for artifact_id in requested_ids):
        raise ValueError("marketing position subject artifact is unavailable")
    if not set(subject.basis_artifact_ids).issubset(by_id):
        raise ValueError("marketing subject basis artifact is unavailable")
    selected_ids = requested_ids or tuple(subject.basis_artifact_ids)
    if not set(subject.basis_artifact_ids).issubset(selected_ids):
        raise ValueError("marketing position binding omits a subject basis artifact")
    for artifact_id in selected_ids:
        artifact = by_id[artifact_id]
        if artifact.project != binding.project:
            raise ValueError("marketing subject artifact project does not match binding")
        if artifact.logical_account not in {None, binding.logical_account}:
            raise ValueError("marketing subject artifact account does not match binding")
    if subject.subject_kind == "agent_self":
        profile_ids = [artifact_id for artifact_id in subject.basis_artifact_ids if by_id[artifact_id].artifact_type == "host_product_profile"]
        if len(profile_ids) != 1 or len(subject.basis_artifact_ids) != 1 or tuple(selected_ids) != tuple(profile_ids):
            raise ValueError("agent self subject requires one host product profile parent")
        profile_artifact = by_id[profile_ids[0]]
        HostProductProfile.model_validate(profile_artifact.payload)
        expected = build_agent_self_subject(
            user_request=subject.source_user_request,
            profile_artifact=profile_artifact,
        )
        if subject != expected:
            raise ValueError("agent self subject must match the server-owned host product profile")
    else:
        source_text = subject.source_user_request
        for label, values in (
            ("business facts", subject.business_facts),
            ("capabilities", subject.capabilities),
            ("resources", subject.resources),
            ("constraints", subject.constraints),
            ("goals", subject.goals),
        ):
            if any(value not in source_text for value in values):
                raise ValueError(f"user business {label} must come from user text")
    return tuple(sorted(selected_ids))


def _seal_interpretation_frame(
    *,
    runtime: MarketingPositionRuntime,
    frame: InterpretationFrame,
    subject_artifacts: tuple[ArtifactEnvelope, ...],
) -> ArtifactEnvelope:
    parents = tuple(artifact.to_parent_ref() for artifact in subject_artifacts)
    source_message_ref = frame.source_message_ref.strip()
    return ArtifactEnvelope.seal(
        project=runtime.binding.project,
        logical_account=runtime.binding.logical_account,
        artifact_type="interpretation_frame",
        version=frame.revision,
        payload=frame.model_dump(mode="json"),
        parents=parents,
        created_at=datetime.now(UTC),
        source_thread_id=source_message_ref[:64] or "marketing-position",
        source_run_id=frame.frame_id[:64],
    )


async def build_marketing_bootstrap_brief(
    *,
    runtime: MarketingPositionRuntime,
    frame: InterpretationFrame,
    user_text: str,
    subject: MarketingSubjectSnapshot,
    audience_route: AccountAudienceRouteDraft | None,
    channel: str | None,
    objective: str,
    subject_artifacts: tuple[ArtifactEnvelope, ...],
    persist_frame: bool,
) -> MarketingBootstrapBrief:
    """Validate one account-start projection and optionally seal its frame.

    This function intentionally does not create or confirm an account direction.
    The existing account-direction proposal and confirmation functions remain the
    only path that can write those artifacts.
    """

    binding = MarketingPositionBinding.model_validate(runtime.binding.model_dump(mode="python"))
    authority = RoleAuthority.model_validate(runtime.authority.model_dump(mode="python"))
    frame = InterpretationFrame.model_validate(frame.model_dump(mode="python"))
    subject = MarketingSubjectSnapshot.model_validate(subject.model_dump(mode="python"))

    if frame.authorization != authority:
        raise ValueError("interpretation frame authority does not belong to this marketing position")
    if frame.position_ref != binding.position_ref:
        raise ValueError("interpretation frame position does not match marketing position binding")
    if frame.speech_act is not SpeechAct.ACCOUNT_START or frame.expected_artifact is not ExpectedArtifact.DIRECTION_PROPOSAL:
        raise ValueError("marketing bootstrap requires an account_start direction_proposal frame")
    if not authority.can_write(ExpectedArtifact.DIRECTION_PROPOSAL.value):
        raise ValueError("marketing position authority cannot write direction proposals")

    source_user_text = user_text.strip()
    if not source_user_text:
        raise ValueError("user_text cannot be blank")
    if source_user_text != subject.source_user_request.strip():
        raise ValueError("marketing subject must be bound to the same user text")

    selected_ids = _validate_subject_artifacts(
        runtime=MarketingPositionRuntime(binding=binding, authority=authority, repository=runtime.repository),
        subject=subject,
        subject_artifacts=subject_artifacts,
    )
    if selected_ids != binding.subject_artifact_ids:
        binding = binding.model_copy(update={"subject_artifact_ids": selected_ids})

    selected_artifacts = tuple(artifact for artifact in subject_artifacts if artifact.artifact_id in selected_ids)
    frame_artifact_id = frame.frame_id
    if persist_frame:
        stored = await runtime.repository.put_artifact(
            _seal_interpretation_frame(
                runtime=MarketingPositionRuntime(binding=binding, authority=authority, repository=runtime.repository),
                frame=frame,
                subject_artifacts=selected_artifacts,
            )
        )
        frame_artifact_id = stored.artifact_id

    unknowns = list(frame.unknowns)
    unknowns.extend(subject.term_resolution_limitations)
    if audience_route is None:
        unknowns.append("audience")
    if channel is None or not channel.strip():
        unknowns.append("channel")
    # These facts are deliberately not inferred by account-start bootstrap.
    unknowns.extend(("budget", "performance"))
    if audience_route is not None:
        unknowns.extend(audience_route.unknowns)

    return MarketingBootstrapBrief(
        source_user_text=source_user_text,
        subject_kind=subject.subject_kind,
        channel=channel,
        objective=objective,
        audience_route=audience_route,
        binding=binding,
        frame_artifact_id=frame_artifact_id,
        subject_artifact_ids=selected_ids,
        unknowns=tuple(dict.fromkeys(item for item in unknowns if item.strip())),
        proposal_persistence_requested=False,
    )


__all__ = ["MarketingPositionRuntime", "build_marketing_bootstrap_brief"]
