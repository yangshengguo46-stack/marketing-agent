# Task 6 report: schedule proactive marketing reviews

## Status

Complete for the Task 6 scheduler boundary. Proactive marketing reviews now use the existing scheduled-task repository, lease/dispatch path, and Gateway `launch_run` lifecycle. A schedule can reference only an owner-validated binding artifact; the persisted row stores the nullable artifact ID and the launched metadata carries that ID plus the server owner.

## Commits

- `4eaea479` — `feat: schedule proactive marketing reviews`
- `docs: record Task 6 report` (this report)

## Files

- `backend/packages/harness/deerflow/marketing/proactive.py`
- `backend/tests/test_marketing_proactive.py`
- `backend/packages/harness/deerflow/persistence/scheduled_tasks/model.py`
- `backend/packages/harness/deerflow/persistence/scheduled_tasks/sql.py`
- `backend/packages/harness/deerflow/persistence/migrations/versions/0018_scheduled_task_marketing_binding.py`
- `backend/app/gateway/routers/scheduled_tasks.py`
- `backend/app/scheduler/service.py`
- `backend/packages/harness/deerflow/marketing/__init__.py`
- `backend/AGENTS.md`
- `backend/packages/harness/deerflow/persistence/migrations/AGENTS.md`

## Red/green evidence

Red phase:

```text
cd backend && PYTHONPATH=packages/harness uv run pytest tests/test_marketing_proactive.py -q
ERROR during collection: ModuleNotFoundError: No module named 'deerflow.marketing.proactive'
```

Green phase and focused regression coverage:

```text
cd backend && PYTHONPATH=packages/harness uv run pytest tests/test_marketing_proactive.py -q
7 passed

cd backend && PYTHONPATH=packages/harness uv run pytest tests/test_marketing_proactive.py tests/test_marketing_signal_review.py tests/test_marketing_position_bootstrap.py tests/test_marketing_loop.py tests/test_marketing_loop_lineage.py tests/test_scheduled_task_service.py tests/test_scheduled_task_router_behavior.py tests/test_scheduled_task_repository.py -q
102 passed
```

Quality checks:

```text
cd backend && uv run ruff format --check app/gateway/routers/scheduled_tasks.py app/scheduler/service.py packages/harness/deerflow/marketing/proactive.py packages/harness/deerflow/marketing/__init__.py packages/harness/deerflow/persistence/scheduled_tasks/model.py packages/harness/deerflow/persistence/scheduled_tasks/sql.py packages/harness/deerflow/persistence/migrations/versions/0018_scheduled_task_marketing_binding.py tests/test_marketing_proactive.py
8 files already formatted

cd backend && uv run ruff check app/gateway/routers/scheduled_tasks.py app/scheduler/service.py packages/harness/deerflow/marketing/proactive.py packages/harness/deerflow/marketing/__init__.py packages/harness/deerflow/persistence/scheduled_tasks/model.py packages/harness/deerflow/persistence/scheduled_tasks/sql.py packages/harness/deerflow/persistence/migrations/versions/0018_scheduled_task_marketing_binding.py tests/test_marketing_proactive.py
All checks passed!

git diff --check
clean
```

## Implementation

- Added frozen `MarketingScheduleBinding` with a 48-hour default and bounded review window, owner/project/account/position identity, signal scope, and thread notification mode.
- Added owner-scoped artifact resolution. Envelope ownership and project/account identity must agree with the binding payload; missing, forged, or mismatched artifacts fail closed.
- Added `create_marketing_signal_schedule()`, which normalizes the cron/timezone, creates an ordinary scheduled task, stores only `marketing_binding_artifact_id`, and replaces any client prompt with a fixed non-publishing signal-review instruction.
- Added `run_scheduled_marketing_signal_review()`, which requires matching scheduler metadata, a server owner, and non-interactive context before delegating to the bound runtime review method. Runtime adapters can return proposals or blockers and cannot be selected through prompt or schedule scope fields.
- Added migration `0018_scheduled_task_marketing_binding` after `0017_account_launch_plan_unique`; ordinary schedules continue to use a null binding reference.
- Extended scheduler dispatch metadata without changing lease, replay, overlap, restart, or completion handling.

## Self-review

The scheduler remains the sole timing and execution owner. Existing ordinary schedules still use their caller prompt and the same repository/service behavior. Marketing creation and updates resolve the artifact under the authenticated user, reject request models with client project/account/position fields, force the internal prompt, and preserve the normal `fresh_thread_per_run` or owner-checked `reuse_thread` choices. No direction confirmation, publication, messaging, or spending path was added.

## Concerns

- Several pre-existing persistence bootstrap tests hard-code `0017_account_launch_plan_unique` as the migration head. They now fail their expected-head assertion until those tests are updated to `0018_scheduled_task_marketing_binding`; no migration behavior failure was observed in the focused scheduler suite.
- `run_scheduled_marketing_signal_review()` intentionally delegates to a runtime adapter method (`run_signal_review`, `review_signals`, or `run_marketing_signal_review`). The normal Gateway run still receives the fixed prompt and metadata; a later Lead integration task can provide the concrete runtime adapter and notification sink.
