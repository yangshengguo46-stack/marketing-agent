"""A small, native DeerFlow marketing department loop.

The loop owns business sequencing while integrations stay behind adapters. It
is deliberately usable without an LLM or network: callers can start with
input adapters, then replace one boundary at a time with a real connector.
"""

from __future__ import annotations

import hashlib
import inspect
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from deerflow.agent_work.meaning import InterpretationFrame
from deerflow.content_intelligence import (
    BaseDraft,
    ComprehensionRecord,
    ContentIntelligenceBundle,
    ContentPath,
    ContentPathStep,
    ContentWorldView,
    MessagePlan,
    ShootingDelivery,
    SourceItem,
    TopicBrief,
)
from deerflow.incubation.account_direction import AccountDirectionVersion, account_direction_content_root, select_current_account_direction
from deerflow.incubation.account_launch_plan import select_current_account_launch_plan
from deerflow.incubation.content_run import seal_content_run_artifacts
from deerflow.incubation.contracts import ArtifactEnvelope, ArtifactParentRef
from deerflow.incubation.launch_plan import AccountLaunchPlan
from deerflow.marketing.opportunities import TopicProposal
from deerflow.marketing.position import MarketingPositionBinding
from deerflow.marketing.signals import MarketingArtifactRepository, SignalWindow


class MarketingRunStatus(StrEnum):
    EVALUATED = "evaluated"
    RECORDED = "recorded"


class BusinessContext(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True, str_strip_whitespace=True)

    name: str = Field(min_length=1)
    promise: str = Field(min_length=1)
    offer: str | None = None
    evidence: tuple[str, ...] = ()


class AudienceContext(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True, str_strip_whitespace=True)

    primary: str = Field(min_length=1)
    need: str = Field(min_length=1)
    behavior: str | None = None
    situation: str | None = None


class TrendSignal(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True, str_strip_whitespace=True)

    title: str = Field(min_length=1)
    signal: str = Field(min_length=1)
    source: str | None = None


class ContentOpportunity(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True, str_strip_whitespace=True)

    title: str = Field(min_length=1)
    angle: str = Field(min_length=1)
    rationale: str = Field(min_length=1)
    source_titles: tuple[str, ...] = ()
    map_hint: str | None = None
    fit_score: float = Field(default=0.0, ge=0.0, le=1.0)
    next_step: Literal["draft", "collect_context"] = "draft"


class SalesHandoff(BaseModel):
    """A private, structured handoff from a marketing opportunity to sales."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    status: Literal["ready", "needs_context"]
    source_opportunity_title: str = Field(min_length=1)
    audience: str = Field(min_length=1)
    need: str = Field(min_length=1)
    offer: str = Field(min_length=1)
    trigger: str = Field(min_length=1)
    recommended_follow_up: str = Field(min_length=1)
    qualification_questions: tuple[str, ...] = ()


class ContentDraft(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    title: str = Field(min_length=1)
    body: str = Field(min_length=1)
    call_to_action: str = Field(min_length=1)

    @field_validator("title", "body", "call_to_action")
    @classmethod
    def nonblank_authored_text(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("authored text cannot be blank")
        return value


class ContentEvaluation(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True, str_strip_whitespace=True)

    score: float | None = Field(default=None, ge=0.0, le=1.0)
    strengths: tuple[str, ...] = ()
    risks: tuple[str, ...] = ()


class MarketingFeedback(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    rating: int = Field(ge=-1, le=1)
    comment: str | None = None

    @model_validator(mode="after")
    def validate_rating(self) -> MarketingFeedback:
        if self.rating not in (-1, 1):
            raise ValueError("marketing feedback rating must be -1 or 1")
        return self


class MarketingRunContext(BaseModel):
    """The immutable position and artifact scope for one marketing run."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    binding: MarketingPositionBinding
    frame_artifact_id: str = Field(min_length=1, max_length=128)
    subject_artifact_ids: tuple[str, ...]
    direction_artifact_id: str | None = Field(default=None, max_length=80)
    launch_plan_artifact_id: str | None = Field(default=None, max_length=80)
    topic_proposal_artifact_id: str | None = Field(default=None, max_length=80)
    launch_topic_seed_id: str | None = Field(default=None, max_length=80)

    @field_validator("subject_artifact_ids")
    @classmethod
    def normalize_subject_ids(cls, value: tuple[str, ...]) -> tuple[str, ...]:
        cleaned = tuple(item.strip() for item in value if item.strip())
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("marketing run subject artifacts must be unique")
        return tuple(sorted(cleaned))

    @model_validator(mode="after")
    def validate_exact_binding(self) -> MarketingRunContext:
        if not self.subject_artifact_ids:
            raise ValueError("marketing run requires at least one subject artifact")
        if self.subject_artifact_ids != self.binding.subject_artifact_ids:
            raise ValueError("marketing run subject artifacts must match its position binding")
        if self.direction_artifact_id != self.binding.direction_artifact_id:
            raise ValueError("marketing run direction must match its position binding")
        for label in ("direction_artifact_id", "launch_plan_artifact_id", "topic_proposal_artifact_id"):
            value = getattr(self, label)
            if value is not None and not value.strip():
                raise ValueError(f"{label} cannot be blank")
        if self.launch_plan_artifact_id is None and self.launch_topic_seed_id is not None:
            raise ValueError("launch topic seed requires a launch plan artifact")
        if self.launch_plan_artifact_id is not None and self.launch_topic_seed_id is None:
            raise ValueError("launch plan requires an exact launch topic seed")
        return self


class MarketingRun(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    run_id: str = Field(min_length=1)
    status: MarketingRunStatus
    business: BusinessContext
    audience: AudienceContext
    signals: tuple[TrendSignal, ...]
    opportunities: tuple[ContentOpportunity, ...] = Field(min_length=1)
    draft: ContentDraft
    evaluation: ContentEvaluation
    feedback: MarketingFeedback | None = None
    content_map_used: bool = False
    sales_handoff: SalesHandoff | None = None
    context: MarketingRunContext | None = None
    content_artifact_ids: tuple[str, ...] = ()
    feedback_artifact_id: str | None = None


@runtime_checkable
class BusinessContextAdapter(Protocol):
    async def read_business_context(self) -> BusinessContext | Mapping[str, Any]: ...


@runtime_checkable
class AudienceAdapter(Protocol):
    async def read_audience(self) -> AudienceContext | Mapping[str, Any]: ...


@runtime_checkable
class TrendAdapter(Protocol):
    async def sense_trends(self) -> Sequence[TrendSignal | Mapping[str, Any]]: ...


@runtime_checkable
class ContentGenerator(Protocol):
    async def generate(
        self,
        *,
        business: BusinessContext,
        audience: AudienceContext,
        opportunity: ContentOpportunity,
    ) -> ContentDraft: ...


@runtime_checkable
class ContentEvaluator(Protocol):
    async def evaluate(
        self,
        *,
        business: BusinessContext,
        audience: AudienceContext,
        opportunity: ContentOpportunity,
        draft: ContentDraft,
    ) -> ContentEvaluation: ...


@runtime_checkable
class FeedbackStore(Protocol):
    async def record(self, *, run_id: str, feedback: MarketingFeedback) -> None: ...


@dataclass(frozen=True)
class InputBusinessContextAdapter:
    value: Mapping[str, Any]

    async def read_business_context(self) -> BusinessContext:
        return BusinessContext.model_validate(dict(self.value))


@dataclass(frozen=True)
class InputAudienceAdapter:
    value: Mapping[str, Any]

    async def read_audience(self) -> AudienceContext:
        return AudienceContext.model_validate(dict(self.value))


@dataclass(frozen=True)
class InputTrendAdapter:
    value: Sequence[TrendSignal | Mapping[str, Any]]

    async def sense_trends(self) -> tuple[TrendSignal, ...]:
        return tuple(item if isinstance(item, TrendSignal) else TrendSignal.model_validate(dict(item)) for item in self.value)


class InMemoryFeedbackStore:
    """Small default sink for local runs; production callers can replace it."""

    def __init__(self) -> None:
        self.records: list[tuple[str, MarketingFeedback]] = []

    async def record(self, *, run_id: str, feedback: MarketingFeedback) -> None:
        self.records.append((run_id, feedback))


class DefaultContentGenerator:
    """Explicit demo/test fixture, never installed by production tools."""

    async def generate(
        self,
        *,
        business: BusinessContext,
        audience: AudienceContext,
        opportunity: ContentOpportunity,
    ) -> ContentDraft:
        offer_clause = business.offer if business.offer else business.promise
        if business.offer:
            offer_clause = f"{business.offer}（兑现承诺：{business.promise}）"
        return ContentDraft(
            title=opportunity.title,
            body=(f"给{audience.primary}：{opportunity.angle}。{business.name}的做法是：{offer_clause}。先从一个最小动作开始，验证它是否解决“{audience.need}”。"),
            call_to_action=f"如果你正在面对“{audience.need}”，回复「想试试」获取下一步。",
        )


class DefaultContentEvaluator:
    """Explicit demo/test truthiness check, not audience evidence."""

    async def evaluate(
        self,
        *,
        business: BusinessContext,
        audience: AudienceContext,
        opportunity: ContentOpportunity,
        draft: ContentDraft,
    ) -> ContentEvaluation:
        checks = (
            bool(business.promise.strip()),
            bool(audience.need.strip()),
            bool(opportunity.angle.strip()),
            bool(draft.call_to_action.strip()),
        )
        score = round(sum(checks) / len(checks), 2)
        return ContentEvaluation(
            score=score,
            strengths=("业务承诺与受众需求已连接", "草稿包含可执行的下一步"),
            risks=("尚未用真实发布数据验证转化",),
        )


def _map_hint(content_map: Any) -> tuple[str | None, str | None]:
    if content_map is None:
        return None, None
    if isinstance(content_map, Mapping):
        root = content_map.get("content_root")
        promise = content_map.get("editorial_promise")
        return (str(root) if root else None, str(promise) if promise else None)
    root = getattr(content_map, "content_root", None)
    promise = getattr(content_map, "editorial_promise", None)
    return (str(root) if root else None, str(promise) if promise else None)


def _digest(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _contains_phrase(haystack: str, phrase: str | None) -> bool:
    if not phrase:
        return False
    return " ".join(phrase.split()).casefold() in haystack


def _rank_opportunities(
    *,
    business: BusinessContext,
    audience: AudienceContext,
    signals: tuple[TrendSignal, ...],
    map_root: str | None,
) -> tuple[ContentOpportunity, ...]:
    """Turn trend input into a deterministic, business-grounded priority list."""

    if not signals:
        return (
            ContentOpportunity(
                title=f"{audience.primary}的{audience.need}",
                angle=f"从{audience.need}切入，解释{business.name}如何兑现承诺",
                rationale="没有外部趋势时，先从已知业务与受众事实形成可验证机会。",
                map_hint=map_root,
                fit_score=0.5,
                next_step="draft",
            ),
        )

    dimensions = (
        ("offer", business.offer or business.promise, 0.4),
        ("audience_need", audience.need, 0.3),
        ("audience", audience.primary, 0.2),
        ("situation", audience.situation or audience.behavior, 0.1),
    )
    ranked: list[ContentOpportunity] = []
    for signal in signals:
        signal_text = " ".join((signal.title, signal.signal)).casefold()
        matched = tuple(label for label, phrase, _weight in dimensions if _contains_phrase(signal_text, phrase))
        fit_score = round(sum(weight for label, phrase, weight in dimensions if label in matched and phrase), 2)
        next_step: Literal["draft", "collect_context"] = "draft" if fit_score >= 0.4 else "collect_context"
        match_text = "、".join(matched) if matched else "尚未命中已知业务或受众短语"
        ranked.append(
            ContentOpportunity(
                title=signal.title,
                angle=f"把“{signal.signal}”转译为{audience.primary}可执行的行动",
                rationale=f"它连接了业务承诺“{business.promise}”与受众需求“{audience.need}”；匹配维度：{match_text}。",
                source_titles=(signal.title,),
                map_hint=map_root,
                fit_score=fit_score,
                next_step=next_step,
            )
        )
    return tuple(sorted(ranked, key=lambda item: (-item.fit_score, item.title.casefold())))


def _build_sales_handoff(*, business: BusinessContext, audience: AudienceContext, opportunity: ContentOpportunity) -> SalesHandoff:
    offer = business.offer or business.promise
    status: Literal["ready", "needs_context"] = "ready" if business.offer else "needs_context"
    situation_question = f"当前场景是：{audience.situation}。" if audience.situation else ""
    return SalesHandoff(
        status=status,
        source_opportunity_title=opportunity.title,
        audience=audience.primary,
        need=audience.need,
        offer=offer,
        trigger=f"用户对“{opportunity.title}”产生明确兴趣或回复。",
        recommended_follow_up=f"先确认对方是否正在解决“{audience.need}”，再介绍“{offer}”；{situation_question}".strip("；"),
        qualification_questions=(
            f"你现在是否正在解决“{audience.need}”？",
            f"如果有合适方案，你希望在什么场景使用{offer}？",
        ),
    )


class MarketingLoop:
    """Run one business-first marketing loop with replaceable boundaries."""

    def __init__(
        self,
        *,
        business: BusinessContextAdapter,
        audience: AudienceAdapter,
        trends: TrendAdapter,
        generator: ContentGenerator | None = None,
        evaluator: ContentEvaluator | None = None,
        feedback_store: FeedbackStore | None = None,
        repository: MarketingArtifactRepository | None = None,
        content_bundle: ContentIntelligenceBundle | None = None,
        delivery: ShootingDelivery | None = None,
        authored_opportunity: ContentOpportunity | None = None,
        _test_only_legacy: bool = False,
    ) -> None:
        self.business = business
        self.audience = audience
        self.trends = trends
        self.generator = generator or (DefaultContentGenerator() if _test_only_legacy else None)
        self.evaluator = evaluator or (DefaultContentEvaluator() if _test_only_legacy else None)
        self.feedback_store = feedback_store or InMemoryFeedbackStore()
        self.repository = repository
        self.content_bundle = content_bundle
        self.delivery = delivery
        self.authored_opportunity = authored_opportunity
        self._test_only_legacy = _test_only_legacy

    @classmethod
    def for_test(
        cls,
        *,
        business: BusinessContextAdapter,
        audience: AudienceAdapter,
        trends: TrendAdapter,
        generator: ContentGenerator | None = None,
        evaluator: ContentEvaluator | None = None,
        feedback_store: FeedbackStore | None = None,
    ) -> MarketingLoop:
        """Create the old unbound loop explicitly for fixture-only tests."""

        return cls(
            business=business,
            audience=audience,
            trends=trends,
            generator=generator,
            evaluator=evaluator,
            feedback_store=feedback_store,
            _test_only_legacy=True,
        )

    async def run(
        self,
        *,
        context: MarketingRunContext | Mapping[str, Any] | None = None,
        signal_window: SignalWindow | None = None,
        content_map: Any = None,
        feedback: MarketingFeedback | Mapping[str, Any] | None = None,
    ) -> MarketingRun:
        if context is None:
            if not self._test_only_legacy:
                raise ValueError("marketing run context is required")
            return await self._run_legacy(content_map=content_map, feedback=feedback)
        run_context = context if isinstance(context, MarketingRunContext) else MarketingRunContext.model_validate(context)
        signal_window = None if signal_window is None else (signal_window if isinstance(signal_window, SignalWindow) else SignalWindow.model_validate(signal_window))
        artifacts = await self._validate_context(run_context)
        if self.generator is None or self.evaluator is None:
            raise ValueError("production marketing requires authored content and qualitative evaluation")
        business = await self._resolve(self.business.read_business_context())
        audience = await self._resolve(self.audience.read_audience())
        signals = tuple(await self._resolve(self.trends.sense_trends()))
        business = business if isinstance(business, BusinessContext) else BusinessContext.model_validate(business)
        audience = audience if isinstance(audience, AudienceContext) else AudienceContext.model_validate(audience)
        signals = tuple(signal if isinstance(signal, TrendSignal) else TrendSignal.model_validate(signal) for signal in signals)

        map_root, map_promise = _map_hint(content_map)
        direction_artifact = artifacts.get(run_context.direction_artifact_id) if run_context.direction_artifact_id else None
        direction = AccountDirectionVersion.model_validate(direction_artifact.payload) if direction_artifact is not None else None
        if direction is not None:
            map_root = account_direction_content_root(direction.selected_option)
        opportunities = _rank_opportunities(business=business, audience=audience, signals=signals, map_root=map_root)

        # The sixth-version map is a lens only: it may annotate an opportunity,
        # but its absence never prevents a run.
        if map_promise:
            opportunities = tuple(opportunity.model_copy(update={"rationale": f"{opportunity.rationale} 内容地图提示：{map_promise}。"}) for opportunity in opportunities)

        opportunity = self.authored_opportunity or opportunities[0]
        opportunities = (opportunity, *opportunities[1:])
        topic_proposal_artifact = artifacts.get(run_context.topic_proposal_artifact_id) if run_context.topic_proposal_artifact_id else None
        if topic_proposal_artifact is not None:
            proposal = TopicProposal.model_validate(topic_proposal_artifact.payload)
            opportunity = opportunity.model_copy(
                update={
                    "title": proposal.title,
                    "angle": proposal.angle,
                    "rationale": proposal.relevance_reason,
                    "source_titles": (proposal.title,),
                }
            )
            opportunities = (opportunity, *opportunities[1:])
        sales_handoff = _build_sales_handoff(business=business, audience=audience, opportunity=opportunity)
        draft = await self._resolve(self.generator.generate(business=business, audience=audience, opportunity=opportunity))
        evaluation = await self._resolve(
            self.evaluator.evaluate(
                business=business,
                audience=audience,
                opportunity=opportunity,
                draft=draft,
            )
        )
        draft = draft if isinstance(draft, ContentDraft) else ContentDraft.model_validate(draft)
        evaluation = evaluation if isinstance(evaluation, ContentEvaluation) else ContentEvaluation.model_validate(evaluation)
        run_id = self._bound_run_id(
            context=run_context,
            business=business,
            audience=audience,
            opportunity=opportunity,
            draft=draft,
            signals=signals,
        )
        resolved_feedback = None if feedback is None else MarketingFeedback.model_validate(feedback)
        content_artifact_ids: tuple[str, ...] = ()
        feedback_artifact_id: str | None = None
        if InterpretationFrame.model_validate(artifacts[run_context.frame_artifact_id].payload).expected_artifact.value in {"topic_brief", "message_plan", "base_draft"}:
            sealed = await self._seal_content_lineage(
                context=run_context,
                artifacts=artifacts,
                direction_artifact=direction_artifact,
                topic_proposal_artifact=topic_proposal_artifact,
                launch_plan_artifact=artifacts.get(run_context.launch_plan_artifact_id) if run_context.launch_plan_artifact_id else None,
                business=business,
                audience=audience,
                opportunity=opportunity,
                draft=draft,
                signals=signals,
                content_map=content_map,
                run_id=run_id,
                signal_window=signal_window,
            )
            content_artifact_ids = tuple(artifact.artifact_id for artifact in sealed.storage_order())
        if resolved_feedback is not None:
            if self.repository is None:
                raise ValueError("artifact-backed feedback requires a marketing artifact repository")
            feedback_artifact_id = await self._record_feedback(
                context=run_context,
                artifacts=artifacts,
                run_id=run_id,
                feedback=resolved_feedback,
            )
        return MarketingRun(
            run_id=run_id,
            status=MarketingRunStatus.RECORDED if resolved_feedback is not None else MarketingRunStatus.EVALUATED,
            business=business,
            audience=audience,
            signals=signals,
            opportunities=opportunities,
            draft=draft,
            evaluation=evaluation,
            feedback=resolved_feedback,
            content_map_used=content_map is not None,
            sales_handoff=sales_handoff,
            context=run_context,
            content_artifact_ids=content_artifact_ids,
            feedback_artifact_id=feedback_artifact_id,
        )

    async def _run_legacy(self, *, content_map: Any, feedback: MarketingFeedback | Mapping[str, Any] | None) -> MarketingRun:
        """Compatibility path used only through :meth:`for_test`."""

        business = await self._resolve(self.business.read_business_context())
        audience = await self._resolve(self.audience.read_audience())
        signals = tuple(await self._resolve(self.trends.sense_trends()))
        business = business if isinstance(business, BusinessContext) else BusinessContext.model_validate(business)
        audience = audience if isinstance(audience, AudienceContext) else AudienceContext.model_validate(audience)
        signals = tuple(signal if isinstance(signal, TrendSignal) else TrendSignal.model_validate(signal) for signal in signals)
        map_root, map_promise = _map_hint(content_map)
        opportunities = _rank_opportunities(business=business, audience=audience, signals=signals, map_root=map_root)
        if map_promise:
            opportunities = tuple(item.model_copy(update={"rationale": f"{item.rationale} 内容地图提示：{map_promise}。"}) for item in opportunities)
        opportunity = opportunities[0]
        sales_handoff = _build_sales_handoff(business=business, audience=audience, opportunity=opportunity)
        draft = await self._resolve(self.generator.generate(business=business, audience=audience, opportunity=opportunity))
        evaluation = await self._resolve(self.evaluator.evaluate(business=business, audience=audience, opportunity=opportunity, draft=draft))
        draft = draft if isinstance(draft, ContentDraft) else ContentDraft.model_validate(draft)
        evaluation = evaluation if isinstance(evaluation, ContentEvaluation) else ContentEvaluation.model_validate(evaluation)
        run_id = str(uuid.uuid4())
        resolved_feedback = None if feedback is None else MarketingFeedback.model_validate(feedback)
        if resolved_feedback is not None:
            await self.feedback_store.record(run_id=run_id, feedback=resolved_feedback)
        return MarketingRun(
            run_id=run_id,
            status=MarketingRunStatus.RECORDED if resolved_feedback is not None else MarketingRunStatus.EVALUATED,
            business=business,
            audience=audience,
            signals=signals,
            opportunities=opportunities,
            draft=draft,
            evaluation=evaluation,
            feedback=resolved_feedback,
            content_map_used=content_map is not None,
            sales_handoff=sales_handoff,
        )

    async def _validate_context(self, context: MarketingRunContext) -> dict[str, ArtifactEnvelope]:
        if self.repository is None:
            raise ValueError("marketing run context requires an artifact repository")
        binding = MarketingPositionBinding.model_validate(context.binding.model_dump(mode="python"))
        rows = [a for a in await self.repository.list_artifacts(binding.project) if a.project == binding.project and a.logical_account in {None, binding.logical_account}]
        by_id = {artifact.artifact_id: ArtifactEnvelope.model_validate(artifact.model_dump(mode="python")) for artifact in rows}

        def require(artifact_id: str, *, label: str) -> ArtifactEnvelope:
            artifact = by_id.get(artifact_id)
            if artifact is None:
                raise ValueError(f"marketing {label} artifact is unavailable")
            if artifact.project != binding.project:
                raise ValueError(f"marketing {label} artifact project does not match binding")

            def verify(item, seen):
                if item.artifact_id in seen:
                    return
                seen.add(item.artifact_id)
                for ref in item.parents:
                    parent = by_id.get(ref.artifact_id)
                    if parent is None or parent.to_parent_ref() != ref:
                        raise ValueError("marketing parent receipt does not match")
                    verify(parent, seen)

            verify(artifact, set())
            return artifact

        frame_artifact = require(context.frame_artifact_id, label="frame")
        if frame_artifact.artifact_type != "interpretation_frame":
            raise ValueError("marketing frame artifact has the wrong type")
        frame = InterpretationFrame.model_validate(frame_artifact.payload)
        if frame.position_ref != binding.position_ref:
            raise ValueError("marketing frame position does not match binding")
        if frame_artifact.logical_account != binding.logical_account:
            raise ValueError("marketing frame account does not match binding")
        content_lineage_requested = frame.expected_artifact.value in {"topic_brief", "message_plan", "base_draft"} or any(
            artifact_id is not None for artifact_id in (context.direction_artifact_id, context.launch_plan_artifact_id, context.topic_proposal_artifact_id)
        )
        if content_lineage_requested:
            if frame.speech_act.value not in {"create", "revise", "approve"}:
                raise ValueError("marketing frame speech act cannot produce content lineage")
            if frame.expected_artifact.value not in {"topic_brief", "message_plan", "base_draft"}:
                raise ValueError("marketing frame expected artifact cannot produce content lineage")
            if not all(frame.authorization.can_write(artifact_type) for artifact_type in ("topic_brief", "message_plan", "base_draft")):
                raise ValueError("marketing frame authority cannot write the complete content chain")

        selected: dict[str, ArtifactEnvelope] = {frame_artifact.artifact_id: frame_artifact}
        for artifact_id in context.subject_artifact_ids:
            artifact = require(artifact_id, label="subject")
            if artifact.logical_account not in {None, binding.logical_account}:
                raise ValueError("marketing subject artifact account does not match binding")
            selected[artifact.artifact_id] = artifact
        frame_parent_ids = {parent.artifact_id for parent in frame_artifact.parents}
        if not set(context.subject_artifact_ids).issubset(frame_parent_ids):
            raise ValueError("marketing frame artifact is missing an exact subject parent")

        if context.direction_artifact_id is not None:
            direction_artifact = require(context.direction_artifact_id, label="direction")
            if direction_artifact.artifact_type != "account_direction_version" or direction_artifact.logical_account != binding.logical_account:
                raise ValueError("marketing direction artifact scope does not match binding")
            AccountDirectionVersion.model_validate(direction_artifact.payload)
            selected[direction_artifact.artifact_id] = direction_artifact

        if context.launch_plan_artifact_id is not None:
            launch_artifact = require(context.launch_plan_artifact_id, label="launch plan")
            if launch_artifact.artifact_type != "account_launch_plan" or launch_artifact.logical_account != binding.logical_account:
                raise ValueError("marketing launch plan artifact scope does not match binding")
            launch_plan = AccountLaunchPlan.model_validate(launch_artifact.payload)
            if launch_plan.decision_status != "confirmed":
                raise ValueError("marketing run requires a confirmed launch plan")
            current_plan = select_current_account_launch_plan(rows, logical_account=binding.logical_account, require_confirmed=True)
            if current_plan is None or current_plan.plan_artifact.artifact_id != launch_artifact.artifact_id:
                raise ValueError("marketing launch plan is not the exact current confirmed plan")
            if launch_plan.direction_artifact_id is None:
                raise ValueError("confirmed marketing launch plan must bind an account direction")
            if context.direction_artifact_id is None or launch_plan.direction_artifact_id != context.direction_artifact_id:
                raise ValueError("marketing launch plan requires the exact confirmed direction")
            if context.launch_topic_seed_id not in {seed.seed_id for seed in launch_plan.topic_seeds}:
                raise ValueError("marketing launch plan topic seed is unavailable")
            if context.direction_artifact_id is not None and context.direction_artifact_id not in {parent.artifact_id for parent in launch_artifact.parents}:
                raise ValueError("marketing launch plan is missing its exact direction parent")
            selected[launch_artifact.artifact_id] = launch_artifact

        if context.topic_proposal_artifact_id is not None:
            proposal_artifact = require(context.topic_proposal_artifact_id, label="topic proposal")
            if proposal_artifact.artifact_type != "topic_proposal" or proposal_artifact.logical_account != binding.logical_account:
                raise ValueError("marketing topic proposal artifact scope does not match binding")
            TopicProposal.model_validate(proposal_artifact.payload)
            review_frame_ids = {parent.artifact_id for parent in proposal_artifact.parents if require(parent.artifact_id, label="proposal parent").artifact_type == "interpretation_frame"}
            if context.frame_artifact_id not in review_frame_ids:
                if context.topic_proposal_artifact_id not in frame_parent_ids or frame.referents.get("approved_topic_proposal") != context.topic_proposal_artifact_id:
                    raise ValueError("marketing topic proposal is missing its exact approval frame parent")
                for review_frame_id in review_frame_ids:
                    review_frame_artifact = require(review_frame_id, label="review frame")
                    review_frame = InterpretationFrame.model_validate(review_frame_artifact.payload)
                    if review_frame_artifact.logical_account != binding.logical_account or review_frame.position_ref != binding.position_ref or review_frame.speech_act.value != "signal_review":
                        raise ValueError("topic review frame does not match marketing scope")
                    selected[review_frame_id] = review_frame_artifact
                if not review_frame_ids:
                    raise ValueError("topic proposal is missing its review frame")
            selected[proposal_artifact.artifact_id] = proposal_artifact
            proposal = TopicProposal.model_validate(proposal_artifact.payload)
            for evidence_id in proposal.evidence_artifact_ids:
                evidence = require(evidence_id, label="topic evidence")
                if evidence.logical_account != binding.logical_account:
                    raise ValueError("marketing topic evidence account does not match binding")
                selected[evidence.artifact_id] = evidence

        if context.direction_artifact_id is not None:
            current_direction = select_current_account_direction(rows, logical_account=binding.logical_account)
            if current_direction is None or current_direction.direction_artifact.artifact_id != context.direction_artifact_id:
                raise ValueError("marketing direction is not the exact current direction")
            if current_direction.direction_artifact.version != current_direction.direction.revision_number:
                raise ValueError("marketing direction envelope version does not match revision")

        if context.topic_proposal_artifact_id is not None:
            proposal = TopicProposal.model_validate(selected[context.topic_proposal_artifact_id].payload)
            if proposal.requires_user_confirmation and not (frame.status == "confirmed" and frame.speech_act.value == "approve" and frame.expected_artifact.value in {"topic_brief", "message_plan", "base_draft"}):
                raise ValueError("topic proposal requires an explicit approval frame before content delivery")

        return selected

    @staticmethod
    def _parent_refs(artifacts: Mapping[str, ArtifactEnvelope], ids: Sequence[str]) -> tuple[ArtifactParentRef, ...]:
        return tuple(artifacts[artifact_id].to_parent_ref() for artifact_id in dict.fromkeys(ids) if artifact_id in artifacts)

    def _build_bundle(
        self,
        *,
        business: BusinessContext,
        audience: AudienceContext,
        opportunity: ContentOpportunity,
        signals: tuple[TrendSignal, ...],
        content_map: Any,
        run_id: str,
        direction_artifact: ArtifactEnvelope | None,
    ) -> ContentIntelligenceBundle:
        if self.content_bundle is not None:
            return self.content_bundle
        map_root, map_promise = _map_hint(content_map)
        if direction_artifact is not None:
            direction = AccountDirectionVersion.model_validate(direction_artifact.payload)
            direction_root = account_direction_content_root(direction.selected_option)
            map_root = direction_root
        map_root = map_root or business.name
        record_id = f"marketing-record-{run_id}"
        source_items = [
            SourceItem(
                source_id="marketing-business",
                kind="marketing_context",
                content=(f"{business.name}：{business.promise}；Offer：{business.offer or '未明确'}；受众：{audience.primary}，需求：{audience.need}；场景：{audience.situation or audience.behavior or '未明确'}"),
                title=business.name,
            )
        ]
        source_items.extend(SourceItem(source_id=f"trend-{index}", kind="trend_signal", content=signal.signal, title=signal.title) for index, signal in enumerate(signals))
        record = ComprehensionRecord(
            record_id=record_id,
            subject_expression=business.name,
            sources=tuple(source_items),
        )
        world = ContentWorldView(
            record_id=record_id,
            source_object=business.name,
            content_entry=opportunity.title,
            content_root=map_root,
            root_rationale="营销运行上下文提供的候选内容根，等待内容证据继续校正。",
            editorial_promise=map_promise,
        )
        path = ContentPath(
            path_id=f"marketing-path-{run_id}",
            steps=(
                ContentPathStep(
                    from_label=map_root,
                    relation="从营销岗位请求进入一个可验证选题",
                    to_label=opportunity.title,
                    status="candidate",
                    verification_needed=True,
                ),
            ),
            rationale=opportunity.rationale,
        )
        topic = TopicBrief(
            record_id=record_id,
            content_map_version_id=world.content_map_version_id(),
            question=opportunity.title,
            central_claim=opportunity.rationale,
            mechanism=opportunity.angle,
            counterpoint="当前内容仍需真实证据和发布反馈校正。",
            path=path,
        )
        return ContentIntelligenceBundle(record=record, content_world=world, topic_brief=topic)

    @staticmethod
    def _build_delivery(*, bundle: ContentIntelligenceBundle, draft: ContentDraft, audience: AudienceContext) -> ShootingDelivery:
        topic = bundle.topic_brief
        if topic is None:
            raise ValueError("marketing content lineage requires a topic brief")
        plan_id = (
            "marketing-message-"
            + _digest(
                {
                    "record_id": bundle.record.record_id,
                    "draft": draft.model_dump(mode="json"),
                    "audience": audience.model_dump(mode="json"),
                }
            )[:32]
        )
        message = MessagePlan(
            message_plan_id=plan_id,
            record_id=bundle.record.record_id,
            topic_title=draft.title,
            focal_subject=audience.primary,
            concrete_event_or_question=draft.title,
            account_position="围绕已绑定营销岗位的业务承诺形成可验证表达。",
            account_position_basis=bundle.record.subject_expression,
            point_of_view=draft.body,
            entry_point=draft.title,
            telling_lens="从受众需求进入业务承诺。",
            audience_question=audience.need,
            information_order="先提出问题，再说明行动和边界。",
            payoff=draft.call_to_action,
            opening=draft.body,
            message_beats=(draft.body,),
            closing=draft.call_to_action,
            evidence_refs=topic.evidence_refs,
            limitations=topic.limitations,
            unknown_refs=topic.unknown_refs,
            research_needed=topic.research_needed,
        )
        return ShootingDelivery(
            message_plan=message,
            base_draft=BaseDraft(
                draft_id="marketing-draft-" + _digest({"message_plan_id": plan_id, "text": draft.body})[:32],
                message_plan_id=plan_id,
                text=draft.body,
            ),
        )

    @staticmethod
    def _bound_run_id(
        *,
        context: MarketingRunContext,
        business: BusinessContext,
        audience: AudienceContext,
        opportunity: ContentOpportunity,
        draft: ContentDraft,
        signals: tuple[TrendSignal, ...],
    ) -> str:
        return (
            "marketing-run-"
            + _digest(
                {
                    "context": context.model_dump(mode="json"),
                    "business": business.model_dump(mode="json"),
                    "audience": audience.model_dump(mode="json"),
                    "opportunity": opportunity.model_dump(mode="json"),
                    "draft": draft.model_dump(mode="json"),
                    "signals": [signal.model_dump(mode="json") for signal in signals],
                }
            )[:32]
        )

    async def _seal_content_lineage(
        self,
        *,
        context: MarketingRunContext,
        artifacts: Mapping[str, ArtifactEnvelope],
        direction_artifact: ArtifactEnvelope | None,
        launch_plan_artifact: ArtifactEnvelope | None,
        topic_proposal_artifact: ArtifactEnvelope | None,
        business: BusinessContext,
        audience: AudienceContext,
        opportunity: ContentOpportunity,
        draft: ContentDraft,
        signals: tuple[TrendSignal, ...],
        content_map: Any,
        run_id: str,
        signal_window: SignalWindow | None,
    ) -> Any:
        if self.repository is None:
            raise ValueError("content lineage requires an artifact repository")
        bundle = self._build_bundle(
            business=business,
            audience=audience,
            opportunity=opportunity,
            signals=signals,
            content_map=content_map,
            run_id=run_id,
            direction_artifact=direction_artifact,
        )
        delivery = self.delivery or self._build_delivery(bundle=bundle, draft=draft, audience=audience)
        evidence_ids = [context.frame_artifact_id, *context.subject_artifact_ids]
        if topic_proposal_artifact is not None:
            evidence_ids.append(topic_proposal_artifact.artifact_id)
        if context.launch_plan_artifact_id is not None:
            evidence_ids.append(context.launch_plan_artifact_id)
        if topic_proposal_artifact is not None:
            proposal = TopicProposal.model_validate(topic_proposal_artifact.payload)
            evidence_ids.extend(proposal.evidence_artifact_ids)
        evidence_ids = list(dict.fromkeys(evidence_ids))
        if signals and not any(artifacts.get(evidence_id, None) is not None and artifacts[evidence_id].artifact_type == "signal_snapshot" for evidence_id in evidence_ids):
            if bundle.topic_brief is not None:
                bundle = bundle.model_copy(update={"topic_brief": bundle.topic_brief.model_copy(update={"limitations": (*bundle.topic_brief.limitations, "supplied signals have no persisted snapshot evidence")})})
                delivery = self.delivery or self._build_delivery(bundle=bundle, draft=draft, audience=audience)
        for evidence_id in evidence_ids:
            evidence = artifacts.get(evidence_id)
            if evidence is None:
                continue
            if evidence.artifact_type == "signal_snapshot":
                evidence_frame_id = evidence.payload.get("frame_artifact_id")
                if evidence_frame_id != context.frame_artifact_id:
                    if topic_proposal_artifact is None or evidence_frame_id not in artifacts or evidence_frame_id not in {p.artifact_id for p in topic_proposal_artifact.parents}:
                        raise ValueError("signal snapshot does not belong to the exact marketing frame")
                if signal_window is not None:
                    stored_window = SignalWindow.model_validate(evidence.payload.get("window", {}))
                    if stored_window != signal_window:
                        raise ValueError("signal snapshot falls outside the requested signal window")
        sealed = seal_content_run_artifacts(
            project=context.binding.project,
            bundle=bundle,
            delivery=delivery,
            created_at=datetime.now(UTC),
            source_thread_id="marketing-loop",
            source_run_id=run_id,
            logical_account=context.binding.logical_account,
            reading_parents=self._parent_refs(artifacts, evidence_ids),
            account_direction_artifact=direction_artifact,
            launch_plan_artifact=launch_plan_artifact,
            launch_topic_seed_id=context.launch_topic_seed_id,
        )
        for artifact in sealed.storage_order():
            await self.repository.put_artifact(artifact)
        return sealed

    async def _record_feedback(
        self,
        *,
        context: MarketingRunContext,
        artifacts: Mapping[str, ArtifactEnvelope],
        run_id: str,
        feedback: MarketingFeedback,
    ) -> str:
        assert self.repository is not None
        artifact = ArtifactEnvelope.seal(
            project=context.binding.project,
            logical_account=context.binding.logical_account,
            artifact_type="marketing_feedback",
            version=1,
            payload={"run_id": run_id, "feedback": feedback.model_dump(mode="json")},
            parents=self._parent_refs(artifacts, (context.frame_artifact_id, *context.subject_artifact_ids, *(tuple(item for item in (context.direction_artifact_id, context.topic_proposal_artifact_id) if item is not None)))),
            created_at=datetime.now(UTC),
            source_thread_id="marketing-loop",
            source_run_id=run_id,
        )
        stored = await self.repository.put_artifact(artifact)
        return stored.artifact_id

    @staticmethod
    async def _resolve(value: Any) -> Any:
        return await value if inspect.isawaitable(value) else value


__all__ = [
    "AudienceAdapter",
    "AudienceContext",
    "BusinessContext",
    "BusinessContextAdapter",
    "ContentDraft",
    "ContentEvaluator",
    "ContentEvaluation",
    "ContentGenerator",
    "ContentOpportunity",
    "DefaultContentEvaluator",
    "DefaultContentGenerator",
    "FeedbackStore",
    "InMemoryFeedbackStore",
    "InputAudienceAdapter",
    "InputBusinessContextAdapter",
    "InputTrendAdapter",
    "MarketingFeedback",
    "MarketingLoop",
    "MarketingRunContext",
    "MarketingRun",
    "MarketingRunStatus",
    "SalesHandoff",
    "TrendAdapter",
    "TrendSignal",
]
