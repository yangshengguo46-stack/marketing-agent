from __future__ import annotations

import hashlib
import json
import re
from typing import Annotated, Any

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import Field, StringConstraints, field_validator, model_validator

from deerflow.content_intelligence.analyzer import _invoke_structured
from deerflow.content_intelligence.contracts import (
    BasisRef,
    ContentIntelligenceBundle,
    ContractModel,
    NonEmptyStr,
)
from deerflow.content_intelligence.research import ResearchEditorialContext
from deerflow.incubation.judgment import IncubationJudgment

MessageBeats = Annotated[tuple[NonEmptyStr, ...], Field(min_length=1)]

_LATIN_NAMED_TOKEN_RE = re.compile(r"(?<![A-Za-zÀ-ÖØ-öø-ÿ0-9])(?:[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'’.-]{2,}|[A-Z]{2,})(?![A-Za-zÀ-ÖØ-öø-ÿ0-9])")
_NUMBER_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])\d+(?:[.,]\d+)*(?![A-Za-z0-9])")
_INTRODUCED_NAME_RE = re.compile(r"(?:名叫|名为|叫作|叫做)\s*[‘’“”\"']?([\u4e00-\u9fff·]{2,10}|[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+(?:\s+[A-ZÀ-ÖØ-Þ][A-Za-zÀ-ÖØ-öø-ÿ'’.-]+){0,4})")
_CYRILLIC_TOKEN_RE = re.compile(r"[\u0400-\u04ff]{2,}")
_UNSUPPORTED_USER_EXPERIENCE_RE = re.compile(
    r"(?:我|我们)(?:亲自|曾经|经常|实际|长期)?(?:见过|遇到过|接触过|经手过|卖过|做过|服务过)"
    r"|(?:我|我们)(?:的)?(?:客户|门店|店里|工厂|诊所|团队|库存|案例|素材)"
    r"|[\u4e00-\u9fff]{0,16}(?:待|干|做)久了你就(?:会)?(?:知道|明白|发现)"
)
_ABSOLUTE_CLAIM_MARKERS = (
    "全球最贵",
    "价格的最顶端",
    "最贵",
    "唯一",
    "总是",
    "从不",
    "绝对",
    "必然",
    "只属于",
)


class MessagePlanDraft(ContractModel):
    topic_title: NonEmptyStr
    focal_subject: NonEmptyStr
    context: NonEmptyStr | None = None
    concrete_event_or_question: NonEmptyStr
    account_position: NonEmptyStr
    point_of_view: NonEmptyStr
    entry_point: NonEmptyStr
    telling_lens: NonEmptyStr
    audience_question: NonEmptyStr
    information_order: NonEmptyStr
    payoff: NonEmptyStr
    opening: NonEmptyStr
    message_beats: MessageBeats
    closing: NonEmptyStr
    limitations: tuple[NonEmptyStr, ...] = ()
    unknowns: tuple[NonEmptyStr, ...] = ()

    @field_validator("context", mode="before")
    @classmethod
    def normalize_explicit_json_null_literal(cls, value: object) -> object:
        if isinstance(value, str) and value.strip() == "null":
            return None
        return value

    def bind(
        self,
        *,
        bundle: ContentIntelligenceBundle,
        account_position_basis: str,
    ) -> ShootingDelivery:
        return _bind_message_plan_draft(
            self,
            bundle=bundle,
            account_position_basis=account_position_basis,
        )


class MessagePlan(ContractModel):
    message_plan_id: NonEmptyStr
    record_id: NonEmptyStr
    topic_title: NonEmptyStr
    focal_subject: NonEmptyStr
    context: NonEmptyStr | None = None
    concrete_event_or_question: NonEmptyStr
    account_position: NonEmptyStr
    account_position_basis: NonEmptyStr
    point_of_view: NonEmptyStr
    entry_point: NonEmptyStr
    telling_lens: NonEmptyStr
    audience_question: NonEmptyStr
    information_order: NonEmptyStr
    payoff: NonEmptyStr
    opening: NonEmptyStr
    message_beats: MessageBeats
    closing: NonEmptyStr
    evidence_refs: tuple[BasisRef, ...] = ()
    limitations: tuple[NonEmptyStr, ...] = ()
    unknown_refs: tuple[NonEmptyStr, ...] = ()
    research_needed: tuple[NonEmptyStr, ...] = ()


class BaseDraft(ContractModel):
    draft_id: NonEmptyStr
    message_plan_id: NonEmptyStr
    text: Annotated[str, StringConstraints(strip_whitespace=False, min_length=1, pattern=r"\S")]


class ShootingDelivery(ContractModel):
    message_plan: MessagePlan
    base_draft: BaseDraft

    @model_validator(mode="after")
    def bind_base_draft_to_plan(self) -> ShootingDelivery:
        if self.base_draft.message_plan_id != self.message_plan.message_plan_id:
            raise ValueError("base draft must bind to the same message plan")
        return self


class DeliveryFactBoundaryError(ValueError):
    """The delivery added named, numeric, or absolute details absent from its evidence ledger."""


def _bind_message_plan_draft(
    draft: MessagePlanDraft,
    *,
    bundle: ContentIntelligenceBundle,
    account_position_basis: str,
) -> ShootingDelivery:
    topic = bundle.topic_brief
    if topic is None:
        raise ValueError("shooting delivery requires an evidence-bound topic brief")
    treatment_fingerprint = json.dumps(
        draft.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    message_plan_id = _stable_id(
        "message-plan",
        bundle.record.record_id,
        topic.path.path_id,
        treatment_fingerprint,
    )
    message_plan = MessagePlan(
        message_plan_id=message_plan_id,
        record_id=bundle.record.record_id,
        **draft.model_dump(exclude={"account_position", "limitations", "unknowns"}),
        account_position=account_position_basis,
        account_position_basis=account_position_basis,
        evidence_refs=topic.evidence_refs,
        limitations=tuple(dict.fromkeys((*topic.limitations, *draft.limitations))),
        unknown_refs=topic.unknown_refs,
        research_needed=topic.research_needed,
    )
    base_text = "\n\n".join((draft.opening, *draft.message_beats, draft.closing))
    return ShootingDelivery(
        message_plan=message_plan,
        base_draft=BaseDraft(
            draft_id=_stable_id("base-draft", message_plan_id, base_text),
            message_plan_id=message_plan_id,
            text=base_text,
        ),
    )


SHOOTING_DELIVERY_SYSTEM_PROMPT = """<content_intelligence_delivery>
你是 TopicBrief 之后的内容交付编辑。语义理解和候选内容地图已经完成；地图给出可研究的内容机会，TopicBrief 才是今天从地图中选出的具体一题。若输入含当前账号孵化判断，它才负责长期定位、受众与人设。

- 不得重新选择内容根、更换 TopicBrief 的具体问题，也不得把地图重新扩写成百科全书。
- 讲述方案必须兑现账号长期承诺并服从稳定观察方法，但不得把这两句话生硬复述进正文。当前热点只能增加这条内容的当日入口，不能让成稿脱离地图路径。
- 你的任务是将已经选定并取证的一条内容，收敛成今天可以继续制作的具体方案。
- 输入有已封存的叙事骨架时，它是这条基础文案的故事主脊；保留主角、目标、阻碍、行动或选择、代价与结果变化，不得把它压平成抽象说理。
- 叙事基础文案要先让观众看到人如何行动、如何遇阻、如何选择以及关系或处境如何变化，再从变化中显出 TopicBrief 的道理；不要开场先宣布道理，再用人物作例子。
- 叙事时 opening 和 message_beats 必须按发生顺序推进具体事件，不得用“先看、再看、这说明、所以”把故事改写成案例分析；道理留到人物选择已产生结果后再点破。
- 只能写证据或题设支持的动作、话语、心理与因果；不得把“接收者第一反应”、“他心里怎么想”或单一因果写成已知事实。证据不足时保留悬问或限定语。
- TopicBrief 中的中心判断、机制和反面边界默认是账号的解释或创意判断，不是人物证词。除非观察记录直接支持，不得写成人物本人说过、判断过或出于某种动机；用“在这个账号看来”“可以看作”或“更值得追问的是”明确归因。
- “不是 A 而是 B”这类排他性心理或因果判断必须有直接证据；若只是把不同观察连成一种解释，应改成非排他的有限判断，并保留其他可能性。
- 没有叙事骨架时不得硬编主角、冲突或结局；说明、比较、知识或历史梳理可以用非叙事结构。
- message_plan 必须说清：谁在什么情境下遇到了什么具体事情或问题，账号从用户的真实立场给出什么明确观点。
- focal_subject 是这条内容中真正被讲述的人、群体或具体对象；不得用“某些人”、“相关人群”等空话代替。
- context 描述内容世界里的时间、地点、场合或处境，只在它真正影响这件事时填写；不得填写来源名称、资料年代、检索过程，也不得为了对称强行补齐。
- concrete_event_or_question 必须是一件可讲清的事、一个可回答的具体问题或一个可观察的行为，不得使用“品类与文化”、“某物的多元价值”一类宽泛方向。
- account_position 只能由用户原话或已确认账号路线中的人设支持。可以使用从业者、经营者或当事人的观察视角，但不得补造年限、客户案例、业绩、资质或专业能力，不得冒充用户没有声明的身份。
- 输入若包含孵化判断，可以用其中的定位、受众和人设假设校准观察立场与解释重点；这些仍是假设，不是事实，不得更换选题、补造素材或写入新的事实断言。
- 账号级表现形式只描述长期可持续的表达方向，不能在这里强迫本条采用口播、短剧、图文或出镜；本层仍输出形式无关的基础文案。
- 用户身份只决定观察角度，不要求把用户的店铺、职业或商品写进正文；不得冒充医生、律师、历史学者或其他身份。
- point_of_view 必须是一句可被辩认的明确判断，但不得超出 TopicBrief 的中心判断、机制、反面边界和已读证据。用户立场只决定观察角度，不能替代事实证据。
- entry_point 必须说明从哪个具体事实、人物、物件、场面或问题切入；选择一个主入口，让观众立刻进入这条内容，不要把多个来源和背景资料并列成目录。
- telling_lens 必须选定一个连贯的讲述视角，例如跟着某个人、某件物、某段关系、一次变化或一组对照观察整件事。视角可以重新组织证据，不能发明证据或更换选题。
- audience_question 是观众在听完之前真正想追下去的问题。它可以形成诚实的信息差，但不能制造虚假悬念，也不能承诺输入证据无法兑现的答案。
- information_order 必须说明信息按什么顺序揭示，以及前一层理解如何引出后一层；不要把资料按百科目录平铺。
- payoff 必须回答 audience_question，并把观众带回 TopicBrief 的中心判断，形成一个比开头更多的新理解。
- topic_title 和 opening 可以有吸引力，但标题包装不能替代切入点、视角、证据推进和最终兑现。不得用“震惊、惊呆、不看后悔”等空壳词冒充内容强度。
- 来源名称本身不是内容。除非来源身份就是事件的一部分或某个断言必须就地归因，否则让证据约束事实并保留在参考资料中，不要把正文写成资料汇报。
- opening、message_beats 和 closing 共同构成表现形式之前的基础文案。都要写成可直接连起来表达的句子，不要写成“讲背景”、“分析原因”一类操作标签。不设固定段数、时长、镜头数、信息点数或发布配额。
- 基础文案只推进一条连贯的论证主线。证据用于支持这条主线，不要为了显得完整而穷尽所有资料、旁支和可能解释。
- opening、message_beats 和 closing 只能改写输入的具体问题、中心判断、作用机制、反面边界和已读观察。输入没有的人名、角色名称、仪式步骤、历史原因、数字或因果不得由常识补入；需要时写入 unknowns。
- 基础文案先把话说清，不预设用户必须口播、演短剧、出镜或拥有某种素材。
- 业务身份不等于拥有拍摄素材、客户案例、店内空间、库存或可出镜人员。项目主体原话只能证明用户做什么；资源未被用户或正式证据明示时，不得把它写成已有条件。
- “我是做什么的”只提供观察立场，不得改写成用户做久了、见过、经手过、拥有客户案例或掌握鉴定能力等经验事实。
- 对医疗、法律、金融、健康或其他高风险事实，只能沿已给证据表达；证据不足时保留为问题或未知，不得写成确定建议。
- 不补造数据、历史细节、具体人名、用户经历、拍摄素材或经营结果。未请求时不加销售话术、商业回桥、发布节奏或投流方案。
- 不得因为用户从事商业经营，就把 closing 写成购买、成交、市场、客户或“消费者为什么买单”。立场负责观察，收束只回到这条内容的判断。

只返回结构化合同。
</content_intelligence_delivery>"""


async def synthesize_shooting_delivery(
    bundle: ContentIntelligenceBundle,
    *,
    user_request: str,
    model: Any,
    runnable_config: dict[str, Any] | None = None,
    incubation_judgment: IncubationJudgment | None = None,
    editorial_context: ResearchEditorialContext | None = None,
) -> ShootingDelivery | None:
    """Translate one evidence-bound topic into a concrete, format-neutral delivery."""

    topic = bundle.topic_brief
    world = bundle.content_world
    if topic is None or world is None or world.content_root is None:
        return None
    if incubation_judgment is not None and incubation_judgment.content_map_version_id != world.content_map_version_id():
        raise ValueError("incubation judgment must match the frozen content world")

    messages = (
        SystemMessage(content=SHOOTING_DELIVERY_SYSTEM_PROMPT),
        HumanMessage(
            content=_render_delivery_input(
                bundle,
                user_request=user_request,
                incubation_judgment=incubation_judgment,
                editorial_context=editorial_context,
            )
        ),
    )
    draft = await _invoke_structured(
        model,
        MessagePlanDraft,
        messages,
        runnable_config=runnable_config,
        include_raw=True,
        container_fields={"message_beats", "limitations", "unknowns"},
    )
    unsupported_details = _unsupported_delivery_details(
        draft,
        bundle=bundle,
        user_request=user_request,
    )
    if unsupported_details:
        repair_payload = {
            "contract_error": "The draft introduced factual specifics absent from the supplied fact ledger.",
            "unsupported_details": unsupported_details,
            "repair_instruction": (
                "Return one corrected MessagePlanDraft for the same topic. Remove or generalize every listed detail; "
                "do not replace it with another name, number, ranking, absolute claim, event, or fact from model memory. "
                "Use only the supplied user statement, TopicBrief, and evidence observations. Preserve unknowns and "
                "do not change the content root, topic, or central claim."
            ),
        }
        draft = await _invoke_structured(
            model,
            MessagePlanDraft,
            (*messages, HumanMessage(content=json.dumps(repair_payload, ensure_ascii=False, indent=2))),
            runnable_config=runnable_config,
            include_raw=True,
            container_fields={"message_beats", "limitations", "unknowns"},
        )
        remaining_details = _unsupported_delivery_details(
            draft,
            bundle=bundle,
            user_request=user_request,
        )
        if remaining_details:
            raise DeliveryFactBoundaryError("delivery still contains unsupported factual specifics after one bounded repair: " + ", ".join(remaining_details))
    account_position_basis = bundle.record.subject_expression
    if editorial_context is not None and editorial_context.account_role is not None:
        account_position_basis = editorial_context.account_role
    elif incubation_judgment is not None and incubation_judgment.decision_status == "confirmed" and incubation_judgment.persona is not None:
        account_position_basis = incubation_judgment.persona.account_role
    return draft.bind(
        bundle=bundle,
        account_position_basis=account_position_basis,
    )


def _unsupported_delivery_details(
    draft: MessagePlanDraft,
    *,
    bundle: ContentIntelligenceBundle,
    user_request: str,
) -> tuple[str, ...]:
    """Catch high-signal evidence leakage without pretending to solve semantic fact checking."""

    fact_ledger = _delivery_fact_ledger(bundle, user_request=user_request)
    draft_text = "\n".join(_message_plan_text_values(draft))
    unsupported: list[str] = []

    allowed_latin_tokens = {item.casefold() for item in _LATIN_NAMED_TOKEN_RE.findall(fact_ledger)}
    for token in _LATIN_NAMED_TOKEN_RE.findall(draft_text):
        if token.casefold() not in allowed_latin_tokens:
            unsupported.append(token)

    allowed_numbers = set(_NUMBER_TOKEN_RE.findall(fact_ledger))
    evidenced_years = {int(token) for token in allowed_numbers if len(token) == 4 and token.isascii() and token.isdigit()}
    for match in _NUMBER_TOKEN_RE.finditer(draft_text):
        token = match.group(0)
        if token in allowed_numbers:
            continue
        if _is_implied_decade(
            token,
            following_text=draft_text[match.end() :],
            evidenced_years=evidenced_years,
        ):
            continue
        unsupported.append(token)

    for match in _INTRODUCED_NAME_RE.finditer(draft_text):
        candidate = match.group(1).strip()
        if candidate and candidate not in fact_ledger:
            unsupported.append(candidate)

    for marker in _ABSOLUTE_CLAIM_MARKERS:
        if marker in draft_text and marker not in fact_ledger:
            unsupported.append(marker)

    for match in _CYRILLIC_TOKEN_RE.finditer(draft_text):
        token = match.group(0)
        if token not in fact_ledger:
            unsupported.append(token)

    for match in _UNSUPPORTED_USER_EXPERIENCE_RE.finditer(draft_text):
        claim = match.group(0)
        if claim not in fact_ledger:
            unsupported.append(claim)

    return tuple(dict.fromkeys(unsupported))


def _is_implied_decade(
    token: str,
    *,
    following_text: str,
    evidenced_years: set[int],
) -> bool:
    """Accept a decade label only when an evidenced year entails that decade."""

    if len(token) != 4 or not token.isascii() or not token.isdigit():
        return False
    decade = int(token)
    if decade % 10 != 0 or re.match(r"\s*年代", following_text) is None:
        return False
    return any(year // 10 * 10 == decade for year in evidenced_years)


def _delivery_fact_ledger(
    bundle: ContentIntelligenceBundle,
    *,
    user_request: str,
) -> str:
    topic = bundle.topic_brief
    assert topic is not None
    referenced_observation_ids = {item.ref_id for item in topic.evidence_refs if item.kind == "observation"}
    observations = [observation.claim for observation in bundle.record.observations if observation.observation_id in referenced_observation_ids]
    return json.dumps(
        {
            "user_request": user_request,
            "project_subject_statement": bundle.record.subject_expression,
            "topic_brief": topic.model_dump(mode="json"),
            "evidence_observations": observations,
        },
        ensure_ascii=False,
        sort_keys=True,
    )


def _message_plan_text_values(draft: MessagePlanDraft) -> tuple[str, ...]:
    payload = draft.model_dump(mode="python")
    values: list[str] = []
    for value in payload.values():
        if isinstance(value, str):
            values.append(value)
        elif isinstance(value, tuple):
            values.extend(item for item in value if isinstance(item, str))
    return tuple(values)


def _render_delivery_input(
    bundle: ContentIntelligenceBundle,
    *,
    user_request: str,
    incubation_judgment: IncubationJudgment | None = None,
    editorial_context: ResearchEditorialContext | None = None,
) -> str:
    topic = bundle.topic_brief
    world = bundle.content_world
    assert topic is not None and world is not None and world.content_root is not None

    observations_by_id = {item.observation_id: item for item in bundle.record.observations}
    sources_by_id = {item.source_id: item for item in bundle.record.sources}
    evidence_observations = []
    source_ids: list[str] = []
    for evidence_ref in topic.evidence_refs:
        if evidence_ref.kind != "observation":
            continue
        observation = observations_by_id.get(evidence_ref.ref_id)
        if observation is None:
            continue
        evidence_observations.append(
            {
                "observation_id": observation.observation_id,
                "claim": observation.claim,
                "source_refs": observation.source_refs,
            }
        )
        for source_ref in observation.source_refs:
            if source_ref not in source_ids:
                source_ids.append(source_ref)

    payload = {
        "用户原话": user_request,
        "项目主体原话": bundle.record.subject_expression,
        "已冻结内容根": world.content_root,
        "账号长期承诺": world.editorial_promise,
        "持续观察方法": world.recurring_lens,
        "内容地图版本": world.content_map_version_id(),
        "已取证选题": {
            "具体问题": topic.question,
            "中心判断": topic.central_claim,
            "作用机制": topic.mechanism,
            "反面与边界": topic.counterpoint,
            "内容路径": [
                {
                    "from": step.from_label,
                    "relation": step.relation,
                    "to": step.to_label,
                }
                for step in topic.path.steps
            ],
            "证据限制": topic.limitations,
            "待研究": topic.research_needed,
        },
        "叙事骨架": (
            {
                "主角": topic.narrative_frame.protagonist,
                "具体目标": topic.narrative_frame.goal,
                "阻碍": topic.narrative_frame.obstacle,
                "行动或选择": topic.narrative_frame.action_or_choice,
                "失败或放弃的代价": topic.narrative_frame.stakes_or_consequence,
                "结果或变化": topic.narrative_frame.outcome_or_change,
                "证据引用": [item.model_dump(mode="json") for item in topic.narrative_frame.basis_refs],
                "限制": topic.narrative_frame.limitations,
            }
            if topic.narrative_frame is not None
            else None
        ),
        "已读观察": evidence_observations,
        "来源回执": [
            source.model_dump(
                mode="json",
                include={"source_id", "kind", "evidence_role", "title", "uri"},
                exclude_none=True,
            )
            for source_id in source_ids
            if (source := sources_by_id.get(source_id)) is not None
        ],
        "孵化判断": (_delivery_judgment_projection(incubation_judgment) if incubation_judgment is not None else None),
        "已确认账号方向": (editorial_context.model_dump(mode="json", exclude_none=True) if editorial_context is not None else None),
    }
    return "--- BEGIN SHOOTING DELIVERY INPUT ---\n" + json.dumps(payload, ensure_ascii=False, indent=2) + "\n--- END SHOOTING DELIVERY INPUT ---"


def _delivery_judgment_projection(
    judgment: IncubationJudgment,
) -> dict[str, object]:
    """Expose editorial hypotheses while keeping monetization out of the draft layer."""

    return {
        "定位": (judgment.positioning.model_dump(mode="json") if judgment.positioning is not None else None),
        "受众假设": (judgment.audience.model_dump(mode="json") if judgment.audience is not None else None),
        "人设判断": (judgment.persona.model_dump(mode="json") if judgment.persona is not None else None),
        "未知": judgment.unknowns,
    }


def render_shooting_delivery(
    bundle: ContentIntelligenceBundle,
    delivery: ShootingDelivery,
) -> str:
    topic = bundle.topic_brief
    world = bundle.content_world
    if topic is None or world is None or world.content_root is None:
        raise ValueError("shooting delivery is not bound to an evidence topic and content root")
    plan = delivery.message_plan
    if plan.record_id != bundle.record.record_id:
        raise ValueError("shooting delivery record does not match the content bundle")

    route = " → ".join(
        dict.fromkeys(
            (
                world.content_root,
                *(label for step in topic.path.steps for label in (step.from_label, step.to_label)),
            )
        )
    )
    lines = [
        "# 今日建议拍摄",
        "",
        f"## {plan.topic_title}",
        "",
        f"**内容路线：** {route}",
    ]
    lines.extend(
        (
            "",
            f"**谁：** {plan.focal_subject}",
        )
    )
    if plan.context is not None:
        lines.extend(("", f"**时间 / 场景：** {plan.context}"))
    lines.extend(
        (
            "",
            f"**发生什么：** {plan.concrete_event_or_question}",
            "",
            f"**账号观察立场：** {plan.account_position_basis}",
            "",
            f"**核心观点：** {plan.point_of_view}",
            "",
            f"**切入点：** {plan.entry_point}",
        )
    )
    lines.extend(
        (
            "",
            "## 基础文案",
            "",
            delivery.base_draft.text,
        )
    )

    boundary_items = tuple(dict.fromkeys((*plan.limitations, *plan.research_needed)))
    if boundary_items:
        lines.extend(("", f"**证据状态：** 存在 {len(boundary_items)} 项待补证边界，请在拍摄前逐项核对。"))

    unknowns_by_id = {item.unknown_id: item.question for item in bundle.record.unknowns}
    unknown_items = tuple(unknowns_by_id[ref] for ref in plan.unknown_refs if ref in unknowns_by_id)
    if unknown_items:
        lines.extend(("", f"**待确认：** 仍有 {len(unknown_items)} 项未知，请勿把它写成确定事实。"))

    citations = _topic_citations(bundle)
    if citations:
        lines.extend(("", "## 参考资料", ""))
        lines.extend(f"- [{title}]({uri})" for title, uri in citations)
    return "\n".join(lines).strip()


def _topic_citations(bundle: ContentIntelligenceBundle) -> tuple[tuple[str, str], ...]:
    topic = bundle.topic_brief
    if topic is None:
        return ()
    observations = {item.observation_id: item for item in bundle.record.observations}
    sources = {item.source_id: item for item in bundle.record.sources}
    citations: list[tuple[str, str]] = []
    seen: set[str] = set()
    for evidence_ref in topic.evidence_refs:
        if evidence_ref.kind != "observation":
            continue
        observation = observations.get(evidence_ref.ref_id)
        if observation is None:
            continue
        for source_ref in observation.source_refs:
            source = sources.get(source_ref)
            if source is None or source.uri is None or source.uri in seen:
                continue
            seen.add(source.uri)
            citations.append((source.title or source.uri, source.uri))
    return tuple(citations)


def _stable_id(prefix: str, *parts: str) -> str:
    payload = "\x1f".join(parts).encode("utf-8")
    return f"{prefix}-{hashlib.sha256(payload).hexdigest()[:16]}"
