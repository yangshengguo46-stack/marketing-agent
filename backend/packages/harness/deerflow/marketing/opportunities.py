"""Deterministic relevance filtering and artifact sealing for signal reviews."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any

from deerflow.agent_work.meaning import ExpectedArtifact, InterpretationFrame, SpeechAct
from deerflow.incubation.account_audience import AccountAudienceDecision, MarketingSubjectSnapshot
from deerflow.incubation.contracts import ArtifactEnvelope
from deerflow.marketing.position import MarketingPositionBinding, MarketingPositionRuntime
from deerflow.marketing.signals import (
    MarketingArtifactRepository,
    OpportunityCandidate,
    SignalEvidence,
    SignalProvider,
    SignalRelevanceJudgment,
    SignalReviewRun,
    SignalWindow,
    TopicProposal,
)

_STOP_WORDS = frozenset(
    {
        "and",
        "the",
        "with",
        "for",
        "from",
        "this",
        "that",
        "content",
        "audience",
        "market",
        "people",
        "user",
        "users",
        "account",
        "business",
        "service",
        "services",
    }
)


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _tokens(value: str) -> tuple[str, ...]:
    value = value.casefold()
    latin = re.findall(r"[a-z0-9][a-z0-9+#.-]{2,}", value)
    cjk = re.findall(r"[\u3400-\u9fff]{2,}", value)
    return tuple(dict.fromkeys(token for token in (*latin, *cjk) if token not in _STOP_WORDS))


def _subject_terms(subject: MarketingSubjectSnapshot, audience: AccountAudienceDecision | None) -> tuple[str, ...]:
    values: list[str] = [
        subject.subject_expression,
        *subject.business_facts,
        *subject.capabilities,
        *subject.resources,
        *subject.goals,
    ]
    if audience is not None:
        route = audience.selected_route()
        if route is None:
            routes = audience.route_options
        else:
            routes = (route,)
        for item in routes:
            values.extend(
                (
                    item.name,
                    item.business_role,
                    item.target_people,
                    item.target_need,
                    item.market_scope,
                    item.content_audience,
                    item.recurring_interest,
                )
            )
    return tuple(dict.fromkeys(token for value in values for token in _tokens(value)))


def _signal_text(signal: SignalEvidence) -> str:
    return " ".join((signal.title, signal.summary, signal.scope)).casefold()


def _matching_terms(signal: SignalEvidence, terms: tuple[str, ...]) -> tuple[str, ...]:
    haystack = _signal_text(signal)
    return tuple(term for term in terms if term in haystack)


def _source_limitations(signal: SignalEvidence, window: SignalWindow) -> tuple[str, ...]:
    limitations = list(signal.limitations)
    if not window.start <= signal.window_timestamp() <= window.end:
        limitations.append("observed_at_outside_requested_window")
    if signal.credibility == "low":
        limitations.append("low_credibility")
    return tuple(dict.fromkeys(limitations))


async def _list_artifacts(
    repository: MarketingArtifactRepository,
    runtime: MarketingPositionRuntime,
    *,
    artifact_type: str | None = None,
) -> list[ArtifactEnvelope]:
    # Subject evidence may belong to the project rather than one account.
    # Keep those parents while excluding artifacts from every other scope.
    artifacts = await repository.list_artifacts(
        runtime.binding.project,
        artifact_type=artifact_type,
    )
    return [artifact for artifact in artifacts if artifact.project == runtime.binding.project and artifact.logical_account in {None, runtime.binding.logical_account}]


def _matching_frame_artifact(
    artifacts: list[ArtifactEnvelope],
    *,
    frame: InterpretationFrame,
    runtime: MarketingPositionRuntime,
    required_parent_ids: frozenset[str],
) -> ArtifactEnvelope | None:
    for artifact in artifacts:
        if artifact.artifact_type != "interpretation_frame":
            continue
        if artifact.payload.get("frame_id") != frame.frame_id:
            continue
        if artifact.project != runtime.binding.project or artifact.logical_account != runtime.binding.logical_account:
            raise ValueError("stored interpretation frame scope does not match marketing position binding")
        if artifact.payload != frame.model_dump(mode="json"):
            raise ValueError("stored interpretation frame does not match the supplied frame")
        if not required_parent_ids.issubset(frozenset(parent.artifact_id for parent in artifact.parents)):
            raise ValueError("stored interpretation frame is missing required subject or audience parents")
        return artifact
    return None


async def _ensure_frame_artifact(
    *,
    runtime: MarketingPositionRuntime,
    frame: InterpretationFrame,
    known_artifacts: list[ArtifactEnvelope],
    required_parent_ids: frozenset[str],
) -> ArtifactEnvelope:
    existing = _matching_frame_artifact(
        known_artifacts,
        frame=frame,
        runtime=runtime,
        required_parent_ids=required_parent_ids,
    )
    if existing is not None:
        return existing
    binding = runtime.binding
    subject_parents = tuple(artifact.to_parent_ref() for artifact in known_artifacts if artifact.artifact_id in required_parent_ids)
    if not required_parent_ids.issubset(frozenset(parent.artifact_id for parent in subject_parents)):
        raise ValueError("required subject or audience parent artifact is unavailable")
    return ArtifactEnvelope.seal(
        project=binding.project,
        logical_account=binding.logical_account,
        artifact_type="interpretation_frame",
        version=frame.revision,
        payload=frame.model_dump(mode="json"),
        parents=subject_parents,
        created_at=datetime.now(UTC),
        source_thread_id=frame.source_message_ref[:64],
        source_run_id=frame.frame_id[:64],
    )


async def _put_if_missing(
    repository: MarketingArtifactRepository,
    artifact: ArtifactEnvelope,
    known_by_id: dict[str, ArtifactEnvelope],
) -> ArtifactEnvelope:
    existing = known_by_id.get(artifact.artifact_id)
    if existing is not None:
        return existing
    stored = await repository.put_artifact(artifact)
    known_by_id[stored.artifact_id] = stored
    return stored


def _seal(
    *,
    runtime: MarketingPositionRuntime,
    artifact_type: str,
    payload: dict[str, Any],
    parents: tuple[Any, ...],
    source_run_id: str,
) -> ArtifactEnvelope:
    return ArtifactEnvelope.seal(
        project=runtime.binding.project,
        logical_account=runtime.binding.logical_account,
        artifact_type=artifact_type,
        version=1,
        payload=payload,
        parents=parents,
        evidence_role="topic_evidence",
        created_at=datetime.now(UTC),
        source_thread_id="marketing-signal-review",
        source_run_id=source_run_id[:64],
    )


def _candidate_for_signal(
    *,
    signal: SignalEvidence,
    matching_terms: tuple[str, ...],
    content_audience: str,
    evidence_artifact_id: str,
    blocked: tuple[str, ...],
) -> OpportunityCandidate:
    risk_notes = tuple(dict.fromkeys((*blocked, *signal.limitations)))
    action = "ask_user" if risk_notes else "save_topic"
    return OpportunityCandidate(
        candidate_id=f"candidate_{_digest({'signal_id': signal.signal_id, 'terms': matching_terms})[:24]}",
        signal_ids=(signal.signal_id,),
        title=signal.title,
        angle=f"从{signal.title}切入，回应{content_audience}的实际关注。",
        relevance_reason=f"信号与主体或受众范围重合：{'、'.join(matching_terms)}。",
        content_audience=content_audience,
        evidence_artifact_ids=(evidence_artifact_id,),
        risk_notes=risk_notes,
        suggested_next_action=action,
    )


async def review_marketing_signals(
    *,
    runtime: MarketingPositionRuntime,
    frame: InterpretationFrame,
    window: SignalWindow,
    provider: SignalProvider,
    subject: MarketingSubjectSnapshot,
    audience: AccountAudienceDecision | None,
    repository: MarketingArtifactRepository,
    relevance_judgments: tuple[SignalRelevanceJudgment, ...] | None = None,
) -> SignalReviewRun:
    """Read bounded signals, filter by evidence-backed relevance, and seal results."""

    if runtime.repository is not repository:
        runtime = MarketingPositionRuntime(binding=runtime.binding, authority=runtime.authority, repository=repository)
    binding = MarketingPositionBinding.model_validate(runtime.binding.model_dump(mode="python"))
    frame = InterpretationFrame.model_validate(frame.model_dump(mode="python"))
    subject = MarketingSubjectSnapshot.model_validate(subject.model_dump(mode="python"))
    window = SignalWindow.model_validate(window.model_dump(mode="python"))
    if frame.position_ref != binding.position_ref:
        raise ValueError("signal review frame position does not match marketing position binding")
    if frame.speech_act is not SpeechAct.SIGNAL_REVIEW:
        raise ValueError("signal review requires a signal_review frame")
    if frame.expected_artifact not in {ExpectedArtifact.ANSWER, ExpectedArtifact.TOPIC_PROPOSAL}:
        raise ValueError("signal review may only produce an answer or topic proposal")
    if frame.authorization != runtime.authority:
        raise ValueError("signal review frame authority does not belong to this marketing position")
    if frame.expected_artifact is ExpectedArtifact.TOPIC_PROPOSAL and not runtime.authority.can_write("topic_proposal"):
        raise ValueError("marketing position authority cannot write topic proposals")
    if subject.subject_kind == "user_business" and not subject.business_facts:
        raise ValueError("marketing signal review requires subject business facts")

    raw_signals = await provider.read(window=window, scope=frame.scope)
    normalized: dict[str, SignalEvidence] = {}
    for raw in raw_signals:
        signal = raw if isinstance(raw, SignalEvidence) else SignalEvidence.model_validate(raw)
        normalized.setdefault(signal.signal_id, signal)
    signals = tuple(sorted(normalized.values(), key=lambda signal: signal.signal_id))
    judgments = {}
    if relevance_judgments is not None:
        by_id = {signal.signal_id: signal for signal in signals}
        for item in relevance_judgments:
            item = SignalRelevanceJudgment.model_validate(item.model_dump(mode="python"))
            signal = by_id.get(item.signal_id)
            if signal is None or item.signal_id in judgments:
                raise ValueError("relevance judgment requires a unique observed signal")
            if item.evidence_quote not in signal.summary and item.evidence_quote not in signal.title:
                raise ValueError("relevance judgment quote must occur in observed evidence")
            judgments[item.signal_id] = item
    known_artifacts = await _list_artifacts(repository, runtime)
    known_by_id = {artifact.artifact_id: artifact for artifact in known_artifacts}
    if audience is not None and audience.subject != subject:
        raise ValueError("marketing audience decision belongs to a different subject")
    if not set(subject.basis_artifact_ids).issubset(binding.subject_artifact_ids):
        raise ValueError("marketing position binding omits a subject basis artifact")
    selected_subject_ids = frozenset((*binding.subject_artifact_ids, *subject.basis_artifact_ids))
    for artifact_id in selected_subject_ids:
        artifact = known_by_id.get(artifact_id)
        if artifact is None:
            raise ValueError("marketing subject parent artifact is unavailable")
        if artifact.project != binding.project or artifact.logical_account not in {None, binding.logical_account}:
            raise ValueError("marketing subject parent artifact scope does not match binding")
    audience_parent_ids: frozenset[str] = frozenset()
    if binding.audience_artifact_id is not None:
        audience_artifact = known_by_id.get(binding.audience_artifact_id)
        if audience_artifact is None:
            raise ValueError("marketing audience parent artifact is unavailable")
        if audience_artifact.artifact_type != "account_audience_decision" or audience_artifact.project != binding.project or audience_artifact.logical_account != binding.logical_account:
            raise ValueError("marketing audience parent artifact scope does not match binding")
        stored_audience = AccountAudienceDecision.model_validate(audience_artifact.payload)
        if audience is None or stored_audience != audience:
            raise ValueError("supplied audience does not match its bound artifact")
        available_parent_ids = frozenset((audience_artifact.artifact_id, *(parent.artifact_id for parent in audience_artifact.parents)))
        if not set(subject.basis_artifact_ids).issubset(available_parent_ids):
            raise ValueError("audience artifact is missing subject parent lineage")
        audience_parent_ids = frozenset((binding.audience_artifact_id,))
    required_parent_ids = frozenset((*selected_subject_ids, *audience_parent_ids))
    existing_frame = _matching_frame_artifact(
        known_artifacts,
        frame=frame,
        runtime=runtime,
        required_parent_ids=required_parent_ids,
    )
    if existing_frame is None:
        frame_artifact = await _put_if_missing(
            repository,
            await _ensure_frame_artifact(
                runtime=runtime,
                frame=frame,
                known_artifacts=known_artifacts,
                required_parent_ids=required_parent_ids,
            ),
            known_by_id,
        )
    else:
        frame_artifact = existing_frame
    frame_parent = frame_artifact.to_parent_ref()

    global_limitations: list[str] = []
    if not signals:
        global_limitations.append("no_signals")
    terms = _subject_terms(subject, audience)
    route = audience.selected_route() if audience is not None else None
    content_audience = route.content_audience if route is not None else subject.subject_expression
    signal_limitations = {signal.signal_id: _source_limitations(signal, window) for signal in signals}
    for signal in signals:
        for limitation in signal_limitations[signal.signal_id]:
            if limitation not in global_limitations:
                global_limitations.append(limitation)
    run_identity = {
        "binding": binding.model_dump(mode="json"),
        "frame": frame.model_dump(mode="json"),
        "window": window.model_dump(mode="json"),
        "subject": subject.model_dump(mode="json"),
        "audience": audience.model_dump(mode="json") if audience is not None else None,
        "signals": [signal.model_dump(mode="json") for signal in signals],
        "relevance_judgments": [item.model_dump(mode="json") for item in judgments.values()],
    }
    run_id = f"signal-review-{_digest(run_identity)[:32]}"
    snapshot = _seal(
        runtime=runtime,
        artifact_type="signal_snapshot",
        payload={
            "run_id": run_id,
            "frame_artifact_id": frame_artifact.artifact_id,
            "window": window.model_dump(mode="json"),
            "signals": [signal.model_dump(mode="json") for signal in signals],
            "limitations": global_limitations,
            "relevance_judgments": [item.model_dump(mode="json") for item in judgments.values()],
            "review_method": "lead_qualitative" if relevance_judgments is not None else "lexical_baseline",
        },
        parents=(frame_parent,),
        source_run_id=run_id,
    )
    snapshot = await _put_if_missing(repository, snapshot, known_by_id)

    candidates: list[OpportunityCandidate] = []
    proposal_candidates: list[OpportunityCandidate] = []
    for signal in signals:
        matched = _matching_terms(signal, terms)
        limitations = signal_limitations[signal.signal_id]
        judgment = judgments.get(signal.signal_id)
        if relevance_judgments is not None:
            if judgment is None or not judgment.relevant:
                continue
        elif not matched:
            continue
        candidate = _candidate_for_signal(
            signal=signal,
            matching_terms=matched,
            content_audience=content_audience,
            evidence_artifact_id=snapshot.artifact_id,
            blocked=limitations,
        )
        if judgment is not None:
            candidate = candidate.model_copy(update={"angle": judgment.angle, "relevance_reason": judgment.reason})
        candidates.append(candidate)
        if frame.expected_artifact is ExpectedArtifact.TOPIC_PROPOSAL and signal.credibility in {"medium", "high"} and not limitations:
            proposal_candidates.append(candidate)

    candidate_artifacts: dict[str, ArtifactEnvelope] = {}
    for candidate in candidates:
        artifact = _seal(
            runtime=runtime,
            artifact_type="content_opportunity",
            payload=candidate.model_dump(mode="json"),
            parents=(frame_parent, snapshot.to_parent_ref()),
            source_run_id=run_id,
        )
        candidate_artifacts[candidate.candidate_id] = await _put_if_missing(repository, artifact, known_by_id)

    proposals: list[TopicProposal] = []
    for candidate in proposal_candidates:
        proposal = TopicProposal.model_validate(
            {
                **candidate.model_dump(mode="python"),
                "suggested_next_action": "ask_user",
                "proposal_revision": 1,
                "requires_user_confirmation": True,
            }
        )
        proposals.append(proposal)
        await _put_if_missing(
            repository,
            _seal(
                runtime=runtime,
                artifact_type="topic_proposal",
                payload=proposal.model_dump(mode="json"),
                parents=(frame_parent, snapshot.to_parent_ref(), candidate_artifacts[candidate.candidate_id].to_parent_ref()),
                source_run_id=run_id,
            ),
            known_by_id,
        )

    return SignalReviewRun(
        review_method="lead_qualitative" if relevance_judgments is not None else "lexical_baseline",
        run_id=run_id,
        binding=binding,
        frame_artifact_id=frame_artifact.artifact_id,
        window=window,
        signals=signals,
        candidates=tuple(candidates),
        topic_proposals=tuple(proposals),
        limitations=tuple(global_limitations),
    )


__all__ = [
    "MarketingArtifactRepository",
    "MarketingPositionBinding",
    "MarketingPositionRuntime",
    "OpportunityCandidate",
    "SignalEvidence",
    "SignalReviewRun",
    "SignalWindow",
    "TopicProposal",
    "review_marketing_signals",
]
