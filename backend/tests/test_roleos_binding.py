"""Focused tests for the server-owned RoleOS Marketing binding."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.gateway.auth_disabled import AUTH_SOURCE_INTERNAL, AUTH_SOURCE_SESSION
from deerflow.agent_work.position import PositionRef
from deerflow.marketing.roleos_binding import (
    ROLEOS_BINDING_CONTEXT_KEY,
    RoleOSBinding,
    inject_roleos_binding_context,
)


@pytest.fixture
def _stub_app_config():
    from deerflow.config.app_config import AppConfig, reset_app_config, set_app_config

    set_app_config(AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}}))
    yield
    reset_app_config()


def _binding(*, thread_id: str = "marketing-thread", assistant_id: str = "lead_agent", **overrides) -> RoleOSBinding:
    values = {
        "company_id": "roleos",
        "department_id": "marketing",
        "source_role": "marketing",
        "member_id": "marketing",
        "native_owner_id": "roleos:marketing",
        "assistant_id": assistant_id,
        "thread_id": thread_id,
        "source_revision": "marketing-revision",
    }
    values.update(overrides)
    return RoleOSBinding(**values)


def test_roleos_binding_is_immutable_and_maps_position_without_changing_position_id():
    binding = _binding()

    with pytest.raises((TypeError, ValueError)):
        binding.thread_id = "other"  # type: ignore[misc]

    mapped = binding.to_position_ref(PositionRef(position_id="existing-position"))
    assert mapped == PositionRef(department_id="marketing", position_id="existing-position")

    with pytest.raises(ValueError, match="department"):
        binding.to_position_ref(PositionRef(department_id="sales", position_id="existing-position"))


def test_roleos_binding_pins_fixed_identity_thread_and_assistant():
    _binding().validate_marketing_identity(thread_id="marketing-thread", assistant_id="lead_agent")

    with pytest.raises(ValueError, match="fixed employee identity"):
        _binding(member_id="sales").validate_marketing_identity(thread_id="marketing-thread", assistant_id="lead_agent")
    with pytest.raises(ValueError, match="thread_id"):
        _binding().validate_marketing_identity(thread_id="other-thread", assistant_id="lead_agent")
    with pytest.raises(ValueError, match="fixed lead_agent"):
        _binding().validate_marketing_identity(thread_id="marketing-thread", assistant_id="other-agent")
    with pytest.raises(ValueError, match="fixed lead_agent"):
        _binding(assistant_id="custom-agent").validate_marketing_identity(thread_id="marketing-thread", assistant_id="custom-agent")


def test_roleos_binding_injection_is_runtime_only_and_clears_client_copies():
    config = {
        "roleos_binding": {"forged": True},
        "metadata": {ROLEOS_BINDING_CONTEXT_KEY: {"forged": True}, "safe": "kept"},
        "configurable": {ROLEOS_BINDING_CONTEXT_KEY: {"forged": True}, "thread_id": "marketing-thread"},
        "context": {ROLEOS_BINDING_CONTEXT_KEY: {"forged": True}, "user_id": "owner"},
    }
    inject_roleos_binding_context(config, _binding())

    assert config["context"][ROLEOS_BINDING_CONTEXT_KEY]["source_revision"] == "marketing-revision"
    assert ROLEOS_BINDING_CONTEXT_KEY not in config["configurable"]
    assert ROLEOS_BINDING_CONTEXT_KEY not in config["metadata"]
    assert ROLEOS_BINDING_CONTEXT_KEY not in config
    assert config["metadata"]["safe"] == "kept"


def test_external_config_binding_is_stripped():
    from app.gateway.services import strip_internal_context_keys

    config = {
        ROLEOS_BINDING_CONTEXT_KEY: {"company_id": "roleos"},
        "metadata": {ROLEOS_BINDING_CONTEXT_KEY: {"company_id": "roleos"}},
        "configurable": {ROLEOS_BINDING_CONTEXT_KEY: {"company_id": "roleos"}},
        "context": {ROLEOS_BINDING_CONTEXT_KEY: {"company_id": "roleos"}, "safe": 1},
    }
    strip_internal_context_keys(config)

    assert ROLEOS_BINDING_CONTEXT_KEY not in config
    assert ROLEOS_BINDING_CONTEXT_KEY not in config["metadata"]
    assert ROLEOS_BINDING_CONTEXT_KEY not in config["configurable"]
    assert ROLEOS_BINDING_CONTEXT_KEY not in config["context"]
    assert config["context"]["safe"] == 1


@pytest.mark.asyncio
async def test_internal_start_run_accepts_fixed_binding_and_injects_runtime_context(_stub_app_config):
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.store.memory import InMemoryStore

    from app.gateway.routers.thread_runs import RunCreateRequest
    from app.gateway.services import start_run
    from deerflow.persistence.thread_meta.memory import MemoryThreadMetaStore
    from deerflow.runtime import RunManager
    from deerflow.runtime.events.store.memory import MemoryRunEventStore
    from deerflow.runtime.runs.store.memory import MemoryRunStore

    run_store = MemoryRunStore()
    thread_store = MemoryThreadMetaStore(InMemoryStore())
    request = SimpleNamespace(
        headers={},
        state=SimpleNamespace(
            auth_source=AUTH_SOURCE_INTERNAL,
            user=SimpleNamespace(id="roleos:marketing", system_role="internal"),
        ),
        app=SimpleNamespace(
            state=SimpleNamespace(
                stream_bridge=SimpleNamespace(),
                run_manager=RunManager(store=run_store),
                checkpointer=InMemorySaver(),
                store=InMemoryStore(),
                run_event_store=MemoryRunEventStore(),
                run_events_config=None,
                thread_store=thread_store,
                checkpoint_channel_mode="full",
                scheduled_task_service=None,
            )
        ),
    )
    captured: dict[str, object] = {}

    async def fake_run_agent(*_args, **kwargs):
        captured["config"] = kwargs["config"]

    with patch("app.gateway.services.resolve_agent_factory", return_value=object()), patch("app.gateway.services.run_agent", side_effect=fake_run_agent):
        record = await start_run(
            RunCreateRequest(
                assistant_id="lead_agent",
                input={"messages": [{"role": "user", "content": "hello"}]},
                config={"context": {ROLEOS_BINDING_CONTEXT_KEY: {"member_id": "sales"}}},
                context={ROLEOS_BINDING_CONTEXT_KEY: {"member_id": "sales"}},
            ),
            "marketing-thread",
            request,
            roleos_binding=_binding(),
        )
        await record.task

    context = captured["config"]["context"]  # type: ignore[index]
    assert context[ROLEOS_BINDING_CONTEXT_KEY]["member_id"] == "marketing"  # type: ignore[index]
    assert context[ROLEOS_BINDING_CONTEXT_KEY]["thread_id"] == "marketing-thread"  # type: ignore[index]
    assert context[ROLEOS_BINDING_CONTEXT_KEY]["assistant_id"] == "lead_agent"  # type: ignore[index]
    assert context[ROLEOS_BINDING_CONTEXT_KEY]["source_revision"] == "marketing-revision"  # type: ignore[index]
    assert ROLEOS_BINDING_CONTEXT_KEY not in captured["config"]["configurable"]  # type: ignore[index]


@pytest.mark.asyncio
async def test_external_start_run_rejects_explicit_binding_and_mismatch_before_admission(_stub_app_config):
    from app.gateway.routers.thread_runs import RunCreateRequest
    from app.gateway.services import start_run

    request = SimpleNamespace(
        state=SimpleNamespace(auth_source=AUTH_SOURCE_SESSION, user=None),
        headers={},
        app=SimpleNamespace(state=SimpleNamespace(stream_bridge=object(), run_manager=object(), run_context=object())),
    )
    with patch("app.gateway.services.get_stream_bridge", return_value=object()), patch("app.gateway.services.get_run_manager", return_value=object()), patch("app.gateway.services.get_run_context", return_value=object()):
        with pytest.raises(HTTPException) as exc_info:
            await start_run(
                RunCreateRequest(input={"messages": [{"role": "user", "content": "hello"}]}),
                "marketing-thread",
                request,
                roleos_binding=_binding(),
            )
    assert exc_info.value.status_code == 403

    request.state.auth_source = AUTH_SOURCE_INTERNAL
    request.state.user = SimpleNamespace(id="roleos:marketing", system_role="internal")
    with patch("app.gateway.services.get_stream_bridge", return_value=object()), patch("app.gateway.services.get_run_manager", return_value=object()), patch("app.gateway.services.get_run_context", return_value=object()):
        with pytest.raises(HTTPException) as exc_info:
            await start_run(
                RunCreateRequest(input={"messages": [{"role": "user", "content": "hello"}]}),
                "marketing-thread",
                request,
                roleos_binding=_binding(thread_id="other-thread"),
            )
    assert exc_info.value.status_code == 409
