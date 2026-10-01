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
)
from deerflow.incubation.account_direction import (
    AccountDirectionOptionDraft,
    AccountDirectionProposalDraft,
    propose_account_direction,
    render_account_direction_proposal,
)
from deerflow.incubation.contracts import LogicalAccountRef, ProjectRef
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
from deerflow.marketing.position import MarketingPositionBinding
from deerflow.tools.builtins.incubation_tool_support import (
    get_incubation_repository,
    runtime_context_text,
)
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


def _terminal_command(
    content: str,
    *,
    runtime: Runtime,
    persistence: dict[str, str] | None = None,
) -> Command:
    additional_kwargs = {
        "hide_from_ui": True,
        "deerflow_direct_response": True,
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
    context = runtime.context or {}
    raw = context.get("marketing_authority") if isinstance(context, dict) else None
    if isinstance(raw, dict):
        return RoleAuthority.model_validate(raw)
    return RoleAuthority(
        mission="bootstrap and guide the marketing position",
        writable_artifact_types=("direction_proposal",),
    )


def _position_ref(runtime: Runtime, supplied: PositionRef | None) -> PositionRef:
    context = runtime.context or {}
    raw = context.get("marketing_position_ref") if isinstance(context, dict) else None
    server_ref = PositionRef.model_validate(raw) if isinstance(raw, dict) else PositionRef(position_id="marketing-position")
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
            if selected_project_id is not None or not create:
                return None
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
            if selected_account_id is not None or not create:
                return None
            await repository.create_logical_account(
                logical_account,
                display_name=implicit_project_display_name(source_user_text),
            )
            created_account = True
    elif create:
        return None
    return project, logical_account, created_project, created_account


async def _rollback_bootstrap(
    *,
    repository,
    project: ProjectRef,
    logical_account: LogicalAccountRef,
    artifact_ids: list[str],
    created_project: bool,
    created_account: bool,
) -> None:
    """Compensate every mutation made by an explicit bootstrap attempt."""

    delete_artifact = getattr(repository, "delete_artifact", None)
    for artifact_id in reversed(tuple(dict.fromkeys(artifact_ids))):
        if delete_artifact is not None:
            await delete_artifact(artifact_id, project=project)
        elif isinstance(getattr(repository, "artifacts", None), dict):
            repository.artifacts.pop(artifact_id, None)
    if created_account:
        delete_account = getattr(repository, "delete_logical_account", None)
        if delete_account is not None:
            await delete_account(logical_account)
        elif isinstance(getattr(repository, "accounts", None), set):
            repository.accounts.discard(logical_account)
    if created_project:
        delete_project = getattr(repository, "delete_project", None)
        if delete_project is not None:
            await delete_project(project)
        elif isinstance(getattr(repository, "projects", None), set):
            repository.projects.discard(project)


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


@tool("bootstrap_marketing_position", return_direct=True)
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
    position_ref: PositionRef | None = None,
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

    source_user_text = _latest_real_user_text(runtime)
    owner_user_id = runtime_context_text(runtime, "user_id")
    thread_id = runtime_context_text(runtime, "thread_id")
    run_id = runtime_context_text(runtime, "run_id")
    if source_user_text is None or owner_user_id is None or thread_id is None or run_id is None:
        return _terminal_command("当前对话缺少可验证的用户原话或运行身份，因此没有生成营销定位。", runtime=runtime)

    requested_persistence = persist_proposal or proposal_persistence_requested
    repository = get_incubation_repository()
    if requested_persistence and repository is None:
        return _terminal_command("营销定位台账暂时不可用，因此没有写入账号方向提案。", runtime=runtime)
    if requested_persistence and (not direction_options or not 1 <= recommended_option_number <= len(direction_options)):
        return _terminal_command(
            "显式保存账号方向需要至少一个有效的方向选项，因此没有写入营销定位。",
            runtime=runtime,
        )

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
        created_artifact_ids: list[str] = []
        preexisting_artifact_ids: set[str] = set()
        if requested_persistence and repository is not None:
            try:
                preexisting_artifact_ids = {
                    artifact.artifact_id
                    for artifact in await repository.list_artifacts(
                        project,
                        logical_account=logical_account,
                    )
                }
            except Exception:
                preexisting_artifact_ids = set()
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
                subject_expression=subject_expression,
                business_facts=business_facts,
                capabilities=capabilities,
                resources=resources,
                constraints=constraints,
                goals=goals,
            )
            subject_artifacts = ()
            subject_ids = ()

        binding = MarketingPositionBinding(
            project=project,
            logical_account=logical_account,
            position_ref=_position_ref(runtime, position_ref),
            subject_artifact_ids=subject_ids,
        )
        authority = _authority(runtime)
        frame = build_interpretation_frame(
            source_message_ref=runtime_context_text(runtime, "message_id") or f"thread:{thread_id}",
            speech_act=SpeechAct.ACCOUNT_START,
            run_mode=RunMode.INTERACTIVE,
            position_ref=binding.position_ref,
            desired_outcome=objective,
            expected_artifact=ExpectedArtifact.DIRECTION_PROPOSAL,
            authorization=authority,
            unknowns=("audience", "budget", "channel", "performance"),
        )
        if requested_persistence and profile_artifact is not None:
            stored_profile = await repository.put_artifact(profile_artifact)
            created_artifact_ids.append(stored_profile.artifact_id)
        brief = await build_marketing_bootstrap_brief(
            runtime=MarketingPositionRuntime(binding=binding, authority=authority, repository=repository),
            frame=frame,
            user_text=source_user_text,
            subject=subject,
            audience_route=audience_route,
            channel=channel,
            objective=objective,
            subject_artifacts=subject_artifacts,
            persist_frame=persist_frame or requested_persistence,
        )
        if requested_persistence and brief.frame_artifact_id not in created_artifact_ids:
            created_artifact_ids.append(brief.frame_artifact_id)
        if requested_persistence:
            draft = AccountDirectionProposalDraft(
                marketing_subject=subject.subject_expression,
                business_goal=business_goal,
                direction_options=tuple(direction_options),
                recommended_option_number=recommended_option_number,
                basis_artifact_ids=(brief.frame_artifact_id, *brief.subject_artifact_ids),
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
            created_artifact_ids.append(prepared.proposal_artifact.artifact_id)
            brief = brief.model_copy(update={"proposal_persistence_requested": True})
            return _terminal_command(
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
        return _terminal_command(
            brief.model_dump_json(indent=2),
            runtime=runtime,
        )
    except Exception as exc:
        if requested_persistence and repository is not None and "project" in locals() and "logical_account" in locals():
            try:
                if "preexisting_artifact_ids" not in locals():
                    preexisting_artifact_ids = set()
                try:
                    current_artifacts = await repository.list_artifacts(
                        project,
                        logical_account=logical_account,
                    )
                    created_artifact_ids.extend(artifact.artifact_id for artifact in current_artifacts if artifact.artifact_id not in preexisting_artifact_ids)
                except Exception:
                    pass
                await _rollback_bootstrap(
                    repository=repository,
                    project=project,
                    logical_account=logical_account,
                    artifact_ids=[artifact_id for artifact_id in created_artifact_ids if artifact_id not in preexisting_artifact_ids],
                    created_project=created_project,
                    created_account=created_account,
                )
            except Exception as rollback_exc:
                logger.error("Marketing bootstrap rollback failed: %s", type(rollback_exc).__name__)
        logger.warning("Marketing position bootstrap failed: %s", type(exc).__name__)
        return _terminal_command("这次营销定位没有通过主体、项目或岗位权限校验，因此没有写入账号方向。", runtime=runtime)


__all__ = ["bootstrap_marketing_position_tool"]
