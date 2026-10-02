"""Commit Lead-authored work through the native marketing content lifecycle."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from langchain_core.tools import tool
from pydantic import BaseModel, ConfigDict, Field

from deerflow.agent_work.meaning import SpeechAct
from deerflow.incubation.contracts import ArtifactEnvelope
from deerflow.marketing import InputAudienceAdapter, InputBusinessContextAdapter, InputTrendAdapter, MarketingLoop, MarketingRunContext
from deerflow.marketing.loop import ContentDraft, ContentEvaluation, ContentOpportunity, MarketingRun
from deerflow.tools.builtins.marketing_work_support import latest_user, message_ref, native_outputs_before, require_create_request, resolve_topic_approval, visible_reply_before
from deerflow.tools.builtins.marketing_work_tool import resolve_marketing_work
from deerflow.tools.types import Runtime
from deerflow.utils.messages import get_original_user_content_text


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
    accepts clear natural adoption of a recently displayed topic by title,
    displayed number or unambiguous "this one". Exact receipt commands remain
    compatible. Never publishes or confirms direction.
    """
    create_refs = require_create_request(runtime) if topic_proposal_artifact_id is None else {}
    work = await resolve_marketing_work(runtime, speech_act=SpeechAct.CREATE, objective="Save authored content and qualitative review")
    binding = work.position.binding
    route = work.audience.selected_route() if work.audience else None
    if route is None:
        raise ValueError("content delivery requires a selected audience route")
    parents = [work.require(i) for i in binding.subject_artifact_ids]
    parents.append(work.require(binding.audience_artifact_id, "account_audience_decision"))
    if binding.direction_artifact_id:
        parents.append(work.require(binding.direction_artifact_id, "account_direction_version"))
    frame = work.frame.model_copy(update={"referents": create_refs})
    if topic_proposal_artifact_id:
        proposal = work.require(topic_proposal_artifact_id, "topic_proposal")
        approval_refs = resolve_topic_approval(runtime, work, topic_proposal_artifact_id)
        frame = frame.model_copy(update={"speech_act": SpeechAct.APPROVE, "status": "confirmed", "referents": approval_refs})
        parents.append(proposal)
    authored_opportunity = ContentOpportunity(title=draft.title, angle=draft.body, rationale=draft.body)
    if developed_work_artifact_id:
        from deerflow.marketing.creative import DevelopedWork, _context

        creative = await _context(work.position, work.frame, "creative_developed_work")
        developed = creative.creative_parent(developed_work_artifact_id, "creative_developed_work")
        developed_work = DevelopedWork.model_validate(developed.payload["developed_work"])
        sources = [p for p in developed.parents if p.artifact_type == "creative_candidate"]
        if len(sources) != 1:
            raise ValueError("developed work requires one exact source candidate")
        candidate = creative.creative_parent(sources[0].artifact_id, "creative_candidate").payload["candidate"]
        if developed_work.source_candidate_id != candidate["candidate_id"] or developed_work.core_preserved != candidate["core"]:
            raise ValueError("developed work must preserve its exact candidate core")
        if draft.body != developed_work.revised_sample:
            raise ValueError("draft must preserve selected developed work exactly")
        parents.append(developed)
        authored_opportunity = ContentOpportunity(title=draft.title, angle=developed_work.core_preserved, rationale=candidate["rationale"], source_titles=(candidate["title"],))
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
        authored_opportunity=authored_opportunity,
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


@tool("record_marketing_feedback")
async def record_marketing_feedback_tool(runtime: Runtime, authored_work_artifact_id: str) -> dict:
    """Record the latest real user's feedback on an exact previously delivered work.

    The server reads the original user words and verified delivery receipt;
    callers cannot supply a rating or substitute model review text. This records
    feedback only, creates no new draft, and is unavailable to background runs.
    """
    if (runtime.context or {}).get("non_interactive"):
        raise ValueError("background marketing cannot record user feedback")
    user_index, user, text = latest_user(runtime)
    display_index, _, displayed = visible_reply_before(runtime, user_index)
    work = await resolve_marketing_work(runtime)
    artifact = work.require(authored_work_artifact_id, "marketing_authored_work")
    delivered = MarketingRun.model_validate(artifact.payload["run"])
    context = delivered.context
    if context is None or (context.binding.project, context.binding.logical_account, context.binding.position_ref) != (work.position.binding.project, work.position.binding.logical_account, work.position.binding.position_ref):
        raise ValueError("feedback delivery scope does not match the server scope")
    delivery_seen = False
    for output in native_outputs_before(runtime, display_index, {"run_marketing_loop"}):
        if output.get("authored_work_artifact_id") != authored_work_artifact_id:
            continue
        if output.get("run_id") == delivered.run_id and output.get("draft") == delivered.draft.model_dump(mode="json"):
            delivery_seen = True
        break
    if not delivery_seen or not (delivered.draft.title in displayed or delivered.draft.body.strip() in displayed):
        raise ValueError("feedback requires an actual delivered work receipt and visible draft")
    if not (delivered.draft.title in text or re.search(r"这(?:版|篇|稿)|开头|结尾|正文|文案|稿子|标题|节奏|表达|喜欢|满意|反馈", text) or text in {"很好", "不错", "不好", "不行"}):
        raise ValueError("latest real user message does not identify feedback on the delivered work")
    parents = [artifact, work.require(context.frame_artifact_id, "interpretation_frame"), *(work.require(i) for i in context.subject_artifact_ids)]
    parent_ids = {p.artifact_id for p in artifact.parents}
    if not {context.frame_artifact_id, *context.subject_artifact_ids, *delivered.content_artifact_ids}.issubset(parent_ids):
        raise ValueError("feedback delivery is missing exact content and subject parents")
    content = [work.require(i) for i in delivered.content_artifact_ids]
    if not {"topic_brief", "message_plan", "draft_version"}.issubset({a.artifact_type for a in content}):
        raise ValueError("feedback requires a delivered formal content chain")
    source = get_original_user_content_text(user.content, user.additional_kwargs)
    if not source.strip() or len(source) > 8000:
        raise ValueError("user feedback must contain one to 8000 characters")
    feedback = ArtifactEnvelope.seal(
        project=context.binding.project,
        logical_account=context.binding.logical_account,
        artifact_type="marketing_feedback",
        version=1,
        payload={"run_id": delivered.run_id, "authored_work_artifact_id": artifact.artifact_id, "feedback_kind": "user_observation", "source_user_text": source, "source_message_ref": message_ref(user, user_index)},
        parents=tuple({a.artifact_id: a.to_parent_ref() for a in parents}.values()),
        created_at=datetime.now(UTC),
        source_thread_id=work.frame.source_message_ref[:64],
        source_run_id=work.frame.frame_id,
    )
    stored = await work.position.repository.put_artifact(feedback)
    return {"artifact_id": stored.artifact_id, "run_id": delivered.run_id, "feedback_kind": "user_observation"}


__all__ = ["marketing_loop_tool", "record_marketing_feedback_tool"]
