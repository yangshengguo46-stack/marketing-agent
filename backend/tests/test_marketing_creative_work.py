from __future__ import annotations

from datetime import UTC, datetime

import pytest

from deerflow.agent_work.authority import RoleAuthority
from deerflow.agent_work.meaning import ExpectedArtifact, RunMode, SpeechAct, build_interpretation_frame
from deerflow.agent_work.position import PositionRef
from deerflow.incubation.contracts import ArtifactEnvelope, LogicalAccountRef, ProjectRef
from deerflow.marketing.creative import (
    CandidateSample,
    ColdRead,
    EditInstruction,
    ExplorationRoute,
    ExplorationRun,
    compare_creative,
    develop_creative_work,
    explore_creative,
    read_creative_candidate,
)
from deerflow.marketing.position import MarketingPositionBinding, MarketingPositionRuntime

PROJECT = ProjectRef(owner_user_id="owner", project_id="project")
ACCOUNT = LogicalAccountRef(**PROJECT.model_dump(), logical_account_id="account")
POSITION = PositionRef(position_id="marketing")
TYPES = ("creative_candidate", "creative_cold_read", "creative_comparison", "creative_developed_work")
AUTHORITY = RoleAuthority(mission="creative work", writable_artifact_types=TYPES)


class Repository:
    def __init__(self):
        self.artifacts = {}
        self.put_calls = 0

    async def list_artifacts(self, project, *, logical_account=None, artifact_type=None):
        # Deliberately return all scopes: the service must enforce its own boundary.
        return list(self.artifacts.values())

    async def put_artifact(self, artifact):
        self.put_calls += 1
        self.artifacts.setdefault(artifact.artifact_id, artifact)
        return self.artifacts[artifact.artifact_id]


def seal(kind, payload, *, project=PROJECT, account=ACCOUNT, parents=()):
    return ArtifactEnvelope.seal(project=project, logical_account=account, artifact_type=kind, version=1, payload=payload, parents=parents, created_at=datetime.now(UTC), source_thread_id="thread", source_run_id="run")


def setup(*, authority=AUTHORITY, speech_act=SpeechAct.CREATE):
    repository = Repository()
    subject = seal("subject_snapshot", {"subject": "直播机构"}, account=None)
    repository.artifacts[subject.artifact_id] = subject
    binding = MarketingPositionBinding(project=PROJECT, logical_account=ACCOUNT, position_ref=POSITION, subject_artifact_ids=(subject.artifact_id,))
    runtime = MarketingPositionRuntime(binding=binding, authority=authority, repository=repository)
    frame = build_interpretation_frame(
        source_message_ref="message", speech_act=speech_act, run_mode=RunMode.INTERACTIVE, position_ref=POSITION, desired_outcome="create a sample", expected_artifact=ExpectedArtifact.ANSWER, authorization=authority
    )
    return repository, runtime, frame, subject


def sample(candidate_id="one", route_id="route", **changes):
    return CandidateSample(candidate_id=candidate_id, route_id=route_id, title="开场", sample="先回应一个新主播的具体问题。", rationale="作者相信这更有说服力；这不是受众证据。", core="以具体问题建立理解", **changes)


async def explore(runtime, frame, *, candidates=None, routes=None, budget=2):
    return await explore_creative(
        runtime=runtime, frame=frame, routes=(ExplorationRoute(route_id="route", question="怎样把开场讲清楚？"),) if routes is None else routes, candidates=(sample(),) if candidates is None else candidates, budget=budget
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("route_count", [1, 2, 3])
async def test_optional_routes_store_candidates_with_exact_parents_and_replay(route_count):
    repository, runtime, frame, subject = setup()
    routes = tuple(ExplorationRoute(route_id=f"r{i}", question="另一种表达？", material_scope=(subject.artifact_id,), max_candidates=1) for i in range(route_count))
    candidates = tuple(sample(f"c{i}", f"r{i}", source_artifact_ids=(subject.artifact_id,)) for i in range(route_count))
    result = await explore(runtime, frame, routes=routes, candidates=candidates, budget=route_count)
    assert len(result.candidate_artifact_ids) == route_count
    for artifact_id in result.candidate_artifact_ids:
        artifact = repository.artifacts[artifact_id]
        assert artifact.project == PROJECT and artifact.logical_account == ACCOUNT
        assert {p.artifact_id for p in artifact.parents} == {subject.artifact_id, result.frame_artifact_id}
        assert artifact.payload["binding"] == runtime.binding.model_dump(mode="json")
    puts = repository.put_calls
    assert await explore(runtime, frame, routes=routes, candidates=candidates, budget=route_count) == result
    assert repository.put_calls == puts


@pytest.mark.asyncio
async def test_unnecessary_exploration_is_skipped_without_writes():
    repository, runtime, frame, _ = setup()
    result = await explore(runtime, frame, routes=(), candidates=(), budget=0)
    assert result.candidates == () and result.candidate_artifact_ids == ()
    assert result.frame_artifact_id is None
    assert "exploration_skipped" in result.limitations
    assert repository.put_calls == 0


@pytest.mark.asyncio
async def test_skip_at_limit_preserves_all_limitations_and_roundtrips_without_writes():
    repository, runtime, frame, _ = setup()
    limitations = tuple(f"limitation-{i}" for i in range(24))
    kwargs = dict(runtime=runtime, frame=frame, routes=(), candidates=(), budget=0, limitations=limitations)
    result = await explore_creative(**kwargs)
    assert result.limitations == (*limitations, "exploration_skipped")
    assert ExplorationRun.model_validate(result.model_dump(mode="json")) == result
    assert await explore_creative(**kwargs) == result
    assert result.frame_artifact_id is None and result.candidate_artifact_ids == ()
    assert repository.put_calls == 0
    with pytest.raises(ValueError):
        await explore_creative(**(kwargs | {"limitations": (*limitations, "too-many")}))
    assert repository.put_calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["routes", "route_limit", "budget", "unknown_route", "duplicate", "negative", "unused_route"])
async def test_bounds_reject_before_writes(case):
    repository, runtime, frame, _ = setup()
    routes = (ExplorationRoute(route_id="route", question="问题", max_candidates=1),)
    candidates = (sample(),)
    budget = 2
    if case == "routes":
        routes = tuple(ExplorationRoute(route_id=f"r{i}", question="问题") for i in range(4))
    elif case == "route_limit":
        candidates = (sample(), sample("two"))
    elif case == "budget":
        budget = 0
    elif case == "unknown_route":
        candidates = (sample(route_id="unknown"),)
    elif case == "duplicate":
        candidates = (sample(), sample())
    elif case == "negative":
        budget = -1
    else:
        candidates = ()
    with pytest.raises(ValueError):
        await explore(runtime, frame, routes=routes, candidates=candidates, budget=budget)
    assert repository.put_calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["owner", "project", "account", "missing"])
async def test_source_parent_must_exist_in_binding_scope(scope):
    repository, runtime, frame, _ = setup()
    project, account = PROJECT, ACCOUNT
    if scope == "owner":
        project = ProjectRef(owner_user_id="other", project_id="project")
        account = None
    elif scope == "project":
        project = PROJECT.model_copy(update={"project_id": "other"})
        account = None
    elif scope == "account":
        account = ACCOUNT.model_copy(update={"logical_account_id": "other"})
    parent = seal("source", {"text": "material"}, project=project, account=account)
    if scope != "missing":
        repository.artifacts[parent.artifact_id] = parent
    with pytest.raises(ValueError, match="unavailable|scope"):
        await explore(runtime, frame, candidates=(sample(source_artifact_ids=(parent.artifact_id,)),))
    assert repository.put_calls == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["authority", "position", "speech_act", "blocked", "stored_frame", "subject", "audience", "direction"])
async def test_frame_and_bound_parent_integrity(case):
    repository, runtime, frame, subject = setup()
    if case == "authority":
        runtime = MarketingPositionRuntime(binding=runtime.binding, authority=RoleAuthority(mission="no writes"), repository=repository)
    elif case == "position":
        frame = frame.model_copy(update={"position_ref": PositionRef(position_id="other")})
    elif case == "speech_act":
        frame = frame.model_copy(update={"speech_act": SpeechAct.EXECUTE})
    elif case == "blocked":
        frame = frame.model_copy(update={"status": "blocked"})
    elif case == "stored_frame":
        stored = seal("interpretation_frame", frame.model_dump(mode="json") | {"desired_outcome": "other"}, parents=(subject.to_parent_ref(),))
        repository.artifacts[stored.artifact_id] = stored
    elif case == "subject":
        repository.artifacts.clear()
    else:
        parent = seal("account_audience_decision" if case == "audience" else "account_direction_version", {"text": "foreign project-level parent"}, account=None)
        repository.artifacts[parent.artifact_id] = parent
        binding = runtime.binding.model_copy(update={f"{case}_artifact_id": parent.artifact_id})
        runtime = MarketingPositionRuntime(binding=binding, authority=AUTHORITY, repository=repository)
    with pytest.raises(ValueError):
        await explore(runtime, frame)
    assert repository.put_calls == 0


class Reader:
    def __init__(self):
        self.inputs = []

    async def read(self, candidate):
        self.inputs.append(candidate.model_dump(mode="json"))
        return ColdRead(candidate_id=candidate.candidate_id, understood_meaning="回答新主播问题", confusion_points=("具体是哪一个问题？",), strengths=("开场直接",), risks=("缺少情境",))


@pytest.mark.asyncio
async def test_independent_cold_read_gets_only_sample_and_replays_without_provider():
    repository, runtime, frame, _ = setup()
    result = await explore(runtime, frame)
    reader = Reader()
    artifact = await read_creative_candidate(runtime=runtime, frame=frame, candidate_artifact_id=result.candidate_artifact_ids[0], provider=reader, reader_ref="reader-v1")
    assert reader.inputs == [{"candidate_id": "one", "title": "开场", "sample": sample().sample}]
    assert artifact.payload["cold_read"]["confusion_points"] == ["具体是哪一个问题？"]
    puts = repository.put_calls
    assert await read_creative_candidate(runtime=runtime, frame=frame, candidate_artifact_id=result.candidate_artifact_ids[0], provider=reader, reader_ref="reader-v1") == artifact
    assert len(reader.inputs) == 1 and repository.put_calls == puts
    assert set(result.candidate_artifact_ids).issubset({p.artifact_id for p in artifact.parents})


@pytest.mark.asyncio
async def test_comparison_records_cold_reads_selection_and_dissent_without_formal_work():
    repository, runtime, frame, _ = setup()
    result = await explore(runtime, frame, candidates=(sample(), sample("two")))
    read = await read_creative_candidate(runtime=runtime, frame=frame, candidate_artifact_id=result.candidate_artifact_ids[0], provider=Reader(), reader_ref="reader")
    kwargs = dict(
        runtime=runtime,
        frame=frame,
        candidate_artifact_ids=result.candidate_artifact_ids,
        professional_notes="第一稿聚焦清楚，但情境不具体。",
        cold_read_artifact_ids=(read.artifact_id,),
        selected_candidate_id="one",
        selection_reason="Lead 判断此稿适合继续。",
        dissent=("另一稿可能更鲜活",),
    )
    artifact = await compare_creative(**kwargs)
    assert artifact.payload["comparison"]["cold_reads"][0]["confusion_points"]
    assert artifact.payload["comparison"]["dissent"] == ["另一稿可能更鲜活"]
    assert set((*result.candidate_artifact_ids, read.artifact_id)).issubset({p.artifact_id for p in artifact.parents})
    puts = repository.put_calls
    assert await compare_creative(**kwargs) == artifact
    assert repository.put_calls == puts
    assert not {"topic_brief", "message_plan", "base_draft"}.intersection(a.artifact_type for a in repository.artifacts.values())
    with pytest.raises(ValueError, match="unknown"):
        await compare_creative(**(kwargs | {"selected_candidate_id": "missing"}))


@pytest.mark.asyncio
async def test_unknown_wrong_type_and_unrelated_cold_read_are_rejected():
    repository, runtime, frame, subject = setup()
    result = await explore(runtime, frame, candidates=(sample(), sample("two")))
    cold = await read_creative_candidate(runtime=runtime, frame=frame, candidate_artifact_id=result.candidate_artifact_ids[1], provider=Reader(), reader_ref="reader")
    for artifact_id in ("missing", subject.artifact_id):
        with pytest.raises(ValueError):
            await read_creative_candidate(runtime=runtime, frame=frame, candidate_artifact_id=artifact_id, provider=Reader(), reader_ref="reader")
    with pytest.raises(ValueError, match="candidate"):
        await compare_creative(runtime=runtime, frame=frame, candidate_artifact_ids=(result.candidate_artifact_ids[0],), professional_notes="notes", cold_read_artifact_ids=(cold.artifact_id,))


@pytest.mark.asyncio
async def test_local_edit_records_core_defect_change_and_exact_lineage():
    repository, runtime, frame, subject = setup()
    result = await explore(runtime, frame)
    revise_frame = frame.model_copy(update={"speech_act": SpeechAct.REVISE, "frame_id": "revision", "desired_outcome": "edit sample"})
    instruction = EditInstruction(source_candidate_id="one", preserve_core=sample().core, defect_to_fix="情境不具体", requested_change="加一个具体开场问题")
    kwargs = dict(
        runtime=runtime,
        frame=revise_frame,
        candidate_artifact_id=result.candidate_artifact_ids[0],
        instruction=instruction,
        core_preserved=sample().core,
        revised_sample="第一次开播没人说话时，你应该先回答哪一个问题？",
        change_log=("新增第一次开播的情境",),
    )
    artifact = await develop_creative_work(**kwargs)
    work = artifact.payload["developed_work"]
    assert work["core_preserved"] == sample().core
    assert work["defect_to_fix"] == instruction.defect_to_fix
    assert work["requested_change"] == instruction.requested_change
    assert work["change_log"]
    assert set(work["parent_artifact_ids"]) == {p.artifact_id for p in artifact.parents}
    assert {subject.artifact_id, result.candidate_artifact_ids[0]}.issubset(work["parent_artifact_ids"])
    puts = repository.put_calls
    assert await develop_creative_work(**kwargs) == artifact
    assert repository.put_calls == puts
    for change in (
        {"core_preserved": "换一个核心"},
        {"instruction": instruction.model_copy(update={"preserve_core": "换一个核心"})},
        {"instruction": instruction.model_copy(update={"source_candidate_id": "missing"})},
        {"revised_sample": sample().sample},
        {"change_log": ()},
    ):
        with pytest.raises(ValueError):
            await develop_creative_work(**(kwargs | change))


@pytest.mark.asyncio
async def test_downstream_authority_is_checked_before_provider_or_writes():
    repository, runtime, frame, _ = setup()
    result = await explore(runtime, frame)
    authority = RoleAuthority(mission="candidate only", writable_artifact_types=("creative_candidate",))
    runtime = MarketingPositionRuntime(binding=runtime.binding, authority=authority, repository=repository)
    frame = frame.model_copy(update={"authorization": authority})
    reader = Reader()
    puts = repository.put_calls
    with pytest.raises(ValueError, match="authority"):
        await read_creative_candidate(runtime=runtime, frame=frame, candidate_artifact_id=result.candidate_artifact_ids[0], provider=reader, reader_ref="reader")
    assert reader.inputs == [] and repository.put_calls == puts


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["source", "route_material", "frame_version"])
async def test_forged_candidate_sources_and_frame_revision_are_rejected(case):
    repository, runtime, frame, subject = setup()
    result = await explore(runtime, frame)
    original = repository.artifacts[result.candidate_artifact_ids[0]]
    payload = original.payload.copy()
    if case == "source":
        material = seal("material", {"text": "material"})
        repository.artifacts[material.artifact_id] = material
        payload["candidate"] = payload["candidate"] | {"source_artifact_ids": [material.artifact_id]}
    elif case == "route_material":
        material = seal("material", {"text": "material"})
        repository.artifacts[material.artifact_id] = material
        payload["route"] = payload["route"] | {"material_scope": [material.artifact_id]}
    else:
        stored_frame = repository.artifacts[result.frame_artifact_id]
        bad_frame = ArtifactEnvelope.seal(
            project=PROJECT,
            logical_account=ACCOUNT,
            artifact_type="interpretation_frame",
            version=2,
            payload=frame.model_dump(mode="json"),
            parents=(subject.to_parent_ref(),),
            created_at=datetime.now(UTC),
            source_thread_id="thread",
            source_run_id="bad-frame",
        )
        repository.artifacts.pop(stored_frame.artifact_id)
        repository.artifacts[bad_frame.artifact_id] = bad_frame
        with pytest.raises(ValueError, match="revision"):
            await explore(runtime, frame)
        return
    forged = seal("creative_candidate", payload, parents=original.parents)
    repository.artifacts[forged.artifact_id] = forged
    with pytest.raises(ValueError, match="lineage"):
        await read_creative_candidate(runtime=runtime, frame=frame, candidate_artifact_id=forged.artifact_id, provider=Reader(), reader_ref="reader")


@pytest.mark.asyncio
async def test_account_audience_parent_and_project_material_are_retained():
    repository, runtime, frame, subject = setup()
    audience = seal("account_audience_decision", {"audience": "新主播"}, parents=(subject.to_parent_ref(),))
    repository.artifacts[audience.artifact_id] = audience
    binding = runtime.binding.model_copy(update={"audience_artifact_id": audience.artifact_id})
    runtime = MarketingPositionRuntime(binding=binding, authority=AUTHORITY, repository=repository)
    result = await explore(runtime, frame)
    for artifact_id in (*result.candidate_artifact_ids, result.frame_artifact_id):
        assert {subject.artifact_id, audience.artifact_id}.issubset(p.artifact_id for p in repository.artifacts[artifact_id].parents)


@pytest.mark.asyncio
async def test_reader_cannot_return_another_candidate_and_errors_leave_no_partial_read():
    repository, runtime, frame, _ = setup()
    result = await explore(runtime, frame)

    class BadReader:
        async def read(self, candidate):
            return ColdRead(candidate_id="wrong", understood_meaning="text")

    puts = repository.put_calls
    with pytest.raises(ValueError, match="different candidate"):
        await read_creative_candidate(runtime=runtime, frame=frame, candidate_artifact_id=result.candidate_artifact_ids[0], provider=BadReader(), reader_ref="bad")
    assert repository.put_calls == puts


@pytest.mark.asyncio
async def test_comparison_and_edit_require_their_own_write_authority():
    repository, runtime, frame, _ = setup()
    result = await explore(runtime, frame)
    authority = RoleAuthority(mission="read only")
    runtime = MarketingPositionRuntime(binding=runtime.binding, authority=authority, repository=repository)
    frame = frame.model_copy(update={"authorization": authority})
    puts = repository.put_calls
    with pytest.raises(ValueError, match="authority"):
        await compare_creative(runtime=runtime, frame=frame, candidate_artifact_ids=result.candidate_artifact_ids, professional_notes="notes")
    with pytest.raises(ValueError, match="authority"):
        await develop_creative_work(
            runtime=runtime,
            frame=frame,
            candidate_artifact_id=result.candidate_artifact_ids[0],
            instruction=EditInstruction(source_candidate_id="one", preserve_core=sample().core, defect_to_fix="缺少例子", requested_change="加例子"),
            core_preserved=sample().core,
            revised_sample="例子",
            change_log=("加例子",),
        )
    assert repository.put_calls == puts


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["route", "candidate"])
async def test_input_model_copies_are_revalidated_before_persistence(case):
    repository, runtime, frame, _ = setup()
    routes = (ExplorationRoute(route_id="route", question="问题"),)
    candidates = (sample(),)
    if case == "route":
        routes = (routes[0].model_copy(update={"max_candidates": 4}),)
    else:
        candidates = (sample().model_copy(update={"sample": " "}),)
    with pytest.raises(ValueError):
        await explore(runtime, frame, routes=routes, candidates=candidates)
    assert repository.put_calls == 0


@pytest.mark.asyncio
async def test_early_candidate_survives_new_audience_and_direction():
    repository, runtime, frame, subject = setup()
    result = await explore(runtime, frame)
    candidate_id = result.candidate_artifact_ids[0]
    audience = seal("account_audience_decision", {"selected": "audience"})
    direction = seal("account_direction_version", {"selected": "direction"})
    repository.artifacts.update({a.artifact_id: a for a in (audience, direction)})
    current = MarketingPositionRuntime(binding=runtime.binding.model_copy(update={"audience_artifact_id": audience.artifact_id, "direction_artifact_id": direction.artifact_id}), authority=runtime.authority, repository=repository)
    frame = build_interpretation_frame(
        source_message_ref="later-user", speech_act=SpeechAct.REVISE, run_mode=RunMode.INTERACTIVE, position_ref=POSITION, desired_outcome="develop early sample", expected_artifact=ExpectedArtifact.ANSWER, authorization=AUTHORITY
    )
    revised = await develop_creative_work(
        runtime=current,
        frame=frame,
        candidate_artifact_id=candidate_id,
        instruction=EditInstruction(source_candidate_id="one", preserve_core="以具体问题建立理解", defect_to_fix="开头抽象", requested_change="加入动作"),
        core_preserved="以具体问题建立理解",
        revised_sample="  先停下来回应新主播的问题。\n",
        change_log=("加入动作",),
    )
    assert {candidate_id, subject.artifact_id, audience.artifact_id, direction.artifact_id} <= {p.artifact_id for p in revised.parents}
    assert repository.artifacts[candidate_id].payload["binding"] == runtime.binding.model_dump(mode="json")


@pytest.mark.asyncio
async def test_replacing_confirmed_creative_context_requires_explicit_revision():
    repository, runtime, frame, _ = setup()
    audience = seal("account_audience_decision", {"selected": "engineers"})
    repository.artifacts[audience.artifact_id] = audience
    original = MarketingPositionRuntime(binding=runtime.binding.model_copy(update={"audience_artifact_id": audience.artifact_id}), authority=runtime.authority, repository=repository)
    result = await explore(original, frame)
    replacement = seal("account_audience_decision", {"selected": "children"})
    repository.artifacts[replacement.artifact_id] = replacement
    changed = MarketingPositionRuntime(binding=original.binding.model_copy(update={"audience_artifact_id": replacement.artifact_id}), authority=runtime.authority, repository=repository)
    later = build_interpretation_frame(source_message_ref="later", speech_act=SpeechAct.REVISE, run_mode=RunMode.INTERACTIVE, position_ref=POSITION, desired_outcome="edit", expected_artifact=ExpectedArtifact.ANSWER, authorization=AUTHORITY)
    with pytest.raises(ValueError, match="revision"):
        await compare_creative(runtime=changed, frame=later, candidate_artifact_ids=result.candidate_artifact_ids, professional_notes="same candidate")
