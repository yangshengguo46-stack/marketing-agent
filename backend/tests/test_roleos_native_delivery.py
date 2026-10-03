"""Actual native store/worker/router acceptance; only agent execution is scripted."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore
from langgraph.types import Command
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.gateway.auth_middleware import AuthMiddleware
from app.gateway.internal_auth import create_internal_auth_headers
from app.gateway.routers.roleos import router
from app.gateway.services import register_roleos_marketing_binding
from deerflow.config.app_config import AppConfig, reset_app_config, set_app_config
from deerflow.config.paths import Paths, make_safe_user_id
from deerflow.config.run_events_config import RunEventsConfig
from deerflow.marketing.roleos_binding import RoleOSBinding
from deerflow.persistence.models.run_event import RunEventRow
from deerflow.persistence.run.model import RunRow
from deerflow.persistence.run.sql import RunRepository
from deerflow.persistence.thread_meta.memory import MemoryThreadMetaStore
from deerflow.runtime import RunManager, RunStatus
from deerflow.runtime.events.store.db import DbRunEventStore
from deerflow.runtime.runs.manager import ConflictError
from deerflow.runtime.runs.store.memory import MemoryRunStore

PREFIX = "/api/internal/roleos/marketing"
OWNER = make_safe_user_id("roleos:marketing")
BINDING = RoleOSBinding(
    company_id="roleos", department_id="marketing", source_role="marketing", member_id="marketing", native_owner_id="roleos:marketing", assistant_id="lead_agent", thread_id="marketing-thread", source_revision="marketing-revision"
)
WORK = dict(
    company_id="roleos",
    member_id="marketing",
    request_id="request-1",
    source_revision="marketing-revision",
    thread_id="marketing-thread",
    objective="Produce a report",
    input_refs=["artifact://input-only"],
    acceptance_criteria=["Deliver the native report"],
)


@pytest.fixture
async def native_store(tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'runs.db'}")
    async with engine.begin() as connection:
        await connection.run_sync(lambda conn: RunRow.__table__.create(conn))
        await connection.run_sync(lambda conn: RunEventRow.__table__.create(conn))
    sf = async_sessionmaker(engine, expire_on_commit=False)
    yield RunRepository(sf), DbRunEventStore(sf)
    await engine.dispose()


@pytest.mark.anyio
@pytest.mark.parametrize("durable", [False, True])
async def test_native_key_replays_across_managers_and_terminal_state(native_store, durable):
    store = native_store[0] if durable else MemoryRunStore()
    managers = [RunManager(store=store), RunManager(store=store)]
    args = dict(user_id=OWNER, metadata={"objective": "first"}, idempotency_key="roleos:one", idempotency_fingerprint="first")
    runs = await asyncio.gather(*(manager.create_or_reject("marketing-thread", "lead_agent", **args) for manager in managers))
    assert runs[0].run_id == runs[1].run_id
    assert sum(not run.idempotency_reused for run in runs) == 1
    await store.update_status(runs[0].run_id, "success")
    recovered = await RunManager(store=store).create_or_reject("marketing-thread", "lead_agent", **args)
    assert recovered.run_id == runs[0].run_id
    assert recovered.status == RunStatus.success
    assert recovered.idempotency_reused
    for changes in ({"idempotency_fingerprint": "changed"}, {"user_id": "other"}):
        with pytest.raises(ConflictError):
            await RunManager(store=store).create_or_reject("marketing-thread", "lead_agent", **{**args, **changes})
    with pytest.raises(ConflictError):
        await RunManager(store=store).create_or_reject("other-thread", "lead_agent", **args)


@pytest.fixture
async def native_app(native_store, tmp_path, monkeypatch):
    set_app_config(AppConfig.model_validate({"sandbox": {"use": "deerflow.sandbox.local:LocalSandboxProvider"}, "title": {"enabled": False}}))
    monkeypatch.setattr("deerflow.config.paths._paths", Paths(tmp_path / "home"))
    app = FastAPI()
    app.add_middleware(AuthMiddleware)
    app.include_router(router)
    store, events = native_store
    app.state.run_manager = RunManager(store=store, event_store=events)
    app.state.run_event_store = events
    app.state.thread_store = MemoryThreadMetaStore(InMemoryStore())
    app.state.checkpointer = InMemorySaver()
    app.state.store = InMemoryStore()
    app.state.run_events_config = RunEventsConfig(backend="db")
    app.state.scheduled_task_service = None
    app.state.stream_bridge = SimpleNamespace(publish=_noop, publish_end=_noop, cleanup=_noop)
    register_roleos_marketing_binding(app, BINDING)
    calls = []
    gate = asyncio.Event()
    mode = {"value": "material"}

    class Agent:
        async def aget_state(self, config):
            return SimpleNamespace(values={}, config=config, next=(), tasks=())

        async def astream(self, graph_input, config=None, **_kwargs):
            calls.append(graph_input)
            await gate.wait()
            if mode["value"] == "error":
                raise RuntimeError("scripted model failure")
            if mode["value"] in {"material", "mismatch"}:
                from deerflow.config.paths import get_paths
                from deerflow.runtime.user_context import get_effective_user_id

                path = get_paths().resolve_virtual_path(BINDING.thread_id, "/mnt/user-data/outputs/report 文.md", user_id=get_effective_user_id())
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(mode.get("content", "native generated report"), encoding="utf-8")
                artifact = "/mnt/user-data/outputs/report 文.md" if mode["value"] == "material" else "/mnt/user-data/outputs/input.md"
                journal = config["configurable"]["__pregel_runtime"].context["__run_journal"]
                journal._remember_current_run_tool_calls(AIMessage(content="", tool_calls=[{"id": "present", "name": "present_files", "args": {}}]), caller="lead_agent")
                journal.on_tool_end(Command(update={"artifacts": [artifact], "messages": [ToolMessage("Presented", tool_call_id="present")]}), run_id=uuid4())
            yield {"messages": []}

    monkeypatch.setattr("app.gateway.services.resolve_agent_factory", lambda _assistant: lambda **_kwargs: Agent())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://native") as client:
        yield SimpleNamespace(app=app, client=client, store=store, events=events, calls=calls, gate=gate, mode=mode)
    gate.set()
    for run in list(app.state.run_manager._runs.values()):
        if run.task:
            await run.task
    reset_app_config()


async def _noop(*_args, **_kwargs):
    return None


async def _finish(env, run_id):
    env.gate.set()
    record = await env.app.state.run_manager.get(run_id, user_id=OWNER)
    await record.task
    return record


@pytest.mark.anyio
async def test_http_replay_recovers_actual_worker_receipt_and_readable_file(native_app):
    env = native_app
    headers = create_internal_auth_headers()
    first, replay = await asyncio.gather(*(env.client.post(PREFIX + "/runs", headers=headers, json=WORK) for _ in range(2)))
    assert first.status_code == replay.status_code == 202
    run_id = first.json()["run_id"]
    assert replay.json()["run_id"] == run_id
    polling = await env.client.get(PREFIX + f"/runs/{run_id}", headers=headers)
    assert polling.json()["status"] == "unknown"
    await _finish(env, run_id)
    result = await env.client.get(PREFIX + f"/runs/{run_id}", headers=headers)
    assert result.status_code == 200
    receipt = result.json()
    assert receipt["status"] == "succeeded"
    assert receipt["native_receipt"]["content"]["verification"]["source"] == "outputs_changed"
    assert receipt["native_receipt"]["content"]["matched_paths"] == ["/mnt/user-data/outputs/report 文.md"]
    assert len(receipt["artifact_refs"]) == 1
    assert receipt["evidence_refs"] == [receipt["native_receipt_ref"]]
    artifact = await env.client.get(receipt["artifact_refs"][0], headers=headers)
    assert artifact.status_code == 200
    assert artifact.text == "native generated report"
    delivery = await env.client.get(receipt["native_receipt_ref"], headers=headers)
    assert delivery.json() == receipt["native_receipt"]
    env.app.state.run_manager = RunManager(store=env.store, event_store=env.events)
    restored = await env.client.post(PREFIX + "/runs", headers=headers, json=WORK)
    assert restored.status_code == 202
    assert restored.json()["run_id"] == run_id
    recovered = await env.client.get(PREFIX + "/requests/request-1", headers=headers)
    assert recovered.json() == receipt
    assert len(env.calls) == 1
    conflict = await env.client.post(PREFIX + "/runs", headers=headers, json={**WORK, "objective": "different"})
    assert conflict.status_code == 409
    unknown = await env.client.get(PREFIX + "/requests/never-submitted", headers=headers)
    assert unknown.json()["status"] == "unknown"
    assert unknown.json()["request_id"] == "never-submitted"
    denied = await env.client.get(PREFIX + f"/runs/{run_id}/artifacts/mnt/user-data/outputs/input.md", headers=headers)
    assert denied.status_code == 404
    no_auth = await env.client.get(receipt["artifact_refs"][0])
    assert no_auth.status_code in {401, 403}


@pytest.mark.anyio
@pytest.mark.parametrize("mode,status", [("empty", "succeeded"), ("mismatch", "failed"), ("error", "failed")])
async def test_http_terminal_receipt_semantics(native_app, mode, status):
    env = native_app
    env.mode["value"] = mode
    headers = create_internal_auth_headers()
    work = {**WORK, "objective": "Answer only", "acceptance_criteria": ["Answer in prose"]} if mode == "empty" else WORK
    response = await env.client.post(PREFIX + "/runs", headers=headers, json=work)
    run_id = response.json()["run_id"]
    await _finish(env, run_id)
    result = (await env.client.get(PREFIX + f"/runs/{run_id}", headers=headers)).json()
    assert result["status"] == status
    assert result["artifact_refs"] == []
    assert result["native_receipt"]["event_type"] == "run.delivery"
    if mode == "empty":
        assert result["native_receipt"]["content"]["presented"] == 0
    else:
        assert result["error"]


@pytest.mark.anyio
async def test_http_scope_and_missing_receipt_fail_closed(native_app):
    env = native_app
    headers = create_internal_auth_headers()
    response = await env.client.post(PREFIX + "/runs", headers=headers, json=WORK)
    run_id = response.json()["run_id"]
    env.mode["value"] = "empty"
    await _finish(env, run_id)
    record = await env.app.state.run_manager.get(run_id)
    await env.events.delete_by_thread(BINDING.thread_id, user_id=OWNER)
    record.metadata["artifact_refs"] = ["artifact://forged"]
    missing = (await env.client.get(PREFIX + f"/runs/{run_id}", headers=headers)).json()
    assert missing["status"] == "failed"
    assert missing["artifact_refs"] == missing["evidence_refs"] == []
    for status in (RunStatus.timeout, RunStatus.interrupted, RunStatus.error):
        record.status = status
        result = (await env.client.get(PREFIX + f"/runs/{run_id}", headers=headers)).json()
        assert result["status"] == "failed"
    record.status = RunStatus.success
    for field, value in (("user_id", "other"), ("thread_id", "other-thread"), ("assistant_id", "other")):
        original = getattr(record, field)
        setattr(record, field, value)
        result = (await env.client.get(PREFIX + f"/runs/{run_id}", headers=headers)).json()
        assert result["status"] == "unknown"
        assert (await env.client.get(PREFIX + f"/runs/{run_id}/delivery", headers=headers)).status_code == 404
        assert (await env.client.get(PREFIX + f"/runs/{run_id}/artifacts/mnt/user-data/outputs/report.md", headers=headers)).status_code == 404
        setattr(record, field, original)
    for key in ("roleos_provenance", "roleos_company_id", "roleos_member_id", "roleos_source_revision"):
        original = record.metadata[key]
        record.metadata[key] = "other"
        result = (await env.client.get(PREFIX + f"/runs/{run_id}", headers=headers)).json()
        assert result["status"] == "unknown"
        record.metadata[key] = original
    unknown = (await env.client.get(PREFIX + "/runs/missing", headers=headers)).json()
    assert unknown["status"] == "unknown"


@pytest.mark.anyio
async def test_pending_http_replay_after_backend_reconstruction_does_not_launch_worker(native_app):
    env = native_app
    headers = create_internal_auth_headers()
    response = await env.client.post(PREFIX + "/runs", headers=headers, json=WORK)
    run_id = response.json()["run_id"]
    original = await env.app.state.run_manager.get(run_id)
    env.app.state.run_manager = RunManager(store=env.store, event_store=env.events)
    recovered = await env.client.get(PREFIX + "/requests/request-1", headers=headers)
    assert recovered.json()["run_id"] == run_id
    assert recovered.json()["status"] == "unknown"
    replay = await env.client.post(PREFIX + "/runs", headers=headers, json=WORK)
    assert replay.status_code == 202
    assert replay.json()["run_id"] == run_id
    env.gate.set()
    await original.task
    terminal = (await env.client.get(PREFIX + "/requests/request-1", headers=headers)).json()
    assert terminal["status"] == "succeeded"
    assert len(env.calls) == 1


@pytest.mark.anyio
async def test_missing_actual_output_fails_terminal_delivery_and_read(native_app):
    env = native_app
    headers = create_internal_auth_headers()
    response = await env.client.post(PREFIX + "/runs", headers=headers, json=WORK)
    run_id = response.json()["run_id"]
    await _finish(env, run_id)
    result = (await env.client.get(PREFIX + f"/runs/{run_id}", headers=headers)).json()
    assert result["status"] == "succeeded"
    from deerflow.config.paths import get_paths

    actual = get_paths().resolve_virtual_path(BINDING.thread_id, "/mnt/user-data/outputs/report 文.md", user_id=OWNER)
    actual.unlink()
    result_missing = (await env.client.get(PREFIX + f"/runs/{run_id}", headers=headers)).json()
    assert result_missing["status"] == "failed"
    assert result_missing["artifact_refs"] == []
    assert result_missing["native_receipt"] == result["native_receipt"]
    read = await env.client.get(result["artifact_refs"][0], headers=headers)
    assert read.status_code == 404
    # Replacing a verified output path with a symlink to an input must not export it.
    inputs = get_paths().resolve_virtual_path(BINDING.thread_id, "/mnt/user-data/uploads/private.md", user_id=OWNER)
    inputs.parent.mkdir(parents=True, exist_ok=True)
    inputs.write_text("input secret")
    actual.symlink_to(inputs)
    assert (await env.client.get(result["artifact_refs"][0], headers=headers)).status_code == 404


@pytest.mark.anyio
async def test_native_payload_fingerprint_and_key_remain_after_snapshot(native_store):
    store, _events = native_store
    manager = RunManager(store=store)
    first = await manager.create_or_reject("marketing-thread", "lead_agent", user_id=OWNER, idempotency_key="native:key", kwargs={"input": {"objective": "first"}})
    await manager.set_status(first.run_id, RunStatus.success)
    await manager.persist_current_status(first.run_id)
    peer = RunManager(store=store)
    repeat = await peer.create_or_reject("marketing-thread", "lead_agent", user_id=OWNER, idempotency_key="native:key", kwargs={"input": {"objective": "first"}})
    assert repeat.run_id == first.run_id
    with pytest.raises(ConflictError):
        await peer.create_or_reject("marketing-thread", "lead_agent", user_id=OWNER, idempotency_key="native:key", kwargs={"input": {"objective": "changed"}})


@pytest.mark.anyio
async def test_malformed_native_receipt_cannot_succeed(native_app):
    env = native_app
    env.mode["value"] = "empty"
    headers = create_internal_auth_headers()
    run_id = (await env.client.post(PREFIX + "/runs", headers=headers, json=WORK)).json()["run_id"]
    await _finish(env, run_id)
    await env.events.delete_by_thread(BINDING.thread_id, user_id=OWNER)
    from deerflow.runtime.user_context import reset_current_user, set_current_user

    token = set_current_user(SimpleNamespace(id=OWNER))
    try:
        await env.events.put_if_absent(thread_id=BINDING.thread_id, run_id=run_id, event_type="run.delivery", category="outputs", content={})
    finally:
        reset_current_user(token)
    result = (await env.client.get(PREFIX + f"/runs/{run_id}", headers=headers)).json()
    assert result["status"] == "failed"
    assert result["artifact_refs"] == []


@pytest.mark.anyio
@pytest.mark.parametrize("durable", [False, True])
async def test_native_atomic_store_key_cannot_be_bypassed_by_legacy_alias(native_store, durable):
    from deerflow.runtime.runs.store.base import RunIdempotencyConflict

    store = native_store[0] if durable else MemoryRunStore()
    args = dict(thread_id="marketing-thread", user_id=OWNER, owner_worker_id="one", lease_expires_at=None, idempotency_key="native:direct", idempotency_fingerprint="same")
    first, _ = await store.create_run_atomic("run-one", **args)
    await store.update_status("run-one", "success")
    with pytest.raises(RunIdempotencyConflict):
        await store.create_run_atomic("run-two", **args)
    assert (await store.get_by_idempotency_key("native:direct", user_id=OWNER))["run_id"] == first["run_id"]


@pytest.mark.anyio
async def test_http_recovery_escapes_full_request_key(native_app):
    env = native_app
    env.mode["value"] = "empty"
    headers = create_internal_auth_headers()
    work = {**WORK, "request_id": "request/文#?", "objective": "Answer in prose", "acceptance_criteria": ["Answer only"]}
    response = await env.client.post(PREFIX + "/runs", headers=headers, json=work)
    assert response.status_code == 202
    run_id = response.json()["run_id"]
    await _finish(env, run_id)
    recovered = await env.client.get(PREFIX + "/requests/request%2F%E6%96%87%23%3F", headers=headers)
    assert recovered.json()["run_id"] == run_id
    assert recovered.json()["request_id"] == "request/文#?"
    assert recovered.json()["status"] == "succeeded"


@pytest.mark.anyio
async def test_http_admission_rejects_public_auth_and_forged_authority(native_app):
    env = native_app
    response = await env.client.post(PREFIX + "/runs", headers={"Authorization": "Bearer public-token"}, json=WORK)
    assert response.status_code in {401, 403}
    headers = create_internal_auth_headers()
    forged = await env.client.post(PREFIX + "/runs", headers=headers, json={**WORK, "roleos_binding": BINDING.model_dump()})
    assert forged.status_code == 422
    mismatch = await env.client.post(PREFIX + "/runs", headers=headers, json={**WORK, "member_id": "sales"})
    assert mismatch.status_code == 409
    # A header from a trusted caller cannot choose a different employee owner.
    headers["X-DeerFlow-Owner-User-Id"] = "other-owner"
    run_id = (await env.client.post(PREFIX + "/runs", headers=headers, json=WORK)).json()["run_id"]
    record = await _finish(env, run_id)
    assert record.user_id == OWNER
    assert (await env.client.get(PREFIX + f"/runs/{run_id}", headers=create_internal_auth_headers())).json()["status"] == "succeeded"


@pytest.mark.anyio
async def test_native_key_replays_after_sql_engine_reopen(native_store, tmp_path):
    store, _events = native_store
    original = await RunManager(store=store).create_or_reject("marketing-thread", "lead_agent", user_id=OWNER, idempotency_key="native:reopen", kwargs={"input": {"objective": "once"}})
    await store.update_status(original.run_id, "success")
    await store._sf.kw["bind"].dispose()
    reopened = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'runs.db'}")
    try:
        rebuilt_store = RunRepository(async_sessionmaker(reopened, expire_on_commit=False))
        result = await RunManager(store=rebuilt_store).create_or_reject("marketing-thread", "lead_agent", user_id=OWNER, idempotency_key="native:reopen", kwargs={"input": {"objective": "once"}})
        assert result.run_id == original.run_id
        assert result.status == RunStatus.success
        assert result.idempotency_reused
        assert (await RunManager(store=rebuilt_store).get_by_idempotency_key("native:reopen", user_id=OWNER)).run_id == original.run_id
    finally:
        await reopened.dispose()


@pytest.mark.anyio
async def test_later_run_cannot_export_its_bytes_under_earlier_native_receipt(native_app):
    env = native_app
    headers = create_internal_auth_headers()
    env.mode["content"] = "report A"
    first_id = (await env.client.post(PREFIX + "/runs", headers=headers, json=WORK)).json()["run_id"]
    await _finish(env, first_id)
    # Do not poll A before B: checksums must be captured at native terminal persistence.
    env.mode["content"] = "report B"
    second_id = (await env.client.post(PREFIX + "/runs", headers=headers, json={**WORK, "request_id": "request-2"})).json()["run_id"]
    await _finish(env, second_id)
    first = (await env.client.get(PREFIX + f"/runs/{first_id}", headers=headers)).json()
    second = (await env.client.get(PREFIX + f"/runs/{second_id}", headers=headers)).json()
    assert first["status"] == "failed"
    assert first["artifact_refs"] == []
    assert second["status"] == "succeeded"
    path = "/mnt/user-data/outputs/report 文.md"
    first_digest = first["native_receipt"]["content"]["artifact_checksums"][path]
    second_digest = second["native_receipt"]["content"]["artifact_checksums"][path]
    assert first_digest["sha256"] != second_digest["sha256"]
    assert first_digest["source_run_id"] == first_id
    assert second_digest["source_run_id"] == second_id
    assert first_digest["source_thread_id"] == second_digest["source_thread_id"] == BINDING.thread_id
    assert first_digest["version"] == second_digest["version"] == "sha256-v1"
    from urllib.parse import quote

    old_ref = PREFIX + f"/runs/{first_id}/artifacts/" + quote(path.lstrip("/"), safe="/")
    assert (await env.client.get(old_ref, headers=headers)).status_code == 404
    assert (await env.client.get(second["artifact_refs"][0], headers=headers)).text == "report B"


@pytest.mark.anyio
async def test_native_reader_serves_same_verified_bytes_when_workspace_changes(native_app, monkeypatch):
    env = native_app
    headers = create_internal_auth_headers()
    env.mode["content"] = "verified A"
    run_id = (await env.client.post(PREFIX + "/runs", headers=headers, json=WORK)).json()["run_id"]
    await _finish(env, run_id)
    result = (await env.client.get(PREFIX + f"/runs/{run_id}", headers=headers)).json()
    from app.gateway.routers.artifacts import _read_artifact_payload
    from deerflow.config.paths import get_paths

    original = get_paths().resolve_virtual_path(BINDING.thread_id, "/mnt/user-data/outputs/report 文.md", user_id=OWNER)

    def replace_after_verification(actual_path, path, download):
        original.write_text("unrelated B")
        return _read_artifact_payload(actual_path, path, download)

    monkeypatch.setattr("app.gateway.routers.roleos._read_artifact_payload", replace_after_verification)
    read = await env.client.get(result["artifact_refs"][0], headers=headers)
    assert read.status_code == 200
    assert read.text == "verified A"


@pytest.mark.anyio
@pytest.mark.parametrize("field,value", [("source_run_id", "other-run"), ("source_thread_id", "other-thread"), ("version", "other-version"), ("sha256", "0" * 64), ("size", 1000)])
async def test_native_export_rejects_checksum_or_source_lineage_mismatch(native_app, field, value):
    from deerflow.runtime.user_context import reset_current_user, set_current_user

    env = native_app
    headers = create_internal_auth_headers()
    run_id = (await env.client.post(PREFIX + "/runs", headers=headers, json=WORK)).json()["run_id"]
    await _finish(env, run_id)
    result = (await env.client.get(PREFIX + f"/runs/{run_id}", headers=headers)).json()
    artifact_ref = result["artifact_refs"][0]
    event = result["native_receipt"]
    event["content"]["artifact_checksums"]["/mnt/user-data/outputs/report 文.md"][field] = value
    await env.events.delete_by_thread(BINDING.thread_id, user_id=OWNER)
    token = set_current_user(SimpleNamespace(id=OWNER))
    try:
        await env.events.put_if_absent(thread_id=BINDING.thread_id, run_id=run_id, event_type="run.delivery", category="outputs", content=event["content"])
    finally:
        reset_current_user(token)
    rejected = (await env.client.get(PREFIX + f"/runs/{run_id}", headers=headers)).json()
    assert rejected["status"] == "failed"
    assert rejected["artifact_refs"] == []
    assert (await env.client.get(artifact_ref, headers=headers)).status_code == 404


@pytest.mark.anyio
async def test_poll_waits_for_native_checksum_and_receipt_persistence(native_app, monkeypatch):
    from threading import Event

    from deerflow.runtime.runs import delivery

    env = native_app
    entered = Event()
    release = Event()
    original = delivery.bind_delivery_checksums

    def blocked_checksums(*args, **kwargs):
        entered.set()
        assert release.wait(timeout=10)
        return original(*args, **kwargs)

    monkeypatch.setattr(delivery, "bind_delivery_checksums", blocked_checksums)
    admitted = await env.client.post(PREFIX + "/runs", headers=create_internal_auth_headers(), json=WORK)
    run_id = admitted.json()["run_id"]
    env.gate.set()
    try:
        assert await asyncio.to_thread(entered.wait, 10)
        record = await env.app.state.run_manager.get(run_id, user_id=OWNER)
        assert record.status == RunStatus.success
        pending = await env.client.get(PREFIX + "/runs/" + run_id, headers=create_internal_auth_headers())
        assert pending.json()["status"] == "unknown"
        assert pending.json()["error"] is None
    finally:
        release.set()
        await _finish(env, run_id)
    terminal = await env.client.get(PREFIX + "/runs/" + run_id, headers=create_internal_auth_headers())
    assert terminal.json()["status"] == "succeeded"


@pytest.mark.anyio
async def test_missing_output_during_checksum_capture_fails_native_run(native_app, monkeypatch):
    from deerflow.config.paths import get_paths
    from deerflow.runtime.runs import delivery

    env = native_app
    original = delivery.bind_delivery_checksums

    def remove_before_capture(content, **kwargs):
        for path in content.get("matched_paths", []):
            get_paths().resolve_virtual_path(kwargs["thread_id"], path, user_id=kwargs["user_id"]).unlink()
        return original(content, **kwargs)

    monkeypatch.setattr(delivery, "bind_delivery_checksums", remove_before_capture)
    admitted = await env.client.post(PREFIX + "/runs", headers=create_internal_auth_headers(), json=WORK)
    run_id = admitted.json()["run_id"]
    record = await _finish(env, run_id)
    assert record.status == RunStatus.error
    terminal = await env.client.get(PREFIX + "/runs/" + run_id, headers=create_internal_auth_headers())
    assert terminal.json()["status"] == "failed"
    assert terminal.json()["native_receipt"]["content"]["artifact_checksum_error"]
    assert terminal.json()["artifact_refs"] == []


def _artifact_asgi_scope(ref, headers):
    from urllib.parse import unquote

    return {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "method": "GET",
        "scheme": "http",
        "path": unquote(ref),
        "raw_path": ref.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(key.lower().encode(), value.encode()) for key, value in headers.items()],
        "client": ("127.0.0.1", 1),
        "server": ("native", 80),
        "http_version": "1.1",
    }


@pytest.mark.anyio
@pytest.mark.parametrize("case", ["normal", "range_valid", "range_multipart", "range_malformed", "range_unsatisfiable", "disconnect", "cancel_send"])
async def test_native_verified_export_cleanup_owns_response_lifecycle(native_app, monkeypatch, case):
    from app.gateway.routers import roleos

    env = native_app
    headers = create_internal_auth_headers()
    run_id = (await env.client.post(PREFIX + "/runs", headers=headers, json=WORK)).json()["run_id"]
    await _finish(env, run_id)
    ref = (await env.client.get(PREFIX + "/runs/" + run_id, headers=headers)).json()["artifact_refs"][0]
    created = []
    original = roleos.spool_verified_delivery_output

    def tracked(*args, **kwargs):
        path = original(*args, **kwargs)
        created.append(path)
        return path

    monkeypatch.setattr(roleos, "spool_verified_delivery_output", tracked)
    try:
        if case in {"disconnect", "cancel_send"}:

            async def receive():
                await asyncio.Event().wait()

            async def send(message):
                if message["type"] == "http.response.body":
                    if case == "cancel_send":
                        raise asyncio.CancelledError
                    raise OSError("disconnected client")

            with pytest.raises(asyncio.CancelledError if case == "cancel_send" else OSError):
                await env.app(_artifact_asgi_scope(ref, headers), receive, send)
        else:
            ranges = {"range_valid": "bytes=0-5", "range_multipart": "bytes=0-1,4-5", "range_malformed": "bytes=bad", "range_unsatisfiable": "bytes=999999-"}
            if case in ranges:
                headers["Range"] = ranges[case]
            response = await env.client.get(ref, headers=headers)
            assert response.status_code == {"normal": 200, "range_valid": 206, "range_multipart": 206, "range_malformed": 400, "range_unsatisfiable": 416}[case]
            if case == "normal":
                assert response.text == "native generated report"
            elif case == "range_valid":
                assert response.text == "native"
                assert response.headers["content-range"] == "bytes 0-5/23"
            elif case == "range_multipart":
                assert "multipart/byteranges" in response.headers["content-type"]
                assert b"na\r\n" in response.content and b"ve\r\n" in response.content
        assert created
        assert all(not path.exists() for path in created)
    finally:
        for path in created:
            path.unlink(missing_ok=True)


@pytest.mark.anyio
async def test_native_export_cancellation_while_spooling_cleans_eventual_file(native_app, monkeypatch):
    from threading import Event

    from app.gateway.routers import roleos

    env = native_app
    headers = create_internal_auth_headers()
    run_id = (await env.client.post(PREFIX + "/runs", headers=headers, json=WORK)).json()["run_id"]
    await _finish(env, run_id)
    ref = (await env.client.get(PREFIX + "/runs/" + run_id, headers=headers)).json()["artifact_refs"][0]
    created = []
    entered = Event()
    release = Event()
    finished = Event()
    original = roleos.spool_verified_delivery_output

    def delayed_return(*args, **kwargs):
        path = original(*args, **kwargs)
        created.append(path)
        entered.set()
        try:
            assert release.wait(timeout=10)
            return path
        finally:
            finished.set()

    monkeypatch.setattr(roleos, "spool_verified_delivery_output", delayed_return)
    request_task = asyncio.create_task(env.client.get(ref, headers=headers))
    try:
        assert await asyncio.to_thread(entered.wait, 10)
        assert created[0].exists()
        request_task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await request_task
        release.set()
        assert await asyncio.to_thread(finished.wait, 10)
        # Thread completion and cleanup callback are delivered on the event loop.
        for _ in range(100):
            if not created[0].exists():
                break
            await asyncio.sleep(0.01)
        assert not created[0].exists()
    finally:
        release.set()
        await asyncio.to_thread(finished.wait, 10)
        for path in created:
            path.unlink(missing_ok=True)
