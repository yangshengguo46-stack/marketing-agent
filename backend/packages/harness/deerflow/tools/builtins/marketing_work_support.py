"""Server-side interpretation of real user replies to native marketing receipts."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage

from deerflow.agent_work.meaning import InterpretationFrame
from deerflow.incubation.contracts import ArtifactEnvelope
from deerflow.tools.types import Runtime
from deerflow.utils.messages import get_original_user_content_text, is_real_user_message, message_content_to_text


def latest_user(runtime: Runtime):
    messages = runtime.state.get("messages", ())
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if is_real_user_message(message):
            return index, message, get_original_user_content_text(message.content, message.additional_kwargs).strip()
    raise ValueError("marketing work requires a latest real user message")


def message_ref(message, index: int) -> str:
    return message.id or f"message-{index}-{hashlib.sha256(message_content_to_text(message.content).encode()).hexdigest()[:20]}"


def visible_reply_before(runtime: Runtime, user_index: int):
    for index in range(user_index - 1, -1, -1):
        message = runtime.state["messages"][index]
        if is_real_user_message(message):
            break
        if isinstance(message, AIMessage) and not message.tool_calls and not message.additional_kwargs.get("hide_from_ui"):
            text = message_content_to_text(message.content).strip()
            if text:
                return index, message, text
    raise ValueError("approval requires an actual visible proposal display")


def native_outputs_before(runtime: Runtime, before: int, names: set[str]):
    messages = runtime.state["messages"]
    for index in range(before - 1, -1, -1):
        message = messages[index]
        if not isinstance(message, ToolMessage) or message.name not in names or message.status != "success":
            continue
        # Match the actual originating assistant tool call. Synthetic/orphan
        # messages and user-pasted JSON are not native presentation receipts.
        origin = next((m for m in reversed(messages[:index]) if isinstance(m, AIMessage)), None)
        if origin is None or not any(c.get("id") == message.tool_call_id and c.get("name") == message.name for c in origin.tool_calls):
            continue
        try:
            payload = json.loads(message.content)
        except (ValueError, TypeError):
            continue
        if isinstance(payload, dict):
            yield payload


def topic_receipt(artifact: ArtifactEnvelope, frame_artifact_id: str) -> dict[str, str]:
    if artifact.artifact_type != "topic_proposal" or frame_artifact_id not in {p.artifact_id for p in artifact.parents}:
        raise ValueError("topic receipt must reference its exact review frame")
    return {"artifact_id": artifact.artifact_id, "content_sha256": artifact.content_sha256, "title": artifact.payload["title"], "candidate_id": artifact.payload["candidate_id"], "frame_artifact_id": frame_artifact_id}


def _number(text: str) -> int | None:
    if text.isdigit():
        return int(text)
    return {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}.get(text)


def resolve_topic_approval(runtime: Runtime, work: Any, selected_id: str) -> dict[str, str]:
    user_index, user, text = latest_user(runtime)
    approval_ref = message_ref(user, user_index)
    if text in {f"批准选题 {selected_id}", f"approve topic {selected_id}"}:
        return {"approved_topic_proposal": selected_id, "approval_user_message_ref": approval_ref}
    # Full-message grammar, never keyword containment: negation, conditions,
    # quotations/third-party speech and appended external actions do not match.
    match = re.fullmatch(r"(?:采用|就用|选用|选|用|就)(.+?)[，,：:\s]*(?:来)?(?:写正文|写文案|写稿子|写初稿|写一版|写一篇正文|起草正文|起草初稿|生成正文|生成文案)[。!！]?", text)
    if match is None:
        raise ValueError("topic proposal requires latest user approval")
    selector = match.group(1).strip().strip('《》“”"').strip()
    display_index, display, shown = visible_reply_before(runtime, user_index)
    receipts = []
    for output in native_outputs_before(runtime, display_index, {"review_marketing_signals", "read_marketing_work"}):
        raw_receipts = output.get("topic_proposal_receipts")
        if not isinstance(raw_receipts, list) or not raw_receipts:
            continue
        for raw in raw_receipts:
            try:
                proposal = work.require(raw["artifact_id"], "topic_proposal")
                original_frame = work.require(raw["frame_artifact_id"], "interpretation_frame")
                frame = InterpretationFrame.model_validate(original_frame.payload)
                if raw != topic_receipt(proposal, original_frame.artifact_id) or frame.position_ref != work.position.binding.position_ref:
                    raise ValueError("receipt mismatch")
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError("approval proposal receipt is not valid in this scope") from exc
            if raw["title"] in shown:
                receipts.append(raw)
        break
    if not receipts:
        raise ValueError("approval requires successful native receipts and visible titles")
    resolved = []
    if selector in {"这条", "这个", "这一条", "它"}:
        resolved = receipts if len(receipts) == 1 else []
    else:
        ordinal = re.fullmatch(r"第?([1-9][0-9]*|[一二三四五六七八九十])(?:条|个)(?:选题)?", selector)
        if ordinal:
            number = _number(ordinal.group(1))
            for line in shown.splitlines():
                prefix = re.match(r"^\s*(?:[-*]\s*)?([1-9][0-9]*|[一二三四五六七八九十])[.、):：]\s*", line)
                if prefix and _number(prefix.group(1)) == number:
                    resolved.extend(r for r in receipts if r["title"] in line)
        else:
            resolved = [r for r in receipts if r["title"] == selector]
    if len(resolved) != 1 or resolved[0]["artifact_id"] != selected_id:
        raise ValueError("approval is ambiguous or does not match the selected topic")
    return {"approved_topic_proposal": selected_id, "approval_user_message_ref": approval_ref, "proposal_display_message_ref": message_ref(display, display_index)}


def require_create_request(runtime: Runtime) -> dict[str, str]:
    index, message, text = latest_user(runtime)
    # Quoted source material is content to write about, not an instruction to
    # stop or a conditional authorization. A wholly quoted command still cannot
    # match the request grammar below.
    intent = re.sub(r'“[^”]*”|「[^」]*」|『[^』]*』|《[^》]*》|‘[^’]*’|"[^"]*"|\'[^\']*\'', "引文", text)
    action = r"(?:写|起草|创作|生成|改写|完善|编辑)"
    target = r"(?:正文|文案|稿子|稿件|稿|初稿|草稿|短文|文章|内容|脚本|标题|开头|结尾|文字|引文)"
    conditional = re.search(r"(?:如果|假如|要是|否则|除非)|\b(?:if|unless)\b", intent, re.IGNORECASE)
    stop = re.search(
        rf"(?:别|不要|不用|停止|暂停|先不|暂不)(?:再|继续|帮我|给我)?{action}(?:(?:这|那|该|任何|新)?{target})?(?:了|吧)?(?=$|[，。！？；,\n.!?;])"
        r"|(?:^|[，。；,\n;])\s*(?:取消|停止|暂停)(?:这个请求|写作|创作|生成)?[。！.!]?\s*$"
        r"|\b(?:do not|don't|stop|cancel)\s+(?:write|writing|draft|drafting|create|creating|generate|generating)\b",
        intent,
        re.IGNORECASE,
    )
    # Recognize a bounded imperative with a concrete writing object, optionally
    # expressed as a polite question. Verb-like nouns and status suffixes cannot
    # occupy the object slot (e.g. 生成式 AI, 写正文了吗).
    complete_request = intent.rstrip(" \t\r\n，,。.;；")
    clauses = [c.strip() for c in re.split(r"(?:[，,。.;；\n]+\s*)?(?:但是?|不过|\b(?:but|however)\b)\s*|[，,。.;；\n]+", complete_request, flags=re.IGNORECASE)]
    first_clause = clauses[0] if clauses else ""
    # Every remaining clause must be a fully understood content constraint.
    # Unknown suffixes never inherit authorization from the first imperative;
    # this deliberately avoids enumerating all ways a user could say 'wait'.
    source_constraint = r"(?:(?:包含|引用|保留|加入)(?:原话|句子|这句话|标题)?引文|(?:主题|标题|开头|结尾)(?:是|为|用|叫)引文)"
    style_constraint = r"(?:(?:语气|风格)(?:要|保持|采用|是|为)?(?:轻松|自然|简洁|口语化|正式|克制|温暖|直接|专业|幽默)(?:一点|一些)?|(?:不要|别)写成(?:广告|口号|套话)|(?:用|采用)(?:短句|口语|第一人称|第二人称))"
    length_constraint = r"(?:字数(?:控制在|为|约)?|控制在|大约|约)?[0-9]+(?:到[0-9]+)?字(?:以内|左右)?"
    courtesy = r"(?:谢谢(?:你)?|麻烦了|可以吗|好吗|行吗)"
    suffixes_resolved = all(re.fullmatch(rf"(?:{source_constraint}|{style_constraint}|{length_constraint}|{courtesy})[？?!！]?", clause) for clause in clauses[1:])
    prefix = r"(?:(?:能不能|可不可以|能否|是否可以|可以|能)(?:帮我|给我|替我)?|请(?:帮我|给我)?|帮我|麻烦你(?:帮我)?|给我|现在|继续|先)?"
    modifiers = r"(?:[一二两三四五六七八九十0-9]+(?:篇|份|版|段|个|条)?|这(?:篇|份|版|段|个|条))?(?:(?:关于|围绕|针对)[^？?]+?)?"
    chinese = re.fullmatch(rf"{prefix}\s*{action}\s*{modifiers}{target}(?:给我|即可|就好|吧|呀|啊)?(?:可以吗|好吗|行吗|吗|么)?[？?!！]?", first_clause)
    english = re.fullmatch(
        r"(?:please\s+)?(?:(?:can|could|would) you\s+)?(?:write|draft|create|revise|develop)\s+(?:a |an |the |this |some )?[^?]+(?:draft|article|post|copy|text|script|paragraph|headline)[?！!]?$", first_clause, re.IGNORECASE
    )
    if conditional or stop or not (chinese or english) or not suffixes_resolved:
        raise ValueError("formal content requires a current explicit create request")
    return {"create_user_message_ref": message_ref(message, index)}
