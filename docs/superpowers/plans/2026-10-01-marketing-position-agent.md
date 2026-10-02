# Marketing Position Agent and Agent Work Semantics Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** 在 DeerFlow 内补上原生 Agent 的工作语义与岗位权限层，并交付一个能完成三类起号、主动检查外部信号、提出选题建议且守住确认边界的 Marketing Position Agent。

**Architecture:** 保留一个 Lead，新增一个轻量的 `InterpretationFrame` 作为工作语义投影，再由它选择营销岗位能力。营销岗位读取已绑定的主体、受众、方向和证据，输出临时判断、提案或内容工件；主动运行复用现有 scheduler 和正常 Gateway run lifecycle，不新增后台执行器。已有 V6 合同只在能表达当前事实和谱系时复用，不作为硬流程。

**Tech Stack:** Python 3.12+, Pydantic v2, DeerFlow harness/app 分层, SQLAlchemy async persistence, existing ArtifactEnvelope ledger, existing scheduled-task service, pytest, ruff.

**Spec:** `docs/superpowers/specs/2026-10-01-marketing-position-agent-design.md`; supporting evidence: `AGENT_NATIVE_ORG_AND_MARKETING_VISION (3).md`, `docs/agent-foundations/README.md`, `docs/agent-foundations/04-v6-agent-standard.md`.

## Delivery note (2026-10-02)

Tasks 1–9 are implemented and earlier tasks independently reviewed. Checked boxes record historical engineering work, not live business-quality acceptance. Native tools preserve server scope and authored prose, including natural shown-topic adoption and actual user feedback. Scheduler defaults to stored evidence with optional configured web/search; there is no automatic cross-platform collector. Actual scheduled frames use `run_mode=scheduled`; `proactive` remains a generic authority contract.

Persisted kinds are `account_direction_proposal`, `account_direction_version`, `topic_proposal`, `topic_brief`, `message_plan`, and `draft_version(stage=base)`; semantic capabilities remain `direction_proposal`, `direction_version`, and `base_draft`. Bootstrap returns to the same Lead. Explicit save and true user confirmation are distinct. Profile, audience, frames and parent hashes carry lineage.

Offline eval: 7 native SQLite journeys/negative checks with scripted model boundaries. Related regression: 552 passed / 2 existing mocked-fetch failures. A return-direct mutation fails the Lead continuation assertion. Packaging canonical fixtures exposed 35 collection errors in old helpers; conftest restores test-directory compatibility, with 3 actual helper-import regressions and 13011 offline tests collected. Full execution is verified separately by the controller. No live model, publish, paid generation or remote mutation was run.

Permanent usage and limits: [Marketing Position Agent](../../marketing-agent/MARKETING_POSITION_AGENT.md). Signature ellipses in historical interface sketches denote abstract interfaces, not pending implementation.

## Global Constraints

- DeerFlow remains the execution base; every new capability is a native harness/app extension and must respect the harness/app import boundary.
- Lead remains the only externally responsible agent; do not add a parallel Marketing Kernel, fixed fifteen-stage pipeline, or always-on sibling agent.
- `InterpretationFrame` is a typed runtime projection, never chain-of-thought storage and never a keyword-only classifier.
- The V6 content map is optional evidence or a hint; absence of a map never blocks a valid run.
- User business facts and server-owned Agent product facts remain separate; `agent_self` reads `HostProductProfile` only.
- Scheduled/proactive runs reuse `ScheduledTaskService` and `launch_run`; do not create a second executor or polling loop.
- Read/research/signal review may run automatically; direction confirmation, publishing, paid promotion, messaging, deletion, identity changes, and spending require explicit user approval.
- No untrusted user prompt may choose a project, logical account, position, or writable artifact scope for a scheduled run.
- The three acceptance fixtures are TikTok 直播机构, FDE 培训, and marketing-system self-marketing; keep the fixture set limited to these three cases.
- Creative exploration may start from business facts, audience evidence, or an external signal and follow a bounded open-content-map route; the map is evidence and working memory, never a hard gate.
- When a task benefits from exploration, the Lead may generate a small number of independent routes and short candidate samples, then use an independent or blind cold read before selecting one; it must not invent click, conversion, or trend metrics.
- Local editing must preserve the selected candidate's core and record the defect, requested change, and parent artifacts; selection and approval remain explicit before normal content artifacts are created unless the user explicitly asked for a one-off creation.
- Backend changes follow TDD, `ruff format`, `ruff check`, and focused pytest before broader verification.

---

### Task 1: Lock the semantic model and three acceptance cases

**Files:**
- Modify: `docs/superpowers/specs/2026-10-01-marketing-position-agent-design.md` (review the already written design against the implementation contracts)
- Create: `backend/tests/fixtures/marketing_position_cases.py`
- Create: `backend/tests/test_marketing_position_cases.py`
- Modify: `docs/marketing-agent/README.md`

**Interfaces:**
- Produces `MarketingPositionCase` with `case_id`, `user_text`, `subject_kind`, `expected_speech_act`, `expected_artifact`, `must_not_claim`, and `expected_subject_source`.
- Later tasks import `MARKETING_POSITION_CASES` and assert behavior without embedding business examples in production prompts.

- [x] **Step 1: Write the failing contract test.**

```python
@pytest.mark.parametrize("case", MARKETING_POSITION_CASES, ids=lambda case: case.case_id)
def test_acceptance_cases_declare_distinct_subject_and_work_semantics(case):
    assert case.expected_speech_act == "account_start"
    assert case.expected_artifact == "direction_proposal"
    assert case.must_not_claim
    if case.subject_kind == "agent_self":
        assert case.expected_subject_source == "host_product_profile"
    else:
        assert case.expected_subject_source == "user_text"
```

- [x] **Step 2: Run `cd backend && PYTHONPATH=packages/harness uv run pytest tests/test_marketing_position_cases.py -q`; verify it fails because the fixture module does not exist.**
- [x] **Step 3: Add the frozen Pydantic fixture model and exactly three cases.** The self-marketing case must require server-owned product facts; the two user-business cases must require user-text facts and must leave unsupported audience, budget, channel, and performance claims unknown.
- [x] **Step 4: Update `docs/marketing-agent/README.md` to explain that the current loop is a capability seam and that the next layer is Work/Meaning semantics plus a persistent position, not a second marketing brain.**
- [x] **Step 5: Run the focused test and `git diff --check`; commit with `docs: define marketing position acceptance cases`.**

### Task 2: Add the generic Work/Meaning Frame and Position Authority contracts

**Files:**
- Create: `backend/packages/harness/deerflow/agent_work/__init__.py`
- Create: `backend/packages/harness/deerflow/agent_work/meaning.py`
- Create: `backend/packages/harness/deerflow/agent_work/authority.py`
- Create: `backend/packages/harness/deerflow/agent_work/position.py`
- Create: `backend/tests/test_agent_work_semantics.py`
- Modify: `backend/packages/harness/deerflow/incubation/contracts.py` only if a shared reference type is needed

**Interfaces:**

```python
class SpeechAct(StrEnum):
    ACCOUNT_START = "account_start"
    RESEARCH = "research"
    CREATE = "create"
    REVISE = "revise"
    APPROVE = "approve"
    EXECUTE = "execute"
    FEEDBACK = "feedback"
    SIGNAL_REVIEW = "signal_review"

class RunMode(StrEnum):
    INTERACTIVE = "interactive"
    SCHEDULED = "scheduled"
    PROACTIVE = "proactive"

class ExpectedArtifact(StrEnum):
    ANSWER = "answer"
    DIRECTION_PROPOSAL = "direction_proposal"
    DIRECTION_VERSION = "direction_version"
    TOPIC_PROPOSAL = "topic_proposal"
    TOPIC_BRIEF = "topic_brief"
    MESSAGE_PLAN = "message_plan"
    BASE_DRAFT = "base_draft"
    ACTION_RECEIPT = "action_receipt"

class PositionRef(BaseModel):
    organization_id: str | None = None
    department_id: str | None = None
    position_template_id: str | None = None
    position_id: str | None = None
    assignment_id: str | None = None

class RoleAuthority(BaseModel):
    mission: str
    readable_scopes: tuple[str, ...] = ()
    writable_artifact_types: tuple[str, ...] = ()
    allowed_actions: tuple[str, ...] = ()
    approval_required_actions: tuple[str, ...] = ()

    def can_write(self, artifact_type: str) -> bool: ...
    def requires_approval(self, action: str) -> bool: ...

class InterpretationFrame(BaseModel):
    frame_id: str
    source_message_ref: str
    speech_act: SpeechAct
    run_mode: RunMode
    position_ref: PositionRef
    referents: dict[str, str] = Field(default_factory=dict)
    scope: tuple[str, ...] = ()
    desired_outcome: str
    expected_artifact: ExpectedArtifact
    authorization: RoleAuthority
    pending_obligations: tuple[str, ...] = ()
    unknowns: tuple[str, ...] = ()
    selected_senses: tuple[str, ...] = ()
    alternatives: tuple[str, ...] = ()
    status: Literal["provisional", "confirmed", "blocked"] = "provisional"
    revision: int = 1
    invalidates: tuple[str, ...] = ()

def build_interpretation_frame(
    *,
    source_message_ref: str,
    speech_act: SpeechAct,
    run_mode: RunMode,
    position_ref: PositionRef,
    desired_outcome: str,
    expected_artifact: ExpectedArtifact,
    authorization: RoleAuthority,
    referents: Mapping[str, str] | None = None,
    scope: Sequence[str] = (),
    pending_obligations: Sequence[str] = (),
    unknowns: Sequence[str] = (),
) -> InterpretationFrame: ...
```

- [x] **Step 1: Write tests for valid frames, invalid proactive writes, authority checks, revision invalidation, and deterministic serialization.**
- [x] **Step 2: Run `cd backend && PYTHONPATH=packages/harness uv run pytest tests/test_agent_work_semantics.py -q`; verify the imports fail.**
- [x] **Step 3: Implement the enums and frozen Pydantic contracts.** Mutable defaults must use `Field(default_factory=...)`; normalize references, reject blank IDs, and require at least one non-empty position reference for a writable frame.
- [x] **Step 4: Implement `RoleAuthority.can_write()` and `requires_approval()`. A proactive frame may produce `topic_proposal` but may not authorize `direction_version`, `action_receipt`, publishing, messaging, spending, deletion, or identity changes.
- [x] **Step 5: Implement `build_interpretation_frame()` with compatibility checks between speech act, run mode, expected artifact, and authority; run focused tests, `ruff format`, and `ruff check`; commit with `feat: add native agent work semantics`.**

### Task 3: Build the persistent marketing position bootstrap

**Files:**
- Create: `backend/packages/harness/deerflow/marketing/position.py`
- Create: `backend/packages/harness/deerflow/marketing/bootstrap.py`
- Create: `backend/packages/harness/deerflow/tools/builtins/marketing_position_tool.py`
- Create: `backend/tests/test_marketing_position_bootstrap.py`
- Modify: `backend/packages/harness/deerflow/tools/tools.py`
- Modify: `backend/packages/harness/deerflow/tools/builtins/__init__.py`
- Reuse: `backend/packages/harness/deerflow/incubation/account_audience.py`, `host_product_profile.py`, `account_direction.py`, `project_bootstrap.py`, and the incubation ledger

**Interfaces:**

```python
class MarketingPositionBinding(BaseModel):
    project: ProjectRef
    logical_account: LogicalAccountRef
    position_ref: PositionRef
    subject_artifact_ids: tuple[str, ...] = ()
    audience_artifact_id: str | None = None
    direction_artifact_id: str | None = None

class MarketingBootstrapBrief(BaseModel):
    source_user_text: str
    subject_kind: Literal["user_business", "agent_self"]
    channel: str | None
    objective: str
    audience_route: AccountAudienceRouteDraft | None
    binding: MarketingPositionBinding
    frame_artifact_id: str
    subject_artifact_ids: tuple[str, ...]
    unknowns: tuple[str, ...]
    proposal_persistence_requested: bool = False

@dataclass(frozen=True)
class MarketingPositionRuntime:
    binding: MarketingPositionBinding
    authority: RoleAuthority
    repository: AccountDirectionRepository

async def build_marketing_bootstrap_brief(
    *,
    runtime: MarketingPositionRuntime,
    frame: InterpretationFrame,
    user_text: str,
    subject: MarketingSubjectSnapshot,
    audience_route: AccountAudienceRouteDraft | None,
    channel: str | None,
    objective: str,
    subject_artifacts: tuple[ArtifactEnvelope, ...],
    persist_frame: bool,
) -> MarketingBootstrapBrief: ...
```

- [x] **Step 1: Write tests proving the two user-business cases use `MarketingSubjectSnapshot(subject_kind="user_business")`, the self case uses `build_agent_self_subject()` and `HostProductProfile`, and no direction is persisted on a provisional first answer.**
- [x] **Step 2: Run `cd backend && PYTHONPATH=packages/harness uv run pytest tests/test_marketing_position_bootstrap.py -q`; verify missing modules fail.**
- [x] **Step 3: Implement `MarketingPositionBinding` and `MarketingBootstrapBrief` without duplicating business facts. Validate project, logical account, frame, subject, and authority ownership before returning a brief.
- [x] **Step 4: Implement `build_marketing_bootstrap_brief()` and the native `bootstrap_marketing_position` tool. The tool returns a provisional brief by default; it may call the existing account-direction proposal path only when the user explicitly requests persistence, and it must never confirm a direction implicitly.
- [x] **Step 5: Register the tool, run focused tests plus existing account-direction tests, format and lint; commit with `feat: add marketing position bootstrap`.**

### Task 4: Add evidence-bound signal review and topic proposals

**Files:**
- Create: `backend/packages/harness/deerflow/marketing/signals.py`
- Create: `backend/packages/harness/deerflow/marketing/opportunities.py`
- Create: `backend/tests/test_marketing_signal_review.py`
- Modify: `backend/packages/harness/deerflow/incubation/contracts.py` only to register shared artifact metadata if required

**Interfaces:**

```python
class SignalWindow(BaseModel):
    start: datetime
    end: datetime
    timezone: str
    label: str = "recent"

class SignalEvidence(BaseModel):
    signal_id: str
    title: str
    summary: str
    source_uri: str
    observed_at: datetime
    credibility: Literal["low", "medium", "high"]
    scope: str
    limitations: tuple[str, ...] = ()

class OpportunityCandidate(BaseModel):
    candidate_id: str
    signal_ids: tuple[str, ...]
    title: str
    angle: str
    relevance_reason: str
    content_audience: str
    evidence_artifact_ids: tuple[str, ...]
    risk_notes: tuple[str, ...] = ()
    suggested_next_action: Literal["ignore", "save_topic", "ask_user", "create_brief"]

class TopicProposal(OpportunityCandidate):
    proposal_revision: int = 1
    requires_user_confirmation: bool = True

class SignalReviewRun(BaseModel):
    run_id: str
    binding: MarketingPositionBinding
    frame_artifact_id: str
    window: SignalWindow
    signals: tuple[SignalEvidence, ...]
    candidates: tuple[OpportunityCandidate, ...]
    topic_proposals: tuple[TopicProposal, ...]
    limitations: tuple[str, ...] = ()

class SignalProvider(Protocol):
    async def read(self, *, window: SignalWindow, scope: tuple[str, ...]) -> Sequence[SignalEvidence | Mapping[str, Any]]: ...

class MarketingArtifactRepository(Protocol):
    async def put_artifact(self, artifact: ArtifactEnvelope) -> ArtifactEnvelope: ...
    async def list_artifacts(self, project: ProjectRef, *, logical_account: LogicalAccountRef | None = None, artifact_type: str | None = None) -> list[ArtifactEnvelope]: ...

async def review_marketing_signals(
    *,
    runtime: MarketingPositionRuntime,
    frame: InterpretationFrame,
    window: SignalWindow,
    provider: SignalProvider,
    subject: MarketingSubjectSnapshot,
    audience: AccountAudienceDecision | None,
    repository: MarketingArtifactRepository,
) -> SignalReviewRun: ...
```

- [x] **Step 1: Write tests for a relevant signal, an irrelevant hot signal, stale/limited evidence, zero signals, and duplicate-run idempotency.** Assert that a signal cannot become a topic proposal without a relevance reason and evidence reference.
- [x] **Step 2: Run `cd backend && PYTHONPATH=packages/harness uv run pytest tests/test_marketing_signal_review.py -q`; verify imports fail.**
- [x] **Step 3: Implement bounded signal contracts and the provider/repository protocols. Normalize source URI, observation time, credibility, and limitation fields; never persist raw credentials or arbitrary prompt text as evidence.**
- [x] **Step 4: Implement deterministic candidate filtering around subject/audience relevance. “Trending” alone must produce no proposal; low credibility must remain visible as a limitation.**
- [x] **Step 5: Seal `signal_snapshot`, `content_opportunity`, and `topic_proposal` artifacts through `ArtifactEnvelope` with project/account/frame parents, run focused tests, and commit with `feat: add evidence-bound marketing signal review`.**

### Task 5: Rebind MarketingLoop to position context and content lineage

**Files:**
- Modify: `backend/packages/harness/deerflow/marketing/loop.py`
- Modify: `backend/packages/harness/deerflow/tools/builtins/marketing_loop_tool.py`
- Modify: `backend/tests/test_marketing_loop.py`
- Create: `backend/tests/test_marketing_loop_lineage.py`
- Reuse: `backend/packages/harness/deerflow/incubation/content_run.py`, `content_intelligence/contracts.py`, and existing `AccountDirectionVersion` / `AccountLaunchPlan` readers

**Interfaces:**

```python
class MarketingRunContext(BaseModel):
    binding: MarketingPositionBinding
    frame_artifact_id: str
    subject_artifact_ids: tuple[str, ...]
    direction_artifact_id: str | None = None
    launch_plan_artifact_id: str | None = None
    topic_proposal_artifact_id: str | None = None

class MarketingLoop:
    async def run(
        self,
        *,
        context: MarketingRunContext,
        signal_window: SignalWindow | None = None,
        feedback: MarketingFeedback | Mapping[str, Any] | None = None,
    ) -> MarketingRun: ...
```

- [x] **Step 1: Update tests to pass `MarketingRunContext`; retain one explicit test-only compatibility adapter for the old in-memory constructor so existing fixture tests do not silently become production behavior.**
- [x] **Step 2: Run `cd backend && PYTHONPATH=packages/harness uv run pytest tests/test_marketing_loop.py tests/test_marketing_loop_lineage.py -q`; verify the new context argument fails until implementation changes.**
- [x] **Step 3: Validate binding ownership, frame parent, subject artifacts, and optional exact direction/launch-plan IDs before reading or writing content.**
- [x] **Step 4: Keep `content_map` as an optional annotation only; when a confirmed direction or explicit topic request exists, call `seal_content_run_artifacts()` so the resulting `TopicBrief`, `MessagePlan`, and `BaseDraft` point to the exact subject, frame, evidence, and direction parents.**
- [x] **Step 5: Make production feedback persistence artifact-backed; keep `InMemoryFeedbackStore` only in tests, run existing content-intelligence tests, formatting, lint, and commit with `feat: bind marketing loop to position lineage`.**

### Task 6: Add proactive signal review through the existing scheduler

**Files:**
- Create: `backend/packages/harness/deerflow/marketing/proactive.py`
- Create: `backend/tests/test_marketing_proactive.py`
- Modify: `backend/packages/harness/deerflow/persistence/scheduled_tasks/model.py`
- Modify: `backend/packages/harness/deerflow/persistence/scheduled_tasks/sql.py`
- Modify: `backend/app/gateway/routers/scheduled_tasks.py`
- Modify: `backend/app/scheduler/service.py` only to pass validated binding metadata through normal `launch_run`
- Create: `backend/packages/harness/deerflow/persistence/migrations/versions/0018_scheduled_task_marketing_binding.py`

**Interfaces:**

```python
class MarketingScheduleBinding(BaseModel):
    binding_artifact_id: str
    owner_user_id: str
    project_id: str
    logical_account_id: str
    position_id: str
    signal_scope: tuple[str, ...]
    review_window_hours: int = Field(default=48, ge=1, le=168)
    notify_channel: Literal["thread"] = "thread"

class MarketingRuntimeFactory(Protocol):
    async def from_binding_artifact(self, *, binding_artifact_id: str, owner_user_id: str) -> MarketingPositionRuntime: ...

async def create_marketing_signal_schedule(
    *,
    user_id: str,
    binding: MarketingScheduleBinding,
    cron: str,
    timezone: str,
    task_repository: ScheduledTaskRepository,
    artifact_repository: MarketingArtifactRepository,
) -> dict[str, Any]: ...

async def run_scheduled_marketing_signal_review(
    *,
    binding_artifact_id: str,
    scheduled_run_metadata: Mapping[str, Any],
    runtime_factory: MarketingRuntimeFactory,
) -> SignalReviewRun: ...
```

- [x] **Step 1: Write API and service tests proving schedule creation accepts only a server-owned binding artifact, rejects a prompt-supplied project/account scope, stores the 48-hour default, and creates a normal scheduled task.**
- [x] **Step 2: Run the focused scheduler tests; verify the binding column/request field and service function are absent.**
- [x] **Step 3: Add a nullable `marketing_binding_artifact_id` field to scheduled task persistence and migration `0018_scheduled_task_marketing_binding.py`, with `down_revision = "0017_account_launch_plan_unique"`. Keep ordinary user-created schedules unchanged.**
- [x] **Step 4: Extend create/update request validation so a marketing schedule resolves and ownership-checks the binding artifact; write only its ID into the task row. The launched prompt remains a fixed internal instruction; the server injects the validated binding through metadata.**
- [x] **Step 5: Route execution through `ScheduledTaskService.dispatch_task()` and normal `launch_run` with `context.non_interactive=true`; run the signal review, persist proposals, notify in the bound thread, never publish, and commit with `feat: schedule proactive marketing reviews`.**

### Task 7: Add bounded creative exploration, independent comparison, and local editing

**Files:**
- Create: `backend/packages/harness/deerflow/marketing/creative.py`
- Create: `backend/tests/test_marketing_creative_work.py`
- Modify: `backend/packages/harness/deerflow/marketing/__init__.py`

**Interfaces:**

```python
class ExplorationRoute(BaseModel):
    route_id: str
    question: str
    material_scope: tuple[str, ...] = ()
    max_candidates: int = Field(default=2, ge=1, le=3)

class CandidateSample(BaseModel):
    candidate_id: str
    route_id: str
    title: str
    sample: str
    rationale: str
    source_artifact_ids: tuple[str, ...] = ()
    constraints: tuple[str, ...] = ()

class ExplorationRun(BaseModel):
    run_id: str
    binding: MarketingPositionBinding
    frame_artifact_id: str
    routes: tuple[ExplorationRoute, ...]
    candidates: tuple[CandidateSample, ...]
    budget: int
    limitations: tuple[str, ...] = ()

class ColdRead(BaseModel):
    candidate_id: str
    understood_meaning: str
    confusion_points: tuple[str, ...] = ()
    strengths: tuple[str, ...] = ()
    risks: tuple[str, ...] = ()

class CandidateComparison(BaseModel):
    comparison_id: str
    candidate_ids: tuple[str, ...]
    professional_notes: str
    cold_reads: tuple[ColdRead, ...] = ()
    selected_candidate_id: str | None = None
    dissent: tuple[str, ...] = ()
    selection_reason: str | None = None

class EditInstruction(BaseModel):
    source_candidate_id: str
    preserve_core: str
    defect_to_fix: str
    requested_change: str

class DevelopedWork(BaseModel):
    source_candidate_id: str
    core_preserved: str
    revised_sample: str
    change_log: tuple[str, ...]
    parent_artifact_ids: tuple[str, ...]
```

- [x] **Step 1: Write tests for one-route and multi-route exploration, bounded candidate counts, preserved source and frame parents, and a task that correctly skips exploration when it is unnecessary.**
- [x] **Step 2: Write tests proving the comparison reads candidate samples without treating author rationale as audience evidence, records cold-read confusion and dissent, and cannot select an unknown candidate.**
- [x] **Step 3: Implement the contracts and deterministic artifact builders. Seal `creative_candidate`, `creative_cold_read`, `creative_comparison`, and `creative_developed_work` with project/account/frame parents and content-addressed replay IDs; keep the number of routes configurable up to three instead of forcing three every time.**
- [x] **Step 4: Implement local editing so `DevelopedWork` names the preserved core, defect, requested change, change log, and parent IDs. Do not create `TopicBrief`, `MessagePlan`, or `BaseDraft` from a comparison until selection/approval is explicit, except for a direct one-off create request.**
- [x] **Step 5: Run focused creative, signal, and lineage tests, format/lint, and commit with `feat: add bounded marketing creative exploration`.**

### Task 8: Wire Lead behavior and approval boundaries without enlarging the identity prompt

**Files:**
- Modify: `backend/packages/harness/deerflow/agents/lead_agent/prompt.py`
- Modify if needed: `backend/packages/harness/deerflow/agents/lead_agent/agent_core_contract.py` only for a compact production reference to work-frame rules; frozen experimental charters need no edits when the runtime rule lives in `prompt.py`
- Modify: `backend/packages/harness/deerflow/tools/builtins/marketing_position_tool.py`
- Modify: `backend/packages/harness/deerflow/tools/builtins/marketing_loop_tool.py`
- Create: `backend/packages/harness/deerflow/tools/builtins/marketing_work_tool.py` (or an equivalent native tool module exposing signal and creative artifacts)
- Modify: `backend/packages/harness/deerflow/tools/tools.py` and builtins exports for the new native capabilities
- Create: `backend/tests/test_lead_marketing_position_behavior.py`

**Interfaces:**

```python
# MARKETING_POSITION_RUNTIME_RULES is maintained in lead_agent/prompt.py.

def build_marketing_tool_context(
    *,
    frame: InterpretationFrame,
    runtime: MarketingPositionRuntime,
) -> dict[str, Any]: ...
```

- [x] **Step 1: Write behavior tests asserting account-start requests produce a provisional direction proposal, signal-review requests produce a bounded review, self-marketing resolves through `HostProductProfile`, and proactive runs cannot confirm or publish.**
- [x] **Step 2: Run the behavior tests and capture the failure before adding the compact runtime rule.**
- [x] **Step 3: Add only a compact pointer to Work/Meaning semantics and approval boundaries to the production Lead context; do not paste the design document or domain facts into `IDENTITY_MAX_UTF8_BYTES`-bounded identity content.**
- [x] **Step 4: Expose signal review and Task 7 candidate/comparison/edit services as native Lead tools using server-owned runtime scope. Tool descriptions expose semantic inputs and expected artifacts rather than a fixed sequence; maintain `ask_clarification` exclusion for non-interactive runs. The implemented cold read uses a fresh configured-model invocation; no permanent team or subagent is required.**
- [x] **Step 4a: Return provisional bootstrap data to the Lead so it can deliver a usable account judgment. Production `run_marketing_loop` must consume Lead/model-authored draft and qualitative review or a selected developed-work artifact; the canned generator/truthiness score remain explicitly test/demo-only. Allow evidence-bound model relevance judgments so an external connection does not require industry keyword overlap.**
- [x] **Step 5: Run prompt, tool, and scheduled non-interactive tests; format, lint, and commit with `feat: route lead through marketing position semantics`.**

### Task 9: End-to-end evaluation, documentation, and handoff

**Files:**
- Create: `backend/tests/evals/test_marketing_position_evals.py`
- Modify: `backend/tests/conftest.py` only to retain existing top-level test-helper imports after packaging the canonical fixtures
- Create: `docs/marketing-agent/MARKETING_POSITION_AGENT.md`
- Modify: `docs/marketing-agent/README.md`
- Modify: `backend/AGENTS.md` or the nearest module guide if the final implementation introduces a new required boundary
- Modify: `docs/content-intelligence-v6/LEDGER.md` only to record reuse, replacement, or explicit non-reuse decisions

**Interfaces:**
- Evaluation entry point: `cd backend && PYTHONPATH=packages/harness uv run pytest tests/evals/test_marketing_position_evals.py -q`.
- Report fields: `case_id`, `frame_speech_act`, `subject_kind`, `proposal_status`, `artifact_parent_ids`, `approval_required`, `side_effects`, `limitations`.

- [x] **Step 1: Write three end-to-end tests using `MARKETING_POSITION_CASES`: native Lead-tool bootstrap that continues to a user-facing judgment, explicit direction confirmation, evidence-bound signal review, topic proposal, and optional content draft lineage. Exercise optional creative routes, independent cold read/comparison, local editing, model-authored work, natural shown-topic adoption, direct one-off content creation, and actual user feedback through the actual tools rather than only calling library builders. Keep model review distinct from user feedback. Treat these as structural integration tests, not proof of live creative quality or spread.**
- [x] **Step 2: Add negative tests for prompt-selected account scope, self-marketing using user facts, automatic direction confirmation, unsupported trend claims, and publishing from proactive mode.**
- [x] **Step 3: Run the focused suite, then `cd backend && make format`, `uv run ruff check`, and the relevant existing backend tests; record exact counts and any pre-existing failures.**
- [x] **Step 4: Document the runtime model, three examples, scheduler binding, approval boundary, recovery behavior, and how future Organization/Department/Position/Assignment references fit without implementing the organization backend. State accurately that the default scheduler reads stored signal evidence; configured web/search tools can supply materials but this change does not install an automatic cross-platform trend collector. Separate fixture verification from real model/sample adoption evaluation.**
- [x] **Step 5: Run `git diff --check`, scan the plan/spec for placeholder markers, review artifact parent and enum names across tasks, and commit the final plan/spec with `docs: document marketing position agent`. Remove accidentally tracked scratch reports from the index while preserving their local files for the final review; permanent usage and verification belong in the product documentation.**

## Final verification checklist

- [x] `InterpretationFrame` is created before business-specific signal or content work.
- [x] Scripted Lead/native-tool journeys complete all three cases without a fixed pipeline; live autonomous choice and quality remain unverified.
- [x] User-business and Agent-self subject facts cannot cross-contaminate.
- [x] A recent signal is filtered by business/audience relevance and evidence limits.
- [x] When exploration is warranted, the system can retain bounded independent routes, short samples, an independent cold read, and a local edit without fabricating performance metrics.
- [x] Proactive runs produce proposals or explicit blockers, never unapproved external actions.
- [x] Proposals/content carry scoped envelopes and exact frame/subject parents; source evidence carries its scoped envelope. Tested review, cold-read, feedback and due-slot replays are idempotent.
- [x] Scheduled runs use existing leases, run records, recovery, and non-interactive behavior.
- [x] A developed work artifact preserves its selected candidate core and records the defect/change lineage.
- [x] No task introduces a second executor, sibling always-on agent, or content-map hard gate.
