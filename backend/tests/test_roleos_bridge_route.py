"""Focused tests for the host-local RoleOS Marketing admission route."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException

from app.gateway.auth_disabled import AUTH_SOURCE_INTERNAL, AUTH_SOURCE_SESSION
from app.gateway.routers.roleos import admit_marketing_run
from app.gateway.run_models import RoleOSMarketingRunRequest
from app.gateway.services import register_roleos_marketing_binding
from deerflow.marketing.roleos_binding import RoleOSBinding


def _binding(*, thread_id: str = "marketing-thread", source_revision: str = "marketing-revision") -> RoleOSBinding:
    return RoleOSBinding(
        company_id="roleos",
        department_id="marketing",
        source_role="marketing",
        member_id="marketing",
        native_owner_id="roleos:marketing",
        assistant_id="lead_agent",
        thread_id=thread_id,
        source_revision=source_revision,
    )


def _request(binding: RoleOSBinding | None = None, *, internal: bool = True):
    app = SimpleNamespace(state=SimpleNamespace())
    if binding is not None:
        register_roleos_marketing_binding(app, binding)
    return SimpleNamespace(
        app=app,
        headers={},
        state=SimpleNamespace(auth_source=AUTH_SOURCE_INTERNAL if internal else AUTH_SOURCE_SESSION),
    )


def _body(**overrides) -> RoleOSMarketingRunRequest:
    values = {
        "company_id": "roleos",
        "member_id": "marketing",
        "request_id": "request-1",
        "source_revision": "marketing-revision",
        "thread_id": "marketing-thread",
        "objective": "Prepare a product brief",
        "input_refs": ["artifact://input/1"],
        "acceptance_criteria": ["artifact://brief/1"],
    }
    values.update(overrides)
    return RoleOSMarketingRunRequest(**values)


@pytest.mark.asyncio
async def test_internal_route_resolves_server_binding_and_projects_narrow_native_request():
    request = _request(_binding())
    record = SimpleNamespace(run_id="native-run-1", thread_id="marketing-thread", idempotency_reused=False)

    with patch("app.gateway.routers.roleos.start_run", new=AsyncMock(return_value=record)) as start:
        response = await admit_marketing_run(_body(), request)

    assert response.model_dump() == {
        "run_id": "native-run-1",
        "thread_id": "marketing-thread",
        "request_id": "request-1",
        "source_revision": "marketing-revision",
        "status": "accepted",
        "error": None,
        "artifact_refs": [],
        "evidence_refs": [],
        "native_receipt_ref": None,
        "native_receipt": None,
    }
    native_body, thread_id, forwarded_request = start.await_args.args
    assert thread_id == "marketing-thread"
    assert forwarded_request is request
    assert native_body.assistant_id == "lead_agent"
    assert native_body.input == {
        "messages": [{"role": "user", "content": "Prepare a product brief"}],
        "input_refs": ["artifact://input/1"],
    }
    assert native_body.context == {"non_interactive": True}
    assert native_body.metadata["roleos_request_id"] == "request-1"
    assert set(native_body.metadata) <= {
        "roleos_provenance",
        "roleos_company_id",
        "roleos_member_id",
        "roleos_request_id",
        "roleos_source_revision",
        "roleos_sender_member_id",
        "roleos_acceptance_criteria",
    }
    assert start.await_args.kwargs["roleos_binding"] == _binding()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "field,value",
    [
        ("company_id", "other-company"),
        ("member_id", "sales"),
        ("source_revision", "forged-revision"),
        ("thread_id", "other-thread"),
    ],
)
async def test_internal_route_rejects_forged_identity_before_start(field, value):
    request = _request(_binding())
    with patch("app.gateway.routers.roleos.start_run", new=AsyncMock()) as start:
        with pytest.raises(HTTPException) as exc_info:
            await admit_marketing_run(_body(**{field: value}), request)
    assert exc_info.value.status_code == 409
    start.assert_not_awaited()


@pytest.mark.asyncio
async def test_route_requires_internal_auth_and_registered_binding():
    with pytest.raises(HTTPException) as exc_info:
        await admit_marketing_run(_body(), _request(_binding(), internal=False))
    assert exc_info.value.status_code == 403

    with pytest.raises(HTTPException) as exc_info:
        await admit_marketing_run(_body(), _request(None))
    assert exc_info.value.status_code == 503


def test_roleos_envelope_rejects_arbitrary_authority_fields():
    with pytest.raises(ValueError):
        RoleOSMarketingRunRequest(**_body().model_dump(), assistant_id="forged", project_id="forged")


def test_target_thread_alias_is_normalized_without_changing_public_run_model():
    body = _body(thread_id="marketing-thread")
    payload = body.model_dump(exclude={"thread_id"}) | {"target_thread_id": "marketing-thread"}
    assert RoleOSMarketingRunRequest(**payload).thread_id == "marketing-thread"


def test_host_deployment_binding_is_loaded_from_roleos_env(tmp_path, monkeypatch):
    import json

    from app.gateway.services import load_roleos_marketing_binding_from_env

    binding_path = tmp_path / "binding.json"
    binding_path.write_text(
        json.dumps(
            {
                "company_id": "roleos",
                "source_revision": "marketing-revision",
                "members": [
                    {
                        "member_id": "marketing",
                        "native_owner_id": "roleos:marketing",
                        "assistant_id": "lead_agent",
                        "thread_id": "marketing-thread",
                        "source_revision": "marketing-revision",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("ROLEOS_BINDING_PATH", str(binding_path))
    monkeypatch.setenv("ROLEOS_MEMBER_ID", "marketing")

    assert load_roleos_marketing_binding_from_env() == _binding()
