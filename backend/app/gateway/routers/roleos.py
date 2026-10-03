"""Host-local RoleOS admission for the existing Marketing Lead.

RoleOS is an authenticated organization caller.  This router only projects a
typed work envelope into the native Gateway run lifecycle; the Lead graph,
memory, MCPs, account scope, and run state remain owned by DeerFlow.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from app.gateway.auth_disabled import AUTH_SOURCE_INTERNAL
from app.gateway.internal_auth import INTERNAL_AUTH_HEADER_NAME, is_valid_internal_auth_token
from app.gateway.run_models import RoleOSMarketingRunRequest, RoleOSMarketingRunResponse, RunCreateRequest
from app.gateway.services import resolve_registered_roleos_marketing_binding, start_run
from deerflow.marketing.roleos_binding import (
    MARKETING_ASSISTANT_ID,
    ROLEOS_COMPANY_ID,
    RoleOSBinding,
)

router = APIRouter(prefix="/api/internal/roleos", tags=["roleos"])


def _require_internal_roleos_request(request: Request) -> None:
    """Require the Gateway's internal authentication channel.

    AuthMiddleware normally stamps ``auth_source`` before the route runs.  The
    token check is retained here because the router is also exercised directly
    by host-process tests and because a future mount must not accidentally
    expose this admission path without the internal token.
    """

    if getattr(getattr(request, "state", None), "auth_source", None) == AUTH_SOURCE_INTERNAL:
        return
    headers = getattr(request, "headers", {})
    if is_valid_internal_auth_token(headers.get(INTERNAL_AUTH_HEADER_NAME)):
        return
    raise HTTPException(status_code=403, detail="RoleOS admission requires authenticated internal launch")


def _validate_work_against_binding(body: RoleOSMarketingRunRequest, binding: RoleOSBinding) -> None:
    """Reject mismatched company/member/thread/source identity before a run exists."""

    if body.company_id != ROLEOS_COMPANY_ID or body.company_id != binding.company_id:
        raise HTTPException(status_code=409, detail="RoleOS company does not match the registered Marketing employee")
    if body.member_id != binding.member_id:
        raise HTTPException(status_code=409, detail="RoleOS member does not match the registered Marketing employee")
    if body.thread_id != binding.thread_id:
        raise HTTPException(status_code=409, detail="RoleOS target thread does not match the registered Marketing Lead thread")
    if body.source_revision != binding.source_revision:
        raise HTTPException(status_code=409, detail="RoleOS source revision does not match the registered Marketing employee")


def _native_run_body(body: RoleOSMarketingRunRequest, binding: RoleOSBinding) -> RunCreateRequest:
    """Build the narrow native run request accepted by ``start_run``."""

    graph_input: dict[str, object] = {
        "messages": [{"role": "user", "content": body.objective}],
    }
    if body.input_refs:
        graph_input["input_refs"] = list(body.input_refs)

    # These fields are server-built provenance.  No caller-provided model,
    # assistant, SOUL, MCP, provider, account, or project selectors are
    # forwarded into the native run.
    metadata = {
        "roleos_provenance": "roleos_work",
        "roleos_company_id": binding.company_id,
        "roleos_member_id": binding.member_id,
        "roleos_request_id": body.request_id,
        "roleos_source_revision": binding.source_revision,
    }
    if body.sender_member_id is not None:
        metadata["roleos_sender_member_id"] = body.sender_member_id
    if body.acceptance_criteria:
        metadata["roleos_acceptance_criteria"] = list(body.acceptance_criteria)

    return RunCreateRequest(
        assistant_id=MARKETING_ASSISTANT_ID,
        input=graph_input,
        metadata=metadata,
        context={"non_interactive": True},
        on_disconnect="continue",
        stream_resumable=None,
        if_not_exists="create",
    )


@router.post("/marketing/runs", response_model=RoleOSMarketingRunResponse, status_code=202)
async def admit_marketing_run(body: RoleOSMarketingRunRequest, request: Request) -> RoleOSMarketingRunResponse:
    """Admit one RoleOS work request onto the registered Marketing Lead thread."""

    _require_internal_roleos_request(request)
    binding = resolve_registered_roleos_marketing_binding(request)
    _validate_work_against_binding(body, binding)

    # ``start_run`` performs the normal thread/account/project resolution and
    # injects the immutable binding into runtime context.  Passing the binding
    # only through this explicit internal argument keeps public runs unable to
    # forge RoleOS identity via config/context/metadata carriers.
    record = await start_run(_native_run_body(body, binding), binding.thread_id, request, roleos_binding=binding)
    return RoleOSMarketingRunResponse(
        run_id=record.run_id,
        thread_id=record.thread_id,
        request_id=body.request_id,
        source_revision=binding.source_revision,
    )


__all__ = ["admit_marketing_run", "router"]
