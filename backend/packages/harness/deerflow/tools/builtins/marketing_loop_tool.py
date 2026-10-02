"""Commit Lead-authored work through the native marketing content lifecycle."""

from __future__ import annotations

from datetime import UTC, datetime

from langchain_core.tools import tool
from pydantic import BaseModel, ConfigDict, Field

from deerflow.agent_work.meaning import SpeechAct
from deerflow.incubation.contracts import ArtifactEnvelope
from deerflow.marketing import InputAudienceAdapter, InputBusinessContextAdapter, InputTrendAdapter, MarketingLoop, MarketingRunContext
from deerflow.marketing.loop import ContentDraft, ContentEvaluation
from deerflow.tools.builtins.marketing_position_tool import _latest_real_user_text
from deerflow.tools.builtins.marketing_work_tool import resolve_marketing_work
from deerflow.tools.types import Runtime


class QualitativeReview(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    reasoning: str = Field(min_length=1, max_length=8000)
    strengths: list[str] = Field(max_length=24)
    risks: list[str] = Field(max_length=24)


class _AuthoredDraft:
    def __init__(self, draft):
        self.draft = draft

    async def generate(self, **kwargs):
        return self.draft


class _AuthoredReview:
    def __init__(self, review):
        self.review = review

    async def evaluate(self, **kwargs):
        return ContentEvaluation(score=None, strengths=tuple(self.review.strengths), risks=tuple(self.review.risks), reasoning=self.review.reasoning, review_method="lead_qualitative")


@tool("run_marketing_loop")
async def marketing_loop_tool(runtime: Runtime, draft: ContentDraft, review: QualitativeReview, topic_proposal_artifact_id: str | None = None, developed_work_artifact_id: str | None = None) -> dict:
    """Save authored prose and qualitative review under server-resolved facts.

    Optional developed work must match draft body exactly. A topic proposal
    requires the latest user message '批准选题 <artifact_id>' (or
    'approve topic <artifact_id>'). Never publishes or confirms direction.
    """
    work = await resolve_marketing_work(runtime, speech_act=SpeechAct.CREATE, objective="Save authored content and qualitative review")
    binding = work.position.binding
    route = work.audience.selected_route() if work.audience else None
    if route is None:
        raise ValueError("content delivery requires a selected audience route")
    parents = [work.require(i) for i in binding.subject_artifact_ids]
    parents.append(work.require(binding.audience_artifact_id, "account_audience_decision"))
    if binding.direction_artifact_id:
        parents.append(work.require(binding.direction_artifact_id, "account_direction_version"))
    frame = work.frame
    if topic_proposal_artifact_id:
        proposal = work.require(topic_proposal_artifact_id, "topic_proposal")
        user_text = _latest_real_user_text(runtime)
        if user_text not in {f"批准选题 {topic_proposal_artifact_id}", f"approve topic {topic_proposal_artifact_id}"}:
            raise ValueError("topic proposal requires exact latest user approval")
        frame = frame.model_copy(update={"speech_act": SpeechAct.APPROVE, "status": "confirmed", "referents": {"approved_topic_proposal": topic_proposal_artifact_id}})
        parents.append(proposal)
    if developed_work_artifact_id:
        from deerflow.marketing.creative import _context

        creative = await _context(work.position, work.frame, "creative_developed_work")
        developed = creative.creative_parent(developed_work_artifact_id, "creative_developed_work")
        if draft.body != developed.payload["developed_work"]["revised_sample"]:
            raise ValueError("draft must preserve selected developed work exactly")
        parents.append(developed)
    frame_artifact = ArtifactEnvelope.seal(
        project=binding.project,
        logical_account=binding.logical_account,
        artifact_type="interpretation_frame",
        version=frame.revision,
        payload=frame.model_dump(mode="json"),
        parents=tuple({a.artifact_id: a.to_parent_ref() for a in parents}.values()),
        created_at=datetime.now(UTC),
        source_thread_id=frame.source_message_ref[:64],
        source_run_id=frame.frame_id,
    )
    await work.position.repository.put_artifact(frame_artifact)
    context = MarketingRunContext(
        binding=binding, frame_artifact_id=frame_artifact.artifact_id, subject_artifact_ids=binding.subject_artifact_ids, direction_artifact_id=binding.direction_artifact_id, topic_proposal_artifact_id=topic_proposal_artifact_id
    )
    loop = MarketingLoop(
        business=InputBusinessContextAdapter({"name": work.subject.subject_expression, "promise": "; ".join(work.subject.business_facts), "evidence": work.subject.business_facts}),
        audience=InputAudienceAdapter({"primary": route.content_audience, "need": route.target_need}),
        trends=InputTrendAdapter([]),
        generator=_AuthoredDraft(draft),
        evaluator=_AuthoredReview(review),
        repository=work.position.repository,
    )
    result = await loop.run(context=context)
    outputs = await work.position.repository.list_artifacts(binding.project, logical_account=binding.logical_account)
    parents.extend(a for a in outputs if a.artifact_id in result.content_artifact_ids)
    receipt = ArtifactEnvelope.seal(
        project=binding.project,
        logical_account=binding.logical_account,
        artifact_type="marketing_authored_work",
        version=1,
        payload={"run": result.model_dump(mode="json"), "qualitative_review": review.model_dump(mode="json")},
        parents=tuple({a.artifact_id: a.to_parent_ref() for a in [frame_artifact, *parents]}.values()),
        created_at=datetime.now(UTC),
        source_thread_id=frame.source_message_ref[:64],
        source_run_id=result.run_id,
    )
    await work.position.repository.put_artifact(receipt)
    return {**result.model_dump(mode="json"), "authored_work_artifact_id": receipt.artifact_id}


__all__ = ["marketing_loop_tool"]
