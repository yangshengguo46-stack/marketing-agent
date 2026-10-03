"""Host-local RoleOS admission for the existing Marketing Lead.

RoleOS is an authenticated organization caller.  This router only projects a
typed work envelope into the native Gateway run lifecycle; the Lead graph,
memory, MCPs, account scope, and run state remain owned by DeerFlow.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from starlette.types import Receive, Scope, Send

from app.gateway.auth_disabled import AUTH_SOURCE_INTERNAL
from app.gateway.deps import get_run_event_store, get_run_manager
from app.gateway.internal_auth import INTERNAL_AUTH_HEADER_NAME, is_valid_internal_auth_token
from app.gateway.routers.artifacts import _build_attachment_headers, _read_artifact_payload
from app.gateway.run_models import RoleOSMarketingRunRequest, RoleOSMarketingRunResponse, RunCreateRequest
from app.gateway.services import resolve_registered_roleos_marketing_binding, start_run
from deerflow.config.paths import make_safe_user_id
from deerflow.marketing.roleos_binding import (
    MARKETING_ASSISTANT_ID,
    ROLEOS_COMPANY_ID,
    RoleOSBinding,
)
from deerflow.runtime import RunStatus
from deerflow.runtime.runs.delivery import spool_verified_delivery_output, verify_delivery_output
from deerflow.runtime.runs.manager import RunRecord
from deerflow.runtime.runs.worker import _delivery_content_with_outputs
from deerflow.runtime.user_context import reset_current_user, set_current_user

router = APIRouter(prefix="/api/internal/roleos", tags=["roleos"])


class _VerifiedArtifactResponse(FileResponse):
    """Own a verified private export through every response exit."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            Path(self.path).unlink(missing_ok=True)


def _discard_unclaimed_export(task: asyncio.Task[Path]) -> None:
    if not task.cancelled() and task.exception() is None:
        task.result().unlink(missing_ok=True)


async def _prepare_verified_export(content: dict, **kwargs) -> Path:
    # Cancelling to_thread cannot stop the native copy. Shield its task so the
    # eventual path remains owned and can be discarded if no response claims it.
    task = asyncio.create_task(asyncio.to_thread(spool_verified_delivery_output, content, **kwargs))
    try:
        return await asyncio.shield(task)
    except BaseException:
        task.add_done_callback(_discard_unclaimed_export)
        raise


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
    fingerprint = hashlib.sha256(json.dumps({"work": body.model_dump(mode="json"), "binding": binding.model_dump(mode="json")}, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()
    record = await start_run(
        _native_run_body(body, binding),
        binding.thread_id,
        request,
        roleos_binding=binding,
        idempotency_key=_request_key(binding, body.request_id),
        idempotency_fingerprint=fingerprint,
    )
    if record.idempotency_reused:
        return await _project_run(record, binding, request)
    return RoleOSMarketingRunResponse(
        run_id=record.run_id,
        thread_id=record.thread_id,
        request_id=body.request_id,
        source_revision=binding.source_revision,
    )


def _request_key(binding: RoleOSBinding, request_id: str) -> str:
    identity = json.dumps([binding.company_id, binding.member_id, request_id], separators=(",", ":"), ensure_ascii=False)
    return "roleos-marketing:" + hashlib.sha256(identity.encode()).hexdigest()


def _in_scope(record: RunRecord | None, binding: RoleOSBinding) -> bool:
    if record is None:
        return False
    metadata = record.metadata
    request_id = metadata.get("roleos_request_id")
    return (
        record.thread_id == binding.thread_id
        and record.assistant_id == binding.assistant_id
        and record.user_id == make_safe_user_id(binding.native_owner_id)
        and isinstance(request_id, str)
        and bool(request_id)
        and record.idempotency_key == _request_key(binding, request_id)
        and bool(record.idempotency_fingerprint)
        and all(
            metadata.get(key) == value
            for key, value in (
                ("roleos_provenance", "roleos_work"),
                ("roleos_company_id", binding.company_id),
                ("roleos_member_id", binding.member_id),
                ("roleos_source_revision", binding.source_revision),
            )
        )
    )


def _unknown(binding: RoleOSBinding, *, run_id: str = "", request_id: str = "") -> RoleOSMarketingRunResponse:
    return RoleOSMarketingRunResponse(run_id=run_id, thread_id=binding.thread_id, request_id=request_id or run_id, source_revision=binding.source_revision, status="unknown", error="native run state is unavailable")


async def _scoped_run(run_id: str, request: Request, binding: RoleOSBinding) -> RunRecord | None:
    record = await get_run_manager(request).get(run_id, user_id=make_safe_user_id(binding.native_owner_id))
    return record if _in_scope(record, binding) else None


async def _receipt(record: RunRecord, request: Request) -> dict | None:
    token = set_current_user(SimpleNamespace(id=record.user_id))
    try:
        events = await get_run_event_store(request).list_events(record.thread_id, record.run_id, event_types=["run.delivery"])
    finally:
        reset_current_user(token)
    return next((event for event in events if event.get("thread_id") == record.thread_id and event.get("run_id") == record.run_id and event.get("event_type") == "run.delivery" and event.get("category") == "outputs"), None)


def _verified_paths(event: dict) -> tuple[list[str], str | None]:
    content = event.get("content")
    if (
        not isinstance(content, dict)
        or type(content.get("presented")) is not int
        or content["presented"] < 0
        or not isinstance(content.get("paths"), list)
        or not all(isinstance(path, str) for path in content["paths"])
        or not isinstance(content.get("by_tool"), dict)
    ):
        return [], "native delivery receipt is malformed"
    produced = content.get("produced_paths", [])
    verification = content.get("verification", {})
    if not produced and not verification:
        # Native worker emits this legitimate receipt for a prose-only run.
        return [], None
    if not isinstance(produced, list) or not produced or not all(isinstance(path, str) for path in produced):
        return [], "native delivery has no verified produced outputs"
    if verification != {"source": "outputs_changed", "requirement": "present_files_matches_produced_output"}:
        return [], "native delivery verification is unavailable"
    by_tool = content.get("by_tool")
    if not isinstance(by_tool, dict) or not isinstance(by_tool.get("present_files", []), list) or not all(isinstance(path, str) for path in by_tool.get("present_files", [])):
        return [], "native delivery presentation is malformed"
    # Reuse native output matching semantics, including directory presentation.
    verdict = _delivery_content_with_outputs(content, produced)
    if content.get("satisfied") is not True or verdict.get("satisfied") is not True or content.get("matched_paths") != verdict.get("matched_paths"):
        return [], "native produced output delivery is incomplete or mismatched"
    return verdict["matched_paths"], None


def _run_url(record: RunRecord) -> str:
    return "/api/internal/roleos/marketing/runs/" + quote(record.run_id, safe="")


async def _project_run(record: RunRecord, binding: RoleOSBinding, request: Request) -> RoleOSMarketingRunResponse:
    result = RoleOSMarketingRunResponse(run_id=record.run_id, thread_id=record.thread_id, request_id=record.metadata["roleos_request_id"], source_revision=binding.source_revision, status="unknown")
    if record.status not in {RunStatus.success, RunStatus.error, RunStatus.timeout, RunStatus.interrupted}:
        return result
    # The native worker stages terminal status before binding and persisting
    # its delivery receipt. This local task still owns terminalization.
    if record.task is not None and not record.task.done():
        return result
    result.status = "succeeded" if record.status == RunStatus.success else "failed"
    result.error = record.error or (f"native run ended with {record.status.value}" if result.status == "failed" else None)
    event = await _receipt(record, request)
    if event is None:
        result.status = "failed"
        result.error = result.error or "native terminal delivery receipt is missing"
        return result
    result.native_receipt = event
    result.native_receipt_ref = _run_url(record) + "/delivery"
    result.evidence_refs = [result.native_receipt_ref]
    paths, error = _verified_paths(event)
    if error is None:
        for path in paths:
            try:
                await asyncio.to_thread(verify_delivery_output, event["content"], path=path, run_id=record.run_id, thread_id=record.thread_id, user_id=record.user_id)
            except (OSError, ValueError):
                error = "native produced output bytes are unavailable or differ from the terminal receipt"
                break
    if error is not None:
        result.status = "failed"
        result.error = result.error or error
    elif result.status == "succeeded":
        result.artifact_refs = [_run_url(record) + "/artifacts/" + quote(path.lstrip("/"), safe="/") for path in paths]
    return result


@router.get("/marketing/runs/{run_id}", response_model=RoleOSMarketingRunResponse)
async def poll_marketing_run(run_id: str, request: Request) -> RoleOSMarketingRunResponse:
    _require_internal_roleos_request(request)
    binding = resolve_registered_roleos_marketing_binding(request)
    record = await _scoped_run(run_id, request, binding)
    return await _project_run(record, binding, request) if record is not None else _unknown(binding, run_id=run_id)


@router.get("/marketing/requests/{request_id:path}", response_model=RoleOSMarketingRunResponse)
async def recover_marketing_request(request_id: str, request: Request) -> RoleOSMarketingRunResponse:
    _require_internal_roleos_request(request)
    binding = resolve_registered_roleos_marketing_binding(request)
    record = await get_run_manager(request).get_by_idempotency_key(_request_key(binding, request_id), user_id=make_safe_user_id(binding.native_owner_id))
    return await _project_run(record, binding, request) if _in_scope(record, binding) else _unknown(binding, request_id=request_id)


@router.get("/marketing/runs/{run_id}/delivery")
async def read_marketing_delivery(run_id: str, request: Request) -> dict:
    _require_internal_roleos_request(request)
    binding = resolve_registered_roleos_marketing_binding(request)
    record = await _scoped_run(run_id, request, binding)
    event = await _receipt(record, request) if record is not None else None
    if event is None:
        raise HTTPException(status_code=404, detail="Native delivery not found")
    return event


@router.get("/marketing/runs/{run_id}/artifacts/{path:path}")
async def read_marketing_artifact(run_id: str, path: str, request: Request) -> FileResponse:
    _require_internal_roleos_request(request)
    binding = resolve_registered_roleos_marketing_binding(request)
    record = await _scoped_run(run_id, request, binding)
    event = await _receipt(record, request) if record is not None else None
    paths, error = _verified_paths(event) if event is not None else ([], "missing")
    virtual_path = "/" + path.lstrip("/")
    if record is None or record.status != RunStatus.success or error or virtual_path not in paths:
        raise HTTPException(status_code=404, detail="Native artifact not found")
    try:
        spool = await _prepare_verified_export(event["content"], path=virtual_path, run_id=record.run_id, thread_id=record.thread_id, user_id=record.user_id)
    except (OSError, ValueError):
        raise HTTPException(status_code=404, detail="Native artifact bytes are unavailable") from None
    try:
        # Stream the exact hashed spool, never reopen the mutable workspace path.
        _kind, mime = await asyncio.to_thread(_read_artifact_payload, spool, virtual_path, True)
        return _VerifiedArtifactResponse(spool, media_type=mime, headers=_build_attachment_headers(Path(virtual_path).name))
    except BaseException:
        spool.unlink(missing_ok=True)
        raise


__all__ = ["admit_marketing_run", "poll_marketing_run", "recover_marketing_request", "router"]
