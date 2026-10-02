from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Annotated

from langchain_core.messages import ToolMessage
from langchain_core.tools import tool
from langgraph.types import Command
from pydantic import BeforeValidator

from deerflow.agent_work.authority import RoleAuthority
from deerflow.agent_work.meaning import (
    ExpectedArtifact,
    RunMode,
    SpeechAct,
    build_interpretation_frame,
)
from deerflow.agent_work.position import PositionRef
from deerflow.incubation.account_audience import (
    AccountAudienceRouteDraft,
    MarketingSubjectKind,
    MarketingSubjectSnapshot,
    select_current_account_audience,
)
from deerflow.incubation.account_direction import (
    AccountDirectionOptionDraft,
    AccountDirectionProposalDraft,
    propose_account_direction,
    render_account_direction_proposal,
)
from deerflow.incubation.contracts import ArtifactEnvelope, LogicalAccountRef, ProjectRef
from deerflow.incubation.host_product_profile import (
    build_agent_self_subject,
    current_host_product_profile,
    seal_host_product_profile,
)
from deerflow.incubation.project_bootstrap import (
    implicit_project_display_name,
    implicit_thread_logical_account_ref,
    implicit_thread_project_ref,
)
from deerflow.marketing.bootstrap import (
    MarketingPositionRuntime,
    build_marketing_bootstrap_brief,
)
from deerflow.marketing.bootstrap_persistence import BootstrapWrites
from deerflow.marketing.position import MarketingPositionBinding
from deerflow.tools.builtins.incubation_tool_support import (
    get_incubation_repository,
    runtime_context_text,
)
from deerflow.tools.builtins.marketing_work_support import latest_user, message_ref, native_outputs_before
from deerflow.tools.types import Runtime
from deerflow.utils.messages import get_original_user_content_text, is_real_user_message

logger = logging.getLogger(__name__)


def _decode_json_list(value: object) -> object:
    if not isinstance(value, str):
        return value
    try:
        value = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError("expected a JSON-encoded list") from exc
    if not isinstance(value, list):
        raise ValueError("expected a JSON-encoded list")
    return value


ModelStringList = Annotated[list[str], BeforeValidator(_decode_json_list)]


def _latest_real_user_text(runtime: Runtime) -> str | None:
    state = runtime.state if isinstance(runtime.state, dict) else {}
    for message in reversed(state.get("messages", ())):
        if not is_real_user_message(message):
            continue
        text = get_original_user_content_text(message.content, message.additional_kwargs).strip()
        if text:
            return text
    return None


def _brief_command(
    content: str,
    *,
    runtime: Runtime,
    persistence: dict[str, str] | None = None,
) -> Command:
    additional_kwargs = {
        "hide_from_ui": True,
    }
    if persistence is not None:
        additional_kwargs["incubation_persistence"] = persistence
    return Command(
        update={
            "messages": [
                ToolMessage(
                    id=f"{runtime.tool_call_id}:result",
                    content=content,
                    tool_call_id=runtime.tool_call_id,
                    name="bootstrap_marketing_position",
                    additional_kwargs=additional_kwargs,
                )
            ]
        }
    )


def _authority(runtime: Runtime) -> RoleAuthority:
    return RoleAuthority(
        mission="bootstrap and guide the marketing position",
        writable_artifact_types=("direction_proposal",),
    )


def _position_ref(runtime: Runtime, supplied: PositionRef | None) -> PositionRef:
    context = runtime.context or {}
    raw = context.get("marketing_position_ref") if isinstance(context, dict) else None
    server_ref = PositionRef.model_validate(raw) if isinstance(raw, dict) else PositionRef(position_id=runtime_context_text(runtime, "marketing_position_id") or "marketing-position")
    if supplied is not None and PositionRef.model_validate(supplied.model_dump(mode="python")) != server_ref:
        raise ValueError("supplied marketing position does not match the server-owned position")
    return server_ref


async def _scope(
    *,
    runtime: Runtime,
    repository,
    source_user_text: str,
    create: bool,
) -> tuple[ProjectRef, LogicalAccountRef, bool, bool] | None:
    owner_user_id = runtime_context_text(runtime, "user_id")
    thread_id = runtime_context_text(runtime, "thread_id")
    if owner_user_id is None or thread_id is None:
        return None
    selected_project_id = runtime_context_text(runtime, "incubation_project_id")
    project = ProjectRef(owner_user_id=owner_user_id, project_id=selected_project_id) if selected_project_id is not None else implicit_thread_project_ref(owner_user_id=owner_user_id, thread_id=thread_id)
    created_project = False
    created_account = False
    if repository is not None:
        project_record = await repository.get_project(project)
        if project_record is None:
            if selected_project_id is not None:
                return None
            if create:
                await repository.create_project(project, display_name=implicit_project_display_name(source_user_text))
                created_project = True
    elif create:
        return None

    selected_account_id = runtime_context_text(runtime, "incubation_logical_account_id")
    logical_account = (
        LogicalAccountRef(
            owner_user_id=owner_user_id,
            project_id=project.project_id,
            logical_account_id=selected_account_id,
        )
        if selected_account_id is not None
        else implicit_thread_logical_account_ref(project=project, thread_id=thread_id)
    )
    if repository is not None:
        account_record = await repository.get_logical_account(logical_account)
        if account_record is None:
            if selected_account_id is not None:
                return None
            if create:
                await repository.create_logical_account(logical_account, display_name=implicit_project_display_name(source_user_text))
                created_account = True
    elif create:
        return None
    return project, logical_account, created_project, created_account


def verified_bootstrap_subject(runtime, project, account):
    """Recover a native receipt only under its original human and stable scope."""
    messages = runtime.state.get("messages", ())
    human_texts = list(dict.fromkeys(get_original_user_content_text(m.content, m.additional_kwargs).strip() for m in messages if is_real_user_message(m)))
    for brief in native_outputs_before(runtime, len(messages), {"bootstrap_marketing_position"}):
        try:
            binding = MarketingPositionBinding.model_validate(brief["binding"])
            if binding.project != project or binding.logical_account != account or binding.position_ref != _position_ref(runtime, None):
                continue
            subject = MarketingSubjectSnapshot.model_validate(brief["subject"])
            source = subject.source_user_request
            verified_source = source in human_texts or source == "\n\n".join(text for text in human_texts if text and text in source)
            if source != brief["source_user_text"] or not verified_source:
                continue
            if subject.subject_kind == "user_business":
                verified = _user_subject(
                    source_user_text=subject.source_user_request,
                    subject_expression=subject.subject_expression,
                    business_facts=list(subject.business_facts),
                    capabilities=list(subject.capabilities),
                    resources=list(subject.resources),
                    constraints=list(subject.constraints),
                    goals=list(subject.goals),
                )
                if verified != subject:
                    continue
            return subject
        except (ValueError, TypeError, KeyError):
            continue
    return None


async def stored_bootstrap_subject(repository, project, account):
    rows = {a.artifact_id: ArtifactEnvelope.model_validate(a.model_dump(mode="python")) for a in await repository.list_artifacts(project) if a.project == project and a.logical_account in {None, account}}

    def verify(artifact, seen):
        if artifact.artifact_id in seen:
            return
        seen.add(artifact.artifact_id)
        for ref in artifact.parents:
            parent = rows.get(ref.artifact_id)
            if parent is None or parent.to_parent_ref() != ref:
                raise ValueError("subject parent receipt does not match")
            verify(parent, seen)

    audience = select_current_account_audience(list(rows.values()), logical_account=account)
    snapshots = [a for a in rows.values() if a.artifact_type == "marketing_subject_snapshot" and a.logical_account == account]
    selected = audience.decision_artifact if audience else max(snapshots, key=lambda a: (a.created_at, a.artifact_id), default=None)
    if selected is None:
        return None, (), None
    verify(selected, set())
    subject = audience.decision.subject if audience else MarketingSubjectSnapshot.model_validate(selected.payload)
    parents = tuple(rows[i] for i in subject.basis_artifact_ids)
    if subject.subject_kind == "user_business":
        parents = tuple({a.artifact_id: a for a in (*parents, selected)}.values())
    return subject, parents, audience


def _user_subject(
    *,
    source_user_text: str,
    subject_expression: str | None,
    business_facts: list[str] | None,
    capabilities: list[str] | None,
    resources: list[str] | None,
    constraints: list[str] | None,
    goals: list[str] | None,
) -> MarketingSubjectSnapshot:
    expression = (subject_expression or source_user_text).strip()
    if not expression:
        raise ValueError("user-business subject expression cannot be blank")
    if expression not in source_user_text:
        raise ValueError("user-business subject expression must come from user text")
    facts = tuple(item.strip() for item in (business_facts or [source_user_text]) if item.strip())
    if not facts or any(item not in source_user_text for item in facts):
        raise ValueError("user-business facts must come from user text")

    def _source_items(values: list[str] | None, label: str) -> tuple[str, ...]:
        items = tuple(item.strip() for item in (values or ()) if item.strip())
        if any(item not in source_user_text for item in items):
            raise ValueError(f"user-business {label} must come from user text")
        return items

    return MarketingSubjectSnapshot(
        subject_kind="user_business",
        subject_expression=expression,
        source_user_request=source_user_text,
        business_facts=facts,
        capabilities=_source_items(capabilities, "capabilities"),
        resources=_source_items(resources, "resources"),
        constraints=_source_items(constraints, "constraints"),
        goals=_source_items(goals, "goals"),
    )


@tool("bootstrap_marketing_position")
async def bootstrap_marketing_position_tool(
    runtime: Runtime,
    subject_kind: MarketingSubjectKind,
    objective: str,
    channel: str | None = None,
    subject_expression: str | None = None,
    business_facts: ModelStringList | None = None,
    capabilities: ModelStringList | None = None,
    resources: ModelStringList | None = None,
    constraints: ModelStringList | None = None,
    goals: ModelStringList | None = None,
    audience_route: AccountAudienceRouteDraft | None = None,
    persist_frame: bool = False,
    persist_proposal: bool = False,
    proposal_persistence_requested: bool = False,
    direction_options: list[AccountDirectionOptionDraft] | None = None,
    recommended_option_number: int = 1,
    business_goal: str | None = None,
    direction_unknowns: ModelStringList | None = None,
) -> Command:
    """Return a provisional marketing position brief.

    Durable proposal persistence is opt-in and still creates only an account
    direction proposal. This tool never confirms a direction implicitly.
    """

    if (runtime.context or {}).get("non_interactive"):
        return _brief_command("后台复盘只能提出选题或报告阻碍，不能启动或确认账号方向。", runtime=runtime)
    source_user_text = _latest_real_user_text(runtime)
    owner_user_id = runtime_context_text(runtime, "user_id")
    thread_id = runtime_context_text(runtime, "thread_id")
    run_id = runtime_context_text(runtime, "run_id")
    if source_user_text is None or owner_user_id is None or thread_id is None or run_id is None:
        return _brief_command("当前对话缺少可验证的用户原话或运行身份，因此没有生成营销定位。", runtime=runtime)

    requested_persistence = persist_proposal or proposal_persistence_requested
    repository = get_incubation_repository()
    if requested_persistence and repository is None:
        return _brief_command("营销定位台账暂时不可用，因此没有写入账号方向提案。", runtime=runtime)
    if requested_persistence and (not direction_options or not 1 <= recommended_option_number <= len(direction_options)):
        return _brief_command(
            "显式保存账号方向需要至少一个有效的方向选项，因此没有写入营销定位。",
            runtime=runtime,
        )

    writes = BootstrapWrites(repository) if repository is not None and (requested_persistence or persist_frame) else None
    if writes is not None:
        repository = writes
    try:
        scope = await _scope(
            runtime=runtime,
            repository=repository,
            source_user_text=source_user_text,
            create=requested_persistence or persist_frame,
        )
        if scope is None:
            raise ValueError("marketing position scope is unavailable")
        project, logical_account, created_project, created_account = scope
        prior, prior_artifacts, current_audience = await stored_bootstrap_subject(repository, project, logical_account) if repository is not None else (None, (), None)
        prior = prior or verified_bootstrap_subject(runtime, project, logical_account)
        if prior is None and subject_expression is None and any(native_outputs_before(runtime, len(runtime.state.get("messages", ())), {"bootstrap_marketing_position"})):
            raise ValueError("prior bootstrap has no verified subject in current scope")
        if prior is not None and prior.subject_kind != subject_kind:
            raise ValueError("bootstrap subject kind does not match verified subject")
        intent_user_text = source_user_text
        if prior is not None:
            source_user_text = prior.source_user_request
            # Only explicitly requested new facts may extend the source. Keep
            # each complete Human turn, never an assistant paraphrase/save intent.
            missing = [item.strip() for values in (business_facts, capabilities, resources, constraints, goals) for item in (values or ()) if item.strip() not in source_user_text]
            for message in runtime.state.get("messages", ()):
                if not is_real_user_message(message):
                    continue
                text = get_original_user_content_text(message.content, message.additional_kwargs).strip()
                if text and any(item in text for item in missing):
                    source_user_text += "\n\n" + text
                    missing = [item for item in missing if item not in text]
            if missing:
                raise ValueError("new subject facts need original human sources")
        profile_artifact = None
        if subject_kind == "agent_self":
            profile_artifact = seal_host_product_profile(
                project=project,
                logical_account=logical_account,
                profile=current_host_product_profile(),
                created_at=datetime.now(UTC),
                source_thread_id=thread_id,
                source_run_id=run_id,
            )
            subject = build_agent_self_subject(
                user_request=source_user_text,
                profile_artifact=profile_artifact,
            )
            subject_artifacts = (profile_artifact,)
            subject_ids = (profile_artifact.artifact_id,)
        else:
            subject = _user_subject(
                source_user_text=source_user_text,
                subject_expression=subject_expression or (prior.subject_expression if prior else None),
                business_facts=business_facts if business_facts is not None else (list(prior.business_facts) if prior else None),
                capabilities=capabilities if capabilities is not None else (list(prior.capabilities) if prior else None),
                resources=resources if resources is not None else (list(prior.resources) if prior else None),
                constraints=constraints if constraints is not None else (list(prior.constraints) if prior else None),
                goals=goals if goals is not None else (list(prior.goals) if prior else None),
            )
            subject = subject.model_copy(update={"basis_artifact_ids": prior.basis_artifact_ids}) if prior else subject
            subject_artifacts = prior_artifacts
            subject_ids = tuple(sorted(a.artifact_id for a in prior_artifacts))

        binding = MarketingPositionBinding(
            project=project,
            logical_account=logical_account,
            position_ref=_position_ref(runtime, None),
            subject_artifact_ids=subject_ids,
            audience_artifact_id=current_audience.decision_artifact.artifact_id if current_audience else None,
        )
        resolved_audience = current_audience.decision.selected_route() if current_audience else audience_route
        authority = _authority(runtime)
        user_index, user_message, _ = latest_user(runtime)
        source_refs = {
            f"subject_user_{index}": message_ref(message, index)
            for index, message in enumerate(runtime.state.get("messages", ()))
            if is_real_user_message(message) and (text := get_original_user_content_text(message.content, message.additional_kwargs).strip()) and text in source_user_text
        }
        frame = build_interpretation_frame(
            source_message_ref=message_ref(user_message, user_index),
            referents=source_refs,
            speech_act=SpeechAct.ACCOUNT_START,
            run_mode=RunMode.INTERACTIVE,
            position_ref=binding.position_ref,
            desired_outcome=objective,
            expected_artifact=ExpectedArtifact.DIRECTION_PROPOSAL,
            authorization=authority,
            unknowns=(("audience",) if resolved_audience is None else ()) + ("budget", "channel", "performance"),
        )
        if writes is not None and profile_artifact is not None:
            await repository.put_artifact(profile_artifact)
        brief = await build_marketing_bootstrap_brief(
            runtime=MarketingPositionRuntime(binding=binding, authority=authority, repository=repository),
            frame=frame,
            user_text=source_user_text,
            subject=subject,
            audience_route=resolved_audience,
            channel=channel,
            objective=objective,
            subject_artifacts=subject_artifacts,
            persist_frame=persist_frame or requested_persistence,
        )
        if requested_persistence:
            draft = AccountDirectionProposalDraft(
                marketing_subject=subject.subject_expression,
                business_goal=business_goal,
                direction_options=tuple(direction_options),
                recommended_option_number=recommended_option_number,
                basis_artifact_ids=tuple(dict.fromkeys((brief.frame_artifact_id, *brief.subject_artifact_ids, *((current_audience.decision_artifact.artifact_id,) if current_audience else ())))),
                unknowns=tuple(direction_unknowns or brief.unknowns),
            )
            prepared = await propose_account_direction(
                project=project,
                logical_account=logical_account,
                repository=repository,
                draft=draft,
                source_user_text=source_user_text,
                created_at=datetime.now(UTC),
                source_thread_id=thread_id,
                source_run_id=run_id,
            )
            await writes.commit()
            brief = brief.model_copy(update={"proposal_persistence_requested": True})
            return _brief_command(
                render_account_direction_proposal(prepared),
                runtime=runtime,
                persistence={
                    "status": "stored" if not prepared.reused else "reused",
                    "project_id": project.project_id,
                    "logical_account_id": logical_account.logical_account_id,
                    "artifact_type": prepared.proposal_artifact.artifact_type,
                    "artifact_id": prepared.proposal_artifact.artifact_id,
                    "content_sha256": prepared.proposal_artifact.content_sha256,
                },
            )
        if writes is not None:
            await writes.commit()
        return _brief_command(
            json.dumps({**brief.model_dump(mode="json"), "subject": subject.model_dump(mode="json"), "current_user_intent": intent_user_text}, ensure_ascii=False, indent=2),
            runtime=runtime,
        )
    except Exception as exc:
        logger.warning("Marketing position bootstrap failed: %s", type(exc).__name__)
        return _brief_command("这次营销定位没有通过主体、项目或岗位权限校验，因此没有写入账号方向。", runtime=runtime)


__all__ = ["bootstrap_marketing_position_tool"]
