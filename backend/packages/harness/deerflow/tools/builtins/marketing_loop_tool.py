"""Lead tool for running one concrete marketing loop."""

from __future__ import annotations

from typing import Annotated, Any

from langchain_core.tools import InjectedToolArg, StructuredTool
from pydantic import BaseModel, Field

from deerflow.marketing import (
    InputAudienceAdapter,
    InputBusinessContextAdapter,
    InputTrendAdapter,
    MarketingLoop,
    MarketingRunContext,
)
from deerflow.tools.builtins.incubation_tool_support import get_incubation_repository, runtime_context_text
from deerflow.tools.types import Runtime


class _MarketingLoopInput(BaseModel):
    context: dict[str, Any] = Field(description="Bound marketing position context and exact artifact receipts")
    business: dict[str, Any] = Field(description="Business base facts; at least name and promise")
    audience: dict[str, Any] = Field(description="Audience facts; at least primary and need")
    trends: list[dict[str, Any]] = Field(default_factory=list, description="Observed external trend/material signals")
    content_map: dict[str, Any] | None = Field(default=None, description="Optional v6 content-map hint")
    feedback: dict[str, Any] | None = Field(default=None, description="Optional rating (+1/-1) and comment")


async def _run_marketing_loop(
    context: dict[str, Any],
    business: dict[str, Any],
    audience: dict[str, Any],
    trends: list[dict[str, Any]] | None = None,
    content_map: dict[str, Any] | None = None,
    feedback: dict[str, Any] | None = None,
    runtime: Annotated[Runtime, InjectedToolArg] = None,
) -> dict[str, Any]:
    if runtime is None:
        raise ValueError("marketing loop requires an authenticated runtime scope")
    run_context = MarketingRunContext.model_validate(context)
    owner_user_id = runtime_context_text(runtime, "user_id")
    project_id = runtime_context_text(runtime, "incubation_project_id")
    logical_account_id = runtime_context_text(runtime, "incubation_logical_account_id")
    position_id = runtime_context_text(runtime, "marketing_position_id")
    if owner_user_id is None or project_id is None or logical_account_id is None or position_id is None:
        raise ValueError("marketing loop requires a server-owned project, account, and position scope")
    if run_context.binding.project.owner_user_id != owner_user_id or run_context.binding.project.project_id != project_id:
        raise ValueError("marketing loop context project is outside the authenticated runtime scope")
    if run_context.binding.logical_account.logical_account_id != logical_account_id:
        raise ValueError("marketing loop context account is outside the authenticated runtime scope")
    if run_context.binding.position_ref.position_id != position_id:
        raise ValueError("marketing loop context position is outside the authenticated runtime scope")
    repository = get_incubation_repository()
    if repository is None:
        raise ValueError("marketing loop requires an available artifact repository")
    loop = MarketingLoop(
        business=InputBusinessContextAdapter(business),
        audience=InputAudienceAdapter(audience),
        trends=InputTrendAdapter(trends or []),
        repository=repository,
    )
    result = await loop.run(context=run_context, content_map=content_map, feedback=feedback)
    return result.model_dump(mode="json")


marketing_loop_tool = StructuredTool.from_function(
    name="run_marketing_loop",
    description=(
        "Run one business-first marketing loop: read business and audience facts, "
        "sense supplied external trend/material signals, form content opportunities, "
        "draft, evaluate, and optionally record feedback. The v6 content map is an "
        "optional opportunity hint, never a required gate."
    ),
    coroutine=_run_marketing_loop,
    args_schema=_MarketingLoopInput,
)


__all__ = ["marketing_loop_tool"]
