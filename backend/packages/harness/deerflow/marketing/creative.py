"""Optional creative work: model-authored text, bounded budgets, verified lineage.

These services record proposals and reader interpretations, not audience metrics.
They never promote a comparison into formal content or a confirmed direction.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any, Protocol

from pydantic import Field, StringConstraints, model_validator

from deerflow.agent_work.meaning import InterpretationFrame, RunMode, SpeechAct
from deerflow.incubation.contracts import ArtifactEnvelope, IncubationContract, NonEmptyStr
from deerflow.marketing.opportunities import _digest, _ensure_frame_artifact, _list_artifacts, _put_if_missing
from deerflow.marketing.position import MarketingPositionBinding, MarketingPositionRuntime
from deerflow.marketing.signals import MarketingArtifactRepository


class ExplorationRoute(IncubationContract):
    route_id: NonEmptyStr = Field(max_length=128)
    question: NonEmptyStr = Field(max_length=2000)
    material_scope: tuple[NonEmptyStr, ...] = Field(default=(), max_length=24)
    max_candidates: int = Field(default=2, ge=1, le=3)


class CandidateSample(IncubationContract):
    candidate_id: NonEmptyStr = Field(max_length=128, description="Authored candidate ID, reused as selected_candidate_id and instruction.source_candidate_id. The server creates a separate candidate_artifact_id.")
    route_id: NonEmptyStr = Field(max_length=128)
    title: NonEmptyStr = Field(max_length=500)
    sample: Annotated[str, StringConstraints(strip_whitespace=False, min_length=1, max_length=16000, pattern=r"\S")]
    rationale: NonEmptyStr = Field(max_length=4000)
    source_artifact_ids: tuple[NonEmptyStr, ...] = Field(default=(), max_length=24)
    constraints: tuple[NonEmptyStr, ...] = Field(default=(), max_length=24)
    # A model-authored proposal about what should survive a local edit.
    # Exact agreement with this record cannot prove semantic preservation.
    core: NonEmptyStr | None = Field(default=None, max_length=4000, description="Recorded core to preserve in a local edit. Copy this exact value into instruction.preserve_core and core_preserved; write new prose in revised_sample.")


class ExplorationRun(IncubationContract):
    run_id: NonEmptyStr
    binding: MarketingPositionBinding
    frame_artifact_id: str | None
    routes: tuple[ExplorationRoute, ...] = Field(max_length=3)
    candidates: tuple[CandidateSample, ...] = Field(max_length=9)
    budget: int = Field(ge=0, le=9)
    # Up to 24 caller limitations plus one system-generated skip marker.
    limitations: tuple[NonEmptyStr, ...] = Field(default=(), max_length=25)
    candidate_artifact_ids: tuple[str, ...] = ()

    @model_validator(mode="after")
    def validate_budget(self) -> ExplorationRun:
        routes = {route.route_id: route for route in self.routes}
        if len(routes) != len(self.routes):
            raise ValueError("route ids must be unique")
        if len({candidate.candidate_id for candidate in self.candidates}) != len(self.candidates):
            raise ValueError("candidate ids must be unique")
        if len(self.candidates) > self.budget:
            raise ValueError("candidate count exceeds exploration budget")
        counts = dict.fromkeys(routes, 0)
        for candidate in self.candidates:
            if candidate.route_id not in routes:
                raise ValueError("candidate names an unknown route")
            counts[candidate.route_id] += 1
        for route_id, count in counts.items():
            if not 1 <= count <= routes[route_id].max_candidates:
                raise ValueError("route candidate count must be within its limit")
        return self


class ColdRead(IncubationContract):
    candidate_id: NonEmptyStr = Field(max_length=128)
    understood_meaning: NonEmptyStr = Field(max_length=4000)
    confusion_points: tuple[NonEmptyStr, ...] = Field(default=(), max_length=24)
    strengths: tuple[NonEmptyStr, ...] = Field(default=(), max_length=24)
    risks: tuple[NonEmptyStr, ...] = Field(default=(), max_length=24)


class BlindCandidateView(IncubationContract):
    """The whole cold-reader input; author rationale and context are excluded."""

    candidate_id: NonEmptyStr = Field(max_length=128)
    title: NonEmptyStr = Field(max_length=500)
    sample: Annotated[str, StringConstraints(strip_whitespace=False, min_length=1, max_length=16000, pattern=r"\S")]


class ColdReadProvider(Protocol):
    async def read(self, candidate: BlindCandidateView) -> ColdRead: ...


class CandidateComparison(IncubationContract):
    comparison_id: NonEmptyStr
    candidate_ids: tuple[NonEmptyStr, ...] = Field(min_length=1, max_length=9)
    professional_notes: NonEmptyStr = Field(max_length=8000)
    cold_reads: tuple[ColdRead, ...] = Field(default=(), max_length=9)
    selected_candidate_id: NonEmptyStr | None = None
    dissent: tuple[NonEmptyStr, ...] = Field(default=(), max_length=24)
    selection_reason: NonEmptyStr | None = Field(default=None, max_length=4000)

    @model_validator(mode="after")
    def validate_selection(self) -> CandidateComparison:
        if len(set(self.candidate_ids)) != len(self.candidate_ids):
            raise ValueError("comparison candidate ids must be unique")
        if self.selected_candidate_id is not None:
            if self.selected_candidate_id not in self.candidate_ids:
                raise ValueError("cannot select an unknown candidate; selected_candidate_id must copy candidate_refs[].candidate_id from explore_marketing_creative, not candidate_artifact_id")
            if self.selection_reason is None:
                raise ValueError("explicit selection requires a reason")
        elif self.selection_reason is not None:
            raise ValueError("selection reason requires a selected candidate")
        if any(read.candidate_id not in self.candidate_ids for read in self.cold_reads):
            raise ValueError("cold read belongs to an unknown comparison candidate")
        return self


class EditInstruction(IncubationContract):
    source_candidate_id: NonEmptyStr = Field(max_length=128, description="Copy the source candidate's candidate_id from explore_marketing_creative.candidate_refs; this is not its candidate_artifact_id.")
    preserve_core: NonEmptyStr = Field(max_length=4000, description="Copy the source candidate's exact recorded core from candidate_refs[].core or read_marketing_work payload.candidate.core. Do not add revised prose here.")
    defect_to_fix: NonEmptyStr = Field(max_length=4000)
    requested_change: NonEmptyStr = Field(max_length=4000)


class DevelopedWork(IncubationContract):
    source_candidate_id: NonEmptyStr = Field(max_length=128)
    core_preserved: NonEmptyStr = Field(max_length=4000)
    defect_to_fix: NonEmptyStr = Field(max_length=4000)
    requested_change: NonEmptyStr = Field(max_length=4000)
    revised_sample: Annotated[str, StringConstraints(strip_whitespace=False, min_length=1, max_length=16000, pattern=r"\S")]
    change_log: tuple[NonEmptyStr, ...] = Field(min_length=1, max_length=24)
    parent_artifact_ids: tuple[NonEmptyStr, ...]


class _CreativeContext:
    def __init__(self, runtime: MarketingPositionRuntime, frame: InterpretationFrame, known: dict[str, ArtifactEnvelope], frame_artifact: ArtifactEnvelope, required: tuple[ArtifactEnvelope, ...]):
        self.runtime = runtime
        self.repository: MarketingArtifactRepository = runtime.repository
        self.frame = frame
        self.known = known
        self.frame_artifact = frame_artifact
        self.required = required

    def resolve(self, artifact_id: str, artifact_type: str | None = None) -> ArtifactEnvelope:
        artifact = self.known.get(artifact_id)
        if artifact is None:
            if artifact_type == "creative_candidate":
                raise ValueError(
                    "creative parent artifact is unavailable in binding scope; candidate_artifact_id must copy an existing creative_candidate artifact ID "
                    "from explore_marketing_creative.candidate_refs[].candidate_artifact_id or read_marketing_work; do not invent an output ID"
                )
            raise ValueError("creative parent artifact is unavailable in binding scope")
        if artifact_type is not None and (artifact.artifact_type != artifact_type or artifact.logical_account != self.runtime.binding.logical_account):
            raise ValueError("creative parent artifact type or account scope does not match")
        self._verify_parents(artifact, set())
        return artifact

    def _verify_parents(self, artifact: ArtifactEnvelope, visited: set[str]) -> None:
        if artifact.artifact_id in visited:
            return
        visited.add(artifact.artifact_id)
        for ref in artifact.parents:
            parent = self.known.get(ref.artifact_id)
            if parent is None or parent.to_parent_ref() != ref:
                raise ValueError("creative parent lineage is unavailable or does not match")
            self._verify_parents(parent, visited)

    def creative_parent(self, artifact_id: str, artifact_type: str) -> ArtifactEnvelope:
        artifact = self.resolve(artifact_id, artifact_type)
        historical = MarketingPositionBinding.model_validate(artifact.payload.get("binding"))
        current = self.runtime.binding
        if (historical.project, historical.logical_account, historical.position_ref) != (current.project, current.logical_account, current.position_ref):
            raise ValueError("creative parent binding does not match runtime")
        for field in ("audience_artifact_id", "direction_artifact_id"):
            original = getattr(historical, field)
            if original is not None and original != getattr(current, field):
                raise ValueError("creative context replacement requires an explicit candidate revision")
        original_frame = self.resolve(artifact.payload.get("frame_artifact_id", ""), "interpretation_frame")
        frame = InterpretationFrame.model_validate(original_frame.payload)
        if original_frame.version != frame.revision:
            raise ValueError("creative parent frame version does not match revision")
        if frame.position_ref != self.runtime.binding.position_ref:
            raise ValueError("creative parent frame position does not match binding")
        parents = {p.artifact_id for p in artifact.parents}
        required = set(historical.subject_artifact_ids)
        for parent_id, kind in ((historical.audience_artifact_id, "account_audience_decision"), (historical.direction_artifact_id, "account_direction_version")):
            if parent_id is not None:
                self.resolve(parent_id, kind)
                required.add(parent_id)
        if original_frame.artifact_id not in parents or not required.issubset(parents):
            raise ValueError("creative parent is missing bound lineage")
        if not required.issubset({p.artifact_id for p in original_frame.parents}):
            raise ValueError("creative parent frame is missing bound lineage")
        if artifact_type == "creative_candidate":
            candidate = CandidateSample.model_validate(artifact.payload["candidate"])
            route = ExplorationRoute.model_validate(artifact.payload["route"])
            if candidate.route_id != route.route_id or not set((*candidate.source_artifact_ids, *route.material_scope)).issubset(parents):
                raise ValueError("creative candidate source or route lineage does not match")
        return artifact

    def parents(self, *extra: ArtifactEnvelope) -> tuple[ArtifactEnvelope, ...]:
        return tuple({a.artifact_id: a for a in (self.frame_artifact, *self.required, *extra)}.values())

    async def store(self, kind: str, payload: dict[str, Any], *extra: ArtifactEnvelope) -> ArtifactEnvelope:
        artifact = ArtifactEnvelope.seal(
            project=self.runtime.binding.project,
            logical_account=self.runtime.binding.logical_account,
            artifact_type=kind,
            version=1,
            payload={"binding": self.runtime.binding.model_dump(mode="json"), "frame_artifact_id": self.frame_artifact.artifact_id, **payload},
            parents=tuple(a.to_parent_ref() for a in self.parents(*extra)),
            created_at=datetime.now(UTC),
            source_thread_id=self.frame.source_message_ref[:64],
            source_run_id=self.frame.frame_id[:64],
        )
        await _put_if_missing(self.repository, self.frame_artifact, self.known)
        return await _put_if_missing(self.repository, artifact, self.known)


async def _context(runtime: MarketingPositionRuntime, frame: InterpretationFrame, kind: str | None) -> _CreativeContext:
    binding = MarketingPositionBinding.model_validate(runtime.binding.model_dump(mode="python"))
    frame = InterpretationFrame.model_validate(frame.model_dump(mode="python"))
    if frame.position_ref != binding.position_ref or not binding.position_ref.has_reference():
        raise ValueError("creative frame position does not match binding")
    if frame.authorization != runtime.authority:
        raise ValueError("creative frame authority does not match runtime")
    if frame.run_mode is not RunMode.INTERACTIVE or frame.speech_act not in {SpeechAct.CREATE, SpeechAct.RESEARCH, SpeechAct.REVISE, SpeechAct.FEEDBACK, SpeechAct.APPROVE} or frame.status == "blocked":
        raise ValueError("frame does not authorize interactive creative work")
    if kind is not None and not runtime.authority.can_write(kind):
        raise ValueError(f"creative authority cannot write {kind}")
    known = {a.artifact_id: ArtifactEnvelope.model_validate(a.model_dump(mode="python")) for a in await _list_artifacts(runtime.repository, runtime)}
    required = []
    for artifact_id, kind_required in (
        *((artifact_id, None) for artifact_id in binding.subject_artifact_ids),
        (binding.audience_artifact_id, "account_audience_decision"),
        (binding.direction_artifact_id, "account_direction_version"),
    ):
        if artifact_id is None:
            continue
        artifact = known.get(artifact_id)
        if artifact is None:
            raise ValueError("bound creative parent artifact is unavailable")
        if kind_required is not None and (artifact.artifact_type != kind_required or artifact.logical_account != binding.logical_account):
            raise ValueError("bound creative parent type or account scope does not match")
        required.append(artifact)
    frame_artifact = await _ensure_frame_artifact(runtime=runtime, frame=frame, known_artifacts=list(known.values()), required_parent_ids=frozenset(a.artifact_id for a in required))
    if frame_artifact.version != frame.revision:
        raise ValueError("creative frame version does not match revision")
    context = _CreativeContext(runtime, frame, known, frame_artifact, tuple(required))
    for artifact in (*required, frame_artifact):
        context._verify_parents(artifact, set())
    return context


async def explore_creative(
    *,
    runtime: MarketingPositionRuntime,
    frame: InterpretationFrame,
    routes: tuple[ExplorationRoute, ...],
    candidates: tuple[CandidateSample, ...],
    budget: int,
    limitations: tuple[str, ...] = (),
) -> ExplorationRun:
    """Persist supplied samples, or skip exploration when no routes are requested.

    Budget counts candidate samples, not model tokens or marketing quality.
    Route material_scope contains ledger IDs and is recorded as provenance.
    """
    if len(limitations) > 24:
        raise ValueError("exploration accepts at most 24 supplied limitations")
    run = ExplorationRun(
        run_id="pending",
        binding=MarketingPositionBinding.model_validate(runtime.binding.model_dump(mode="python")),
        frame_artifact_id=None,
        routes=tuple(ExplorationRoute.model_validate(route.model_dump(mode="python")) for route in routes),
        candidates=tuple(CandidateSample.model_validate(candidate.model_dump(mode="python")) for candidate in candidates),
        budget=budget,
        limitations=limitations,
    )
    context = await _context(runtime, frame, "creative_candidate" if run.candidates else None)
    routes_by_id = {r.route_id: r for r in run.routes}
    sources = {}
    for candidate in run.candidates:
        ids = (*routes_by_id[candidate.route_id].material_scope, *candidate.source_artifact_ids)
        sources[candidate.candidate_id] = tuple(context.resolve(i) for i in dict.fromkeys(ids))
    identity = {
        "binding": run.binding.model_dump(mode="json"),
        "frame": context.frame.model_dump(mode="json"),
        "routes": [r.model_dump(mode="json") for r in run.routes],
        "candidates": [c.model_dump(mode="json") for c in run.candidates],
        "budget": run.budget,
        "limitations": run.limitations,
    }
    run_id = f"creative-{_digest(identity)[:32]}"
    if not run.routes:
        return ExplorationRun.model_validate(run.model_dump(mode="python") | {"run_id": run_id, "limitations": tuple(dict.fromkeys((*run.limitations, "exploration_skipped")))})
    artifacts = []
    for candidate in run.candidates:
        artifact = await context.store(
            "creative_candidate",
            {"run_id": run_id, "candidate": candidate.model_dump(mode="json"), "route": routes_by_id[candidate.route_id].model_dump(mode="json"), "budget": run.budget, "limitations": list(run.limitations)},
            *sources[candidate.candidate_id],
        )
        artifacts.append(artifact.artifact_id)
    return run.model_copy(update={"run_id": run_id, "frame_artifact_id": context.frame_artifact.artifact_id, "candidate_artifact_ids": tuple(artifacts)})


async def read_creative_candidate(
    *,
    runtime: MarketingPositionRuntime,
    frame: InterpretationFrame,
    candidate_artifact_id: str,
    provider: ColdReadProvider,
    reader_ref: str,
) -> ArtifactEnvelope:
    """Invoke an isolated reader with a blind view; replay the same reader revision.

    reader_ref identifies the caller's reader/prompt revision. Change it to request
    a fresh read. The provider must not share author context out of band.
    """
    if not reader_ref.strip() or len(reader_ref) > 128:
        raise ValueError("reader_ref must identify a bounded reader revision")
    context = await _context(runtime, frame, "creative_cold_read")
    source = context.creative_parent(candidate_artifact_id, "creative_candidate")
    candidate = CandidateSample.model_validate(source.payload["candidate"])
    request_id = _digest({"binding": runtime.binding.model_dump(mode="json"), "frame": context.frame_artifact.artifact_id, "candidate": source.artifact_id, "reader_ref": reader_ref.strip()})
    for artifact in context.known.values():
        if artifact.artifact_type == "creative_cold_read" and artifact.payload.get("request_id") == request_id:
            artifact = context.creative_parent(artifact.artifact_id, "creative_cold_read")
            if source.artifact_id not in {p.artifact_id for p in artifact.parents} or ColdRead.model_validate(artifact.payload["cold_read"]).candidate_id != candidate.candidate_id:
                raise ValueError("stored cold read candidate lineage does not match")
            return artifact
    blind = BlindCandidateView(candidate_id=candidate.candidate_id, title=candidate.title, sample=candidate.sample)
    result = await provider.read(blind)
    read = ColdRead.model_validate(result.model_dump(mode="python") if isinstance(result, ColdRead) else result)
    if read.candidate_id != candidate.candidate_id:
        raise ValueError("cold read names a different candidate")
    return await context.store("creative_cold_read", {"request_id": request_id, "reader_ref": reader_ref.strip(), "candidate_artifact_id": source.artifact_id, "cold_read": read.model_dump(mode="json")}, source)


async def compare_creative(
    *,
    runtime: MarketingPositionRuntime,
    frame: InterpretationFrame,
    candidate_artifact_ids: tuple[str, ...],
    professional_notes: str,
    cold_read_artifact_ids: tuple[str, ...] = (),
    selected_candidate_id: str | None = None,
    selection_reason: str | None = None,
    dissent: tuple[str, ...] = (),
) -> ArtifactEnvelope:
    """Record Lead judgment and independent reads, with optional explicit selection."""
    if not 1 <= len(candidate_artifact_ids) <= 9 or len(set(candidate_artifact_ids)) != len(candidate_artifact_ids):
        raise ValueError("comparison requires one to nine unique candidate artifacts")
    if len(cold_read_artifact_ids) > 9 or len(set(cold_read_artifact_ids)) != len(cold_read_artifact_ids):
        raise ValueError("comparison allows at most nine unique cold reads")
    context = await _context(runtime, frame, "creative_comparison")
    sources = tuple(context.creative_parent(i, "creative_candidate") for i in candidate_artifact_ids)
    candidates = tuple(CandidateSample.model_validate(a.payload["candidate"]) for a in sources)
    read_artifacts = tuple(context.creative_parent(i, "creative_cold_read") for i in cold_read_artifact_ids)
    reads = []
    for artifact in read_artifacts:
        candidate_artifact_id = artifact.payload.get("candidate_artifact_id")
        if candidate_artifact_id not in candidate_artifact_ids or candidate_artifact_id not in {p.artifact_id for p in artifact.parents}:
            raise ValueError("cold read candidate artifact is outside comparison")
        read = ColdRead.model_validate(artifact.payload["cold_read"])
        source = sources[candidate_artifact_ids.index(candidate_artifact_id)]
        if read.candidate_id != source.payload["candidate"]["candidate_id"]:
            raise ValueError("cold read candidate does not match its source")
        reads.append(read)
    comparison = CandidateComparison(
        comparison_id="pending",
        candidate_ids=tuple(c.candidate_id for c in candidates),
        professional_notes=professional_notes,
        cold_reads=tuple(reads),
        selected_candidate_id=selected_candidate_id,
        selection_reason=selection_reason,
        dissent=dissent,
    )
    comparison = comparison.model_copy(
        update={"comparison_id": f"comparison-{_digest({'comparison': comparison.model_dump(mode='json'), 'parents': candidate_artifact_ids, 'reads': cold_read_artifact_ids, 'frame': context.frame_artifact.artifact_id})[:32]}"}
    )
    return await context.store("creative_comparison", {"comparison": comparison.model_dump(mode="json")}, *sources, *read_artifacts)


async def develop_creative_work(
    *,
    runtime: MarketingPositionRuntime,
    frame: InterpretationFrame,
    candidate_artifact_id: str,
    instruction: EditInstruction,
    core_preserved: str,
    revised_sample: str,
    change_log: tuple[str, ...],
) -> ArtifactEnvelope:
    """Record a local revision and the exact proposed core the editor preserves.

    Core equality validates the recorded agreement only. Semantic preservation
    and whether the defect was actually fixed remain model/reviewer judgments.
    """
    instruction = EditInstruction.model_validate(instruction.model_dump(mode="python"))
    context = await _context(runtime, frame, "creative_developed_work")
    source = context.creative_parent(candidate_artifact_id, "creative_candidate")
    candidate = CandidateSample.model_validate(source.payload["candidate"])
    if instruction.source_candidate_id != candidate.candidate_id:
        raise ValueError("edit instruction names a different source candidate; instruction.source_candidate_id must copy candidate_refs[].candidate_id from explore_marketing_creative, not candidate_artifact_id")
    if candidate.core is None or instruction.preserve_core != candidate.core or core_preserved.strip() != candidate.core:
        raise ValueError(
            f"edit must preserve the source candidate's recorded core; use read_marketing_work(artifact_ids=['{source.artifact_id}']) "
            "and copy payload.candidate.core exactly into instruction.preserve_core and core_preserved; put revised prose in revised_sample"
        )
    work = DevelopedWork(
        source_candidate_id=candidate.candidate_id,
        core_preserved=core_preserved,
        defect_to_fix=instruction.defect_to_fix,
        requested_change=instruction.requested_change,
        revised_sample=revised_sample,
        change_log=change_log,
        parent_artifact_ids=tuple(sorted(a.artifact_id for a in context.parents(source))),
    )
    if work.revised_sample == candidate.sample:
        raise ValueError("local edit must revise the source sample")
    return await context.store("creative_developed_work", {"developed_work": work.model_dump(mode="json")}, source)


__all__ = [
    "BlindCandidateView",
    "CandidateComparison",
    "CandidateSample",
    "ColdRead",
    "ColdReadProvider",
    "DevelopedWork",
    "EditInstruction",
    "ExplorationRoute",
    "ExplorationRun",
    "compare_creative",
    "develop_creative_work",
    "explore_creative",
    "read_creative_candidate",
]
