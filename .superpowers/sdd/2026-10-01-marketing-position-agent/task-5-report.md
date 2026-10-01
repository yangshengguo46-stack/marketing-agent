# Task 5 report: bind MarketingLoop to position lineage

## Status

Implemented and committed. The MarketingLoop now requires a validated `MarketingRunContext` for normal runs. The old unbound constructor behavior is available only through the explicit `MarketingLoop.for_test()` compatibility adapter.

## Commits

- `2b8abae6` — `feat: bind marketing loop to position lineage`
- `f5ee9cab` — `fix: sanitize marketing position gateway metadata`

## Files

- `backend/packages/harness/deerflow/marketing/loop.py`
- `backend/packages/harness/deerflow/marketing/__init__.py`
- `backend/packages/harness/deerflow/tools/builtins/marketing_loop_tool.py`
- `backend/packages/harness/deerflow/tools/builtins/__init__.py`
- `backend/packages/harness/deerflow/tools/tools.py`
- `backend/tests/test_marketing_loop.py`
- `backend/tests/test_marketing_loop_lineage.py`
- `backend/app/gateway/services.py`
- `backend/app/gateway/routers/threads.py`
- `backend/app/gateway/routers/incubation_projects.py`
- `backend/tests/test_gateway_services.py`
- `backend/tests/test_threads_router.py`

## Implementation

- Added frozen `MarketingRunContext` with exact binding, frame, subject, direction, launch-plan, and topic-proposal receipt fields.
- Validated repository scope, artifact type, payload contracts, frame position, subject IDs, direction ownership, confirmed launch-plan state, and topic-proposal ownership before business/audience/trend adapters run.
- Kept `content_map` optional. Direction roots annotate or supply the generated content-world root; no map is required for an ordinary run.
- For a confirmed direction or explicit topic proposal, built the minimal content-intelligence bundle and reused `seal_content_run_artifacts()` for the `content_reading`, candidate-map, `TopicBrief`, `MessagePlan`, and `BaseDraft` chain. Reading parents include the exact frame, subject, topic/launch receipts, and matching signal snapshot evidence.
- Persisted production feedback as a `marketing_feedback` artifact with exact position receipts as parents. `InMemoryFeedbackStore` remains reachable only through `for_test()`.
- Rebound the native built-in tool schema to accept a position context.

## Verification evidence

### Red evidence

- Before the compatibility adapter was added, the existing fixture tests failed because normal `MarketingLoop.run()` correctly rejected a missing context (`2 failed, 1 passed`). The fixtures were then updated to call `MarketingLoop.for_test()` explicitly.
- `tests/test_content_intelligence_tool.py` was run and had 53 passed, 2 unrelated existing failures in `_fetch_content_world_evidence` fallback tests (both returned `None` where the pre-existing tests expected mocked local/configured fetch output). No content-intelligence files were changed for those failures.

### Green evidence

- `PYTHONPATH=packages/harness uv run pytest tests/test_marketing_loop.py tests/test_marketing_loop_lineage.py -q` — 6 passed.
- `PYTHONPATH=packages/harness uv run pytest tests/test_marketing_loop.py tests/test_marketing_loop_lineage.py tests/test_incubation_content_run.py tests/test_content_intelligence_contracts.py tests/test_content_intelligence_delivery.py -q` — 57 passed.
- `PYTHONPATH=packages/harness uv run pytest tests/test_marketing_position_bootstrap.py tests/test_marketing_signal_review.py tests/test_marketing_loop.py tests/test_marketing_loop_lineage.py -q` — 38 passed.
- `uv run ruff format packages/harness/deerflow/marketing/loop.py` — clean.
- `uv run ruff check packages/harness/deerflow/marketing/loop.py packages/harness/deerflow/tools/builtins/marketing_loop_tool.py tests/test_marketing_loop.py tests/test_marketing_loop_lineage.py` — clean.
- `git diff --check` — clean.

## Gateway propagation fix

The native Gateway run boundary now resolves the marketing position from the
authenticated owner-scoped thread binding. The first bound run receives the
server-owned default `PositionRef(position_id="marketing-position")`; an
existing server binding is validated and reused. Client values in request
context, runnable config, or metadata are removed, and the validated position
reference is injected into both `config["context"]` and legacy
`config["configurable"]`. Position metadata is reserved from public thread
patches and copied to branches with the project/account binding.

### Gateway verification

- `PYTHONPATH=packages/harness uv run pytest tests/test_gateway_services.py -q -k 'marketing_position or rehydrates_logical_account'` — 2 passed.
- `PYTHONPATH=packages/harness uv run pytest tests/test_gateway_services.py -q` — 138 passed.
- `PYTHONPATH=packages/harness uv run pytest tests/test_marketing_loop.py tests/test_marketing_loop_lineage.py tests/test_incubation_content_run.py tests/test_content_intelligence_contracts.py tests/test_content_intelligence_delivery.py tests/test_marketing_position_bootstrap.py tests/test_marketing_signal_review.py tests/test_gateway_services.py -q` — 235 passed.
- `uv run ruff format --check app/gateway/services.py app/gateway/routers/threads.py tests/test_gateway_services.py packages/harness/deerflow/marketing/loop.py packages/harness/deerflow/tools/builtins/marketing_loop_tool.py tests/test_marketing_loop.py tests/test_marketing_loop_lineage.py` — clean.
- `uv run ruff check app/gateway/services.py app/gateway/routers/threads.py tests/test_gateway_services.py packages/harness/deerflow/marketing/loop.py packages/harness/deerflow/tools/builtins/marketing_loop_tool.py tests/test_marketing_loop.py tests/test_marketing_loop_lineage.py` — clean.
- `git diff --check` — clean.

### Gateway self-review and concerns

- The position is resolved only after the existing authenticated project and
  logical-account checks, then written through the owner-scoped thread store;
  model-supplied position fields cannot override it.
- A thread without a stored position receives the native tool's deterministic
  server default. Deployments that need multiple positions should establish a
  server-controlled `marketing_position_ref` before invoking the loop.
- The pre-existing two mocked content-intelligence fetch fallback failures
  remain unchanged and are documented above.

## Final Gateway admission fix

First-run thread admission now sanitizes `RunRecord.metadata` before
`_ensure_thread_metadata` can create a thread. Client-supplied
`marketing_position_id` and `marketing_position_ref` values are removed, then
only the server-resolved binding is merged. Project/account binding changes
clear stale position metadata, and branch creation copies position metadata
whenever it is present in the source thread.

### Final fix verification

- `PYTHONPATH=packages/harness uv run pytest tests/test_gateway_services.py -q -k 'position'` — 2 passed.
- `PYTHONPATH=tests:packages/harness uv run pytest tests/test_incubation_projects_router.py tests/test_threads_router.py -q` — 91 passed, 1 warning.
- `PYTHONPATH=tests:packages/harness uv run pytest tests/test_threads_router.py -q -k 'branch_thread_uses_materialized_history'` — 1 passed, 1 warning.
- `PYTHONPATH=packages/harness uv run pytest tests/test_marketing_loop.py tests/test_marketing_loop_lineage.py tests/test_incubation_content_run.py tests/test_content_intelligence_contracts.py tests/test_content_intelligence_delivery.py tests/test_marketing_position_bootstrap.py tests/test_marketing_signal_review.py tests/test_gateway_services.py -q` — 235 passed.
- `uv run ruff format --check app/gateway/services.py app/gateway/routers/threads.py app/gateway/routers/incubation_projects.py tests/test_gateway_services.py packages/harness/deerflow/marketing/loop.py packages/harness/deerflow/tools/builtins/marketing_loop_tool.py tests/test_marketing_loop.py tests/test_marketing_loop_lineage.py` — clean.
- `uv run ruff check app/gateway/services.py app/gateway/routers/threads.py app/gateway/routers/incubation_projects.py tests/test_gateway_services.py packages/harness/deerflow/marketing/loop.py packages/harness/deerflow/tools/builtins/marketing_loop_tool.py tests/test_marketing_loop.py tests/test_marketing_loop_lineage.py` — clean.
- `git diff --check` — clean.

## Self-review

The harness/app boundary is preserved: the loop imports only harness contracts and repositories. Context validation happens before adapter reads. Content lineage is append-only through the existing seal function, and feedback cannot be recorded to the in-memory store during a normal bound run.

## Concerns

- Direct standalone invocation without an authenticated `ToolRuntime` fails closed; normal agent execution must provide the server-owned runtime scope and repository.
- The larger content-intelligence tool suite retains two pre-existing mocked fetch fallback failures described above.

## Review fixes (follow-up)

- Confirmed `AccountLaunchPlan` is now required to be the exact current confirmed plan selected by `select_current_account_launch_plan`, with envelope revision validation, a non-legacy direction parent, exact direction binding, and an exact `launch_topic_seed_id`; the seal call now passes both the launch-plan artifact and seed into `seal_content_run_artifacts()`.
- Confirmed direction selection now uses `select_current_account_direction`, including envelope revision checks and current-artifact identity. Optional `content_map` root hints are ignored when they disagree with a confirmed direction; they no longer block a valid run.
- Repository reads are restricted to the bound logical account. Topic-proposal evidence IDs are resolved exactly, signal snapshots are checked against the frame and requested `SignalWindow`, and unrelated or stale snapshots are excluded/rejected. Missing persisted signal evidence becomes an explicit TopicBrief limitation.
- Added server `Runtime` injection and incubation-repository lookup to the native tool, with authenticated owner/project/account scope checks before model-supplied context is accepted.
- Bound run, message-plan, and base-draft identifiers are deterministic content hashes; replay reuses the same sealed artifacts.
- Content sealing now requires a frame whose speech act, expected artifact, and authority can produce the complete TopicBrief -> MessagePlan -> BaseDraft chain. A topic proposal requiring confirmation is rejected unless the frame is a confirmed approval frame.

### Follow-up verification

- `PYTHONPATH=packages/harness uv run pytest tests/test_marketing_loop.py tests/test_marketing_loop_lineage.py tests/test_incubation_content_run.py tests/test_content_intelligence_contracts.py tests/test_content_intelligence_delivery.py tests/test_marketing_position_bootstrap.py tests/test_marketing_signal_review.py -q` — 96 passed (13 marketing loop/lineage tests).
- `uv run ruff format packages/harness/deerflow/marketing/loop.py packages/harness/deerflow/tools/builtins/marketing_loop_tool.py tests/test_marketing_loop.py tests/test_marketing_loop_lineage.py` — clean.
- `uv run ruff check packages/harness/deerflow/marketing/loop.py packages/harness/deerflow/tools/builtins/marketing_loop_tool.py tests/test_marketing_loop.py tests/test_marketing_loop_lineage.py` — clean.
- `git diff --check` — clean.
