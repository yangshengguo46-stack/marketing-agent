# Task 3 report: marketing position bootstrap

## Status

Complete. The first marketing position projection is implemented with provisional-by-default behavior. A bootstrap run validates owner, project, logical-account, position, subject, frame, and authority relationships. It can seal an interpretation-frame artifact only when persistence is requested. Account direction proposal persistence is opt-in and never confirms a direction.

## Commit

`feat: add marketing position bootstrap` (`800a28f4`)

Follow-up transactional guard: `fix: guard marketing proposal persistence` (`5e9f017d`).

Follow-up lineage tightening: `fix: bind bootstrap subject references exactly` (`a151415d`).

Review fixes: rollback failed explicit persistence, reject forged position refs,
and enforce source/HostProductProfile provenance in `c18e6192`.

Exact self-profile parent tightening: `fix: require exact self profile lineage` (`5b76993f`).

## Files

- `backend/packages/harness/deerflow/marketing/position.py`
- `backend/packages/harness/deerflow/marketing/bootstrap.py`
- `backend/packages/harness/deerflow/tools/builtins/marketing_position_tool.py`
- `backend/packages/harness/deerflow/tools/tools.py`
- `backend/packages/harness/deerflow/tools/builtins/__init__.py`
- `backend/tests/test_marketing_position_bootstrap.py`

The existing uncommitted `marketing_loop` prototype files were preserved and are outside this commit.

## Red/green evidence

- Red phase: the Task 3 imports were unavailable before implementation.
- Green phase: `8 passed` in the focused bootstrap suite before the follow-up guard; `9 passed` after it.
- Existing direction and acceptance coverage: `22 passed`.

## Validation commands/results

```text
cd backend && PYTHONPATH=packages/harness uv run pytest tests/test_marketing_position_bootstrap.py -q
8 passed in 3.51s

cd backend && PYTHONPATH=packages/harness uv run pytest tests/test_account_direction.py tests/test_account_direction_tool.py tests/test_marketing_position_cases.py -q
22 passed in 3.90s (initial implementation); the final combined run below passed 31 tests.

cd backend && PYTHONPATH=packages/harness uv run ruff format --check packages/harness/deerflow/marketing/position.py packages/harness/deerflow/marketing/bootstrap.py packages/harness/deerflow/tools/builtins/marketing_position_tool.py packages/harness/deerflow/tools/tools.py packages/harness/deerflow/tools/builtins/__init__.py tests/test_marketing_position_bootstrap.py
6 files already formatted

cd backend && PYTHONPATH=packages/harness uv run ruff check packages/harness/deerflow/marketing/position.py packages/harness/deerflow/marketing/bootstrap.py packages/harness/deerflow/tools/builtins/marketing_position_tool.py packages/harness/deerflow/tools/tools.py packages/harness/deerflow/tools/builtins/__init__.py tests/test_marketing_position_bootstrap.py
All checks passed!

git diff --check
clean
```

Final combined focused run after the transactional guard:

```text
cd backend && PYTHONPATH=packages/harness uv run pytest tests/test_marketing_position_bootstrap.py tests/test_account_direction.py tests/test_account_direction_tool.py tests/test_marketing_position_cases.py -q
31 passed in 3.52s
```

## Self-review

- User-business subjects are constructed from the latest real user text; supplied facts must be present in that text.
- Agent-self subjects are built from the server-owned `HostProductProfile`; profile facts are never accepted as user input.
- Provisional bootstrap does not call `put_artifact`, does not create a direction proposal, and does not confirm a direction.
- Explicit proposal persistence seals the profile/frame lineage as needed and calls only `propose_account_direction`; confirmation remains a separate exact-receipt operation.
- Frame persistence uses `ArtifactEnvelope` with the selected subject artifacts as exact parents and preserves shared project/logical-account ownership checks.
- The native tool is registered in the built-in tool catalog and returns a direct provisional brief.
- Explicit persistence compensates profile, frame, proposal, and newly-created project/account rows when a later write fails; regression coverage forces failure after proposal insertion.
- The tool accepts a position ref only when it exactly matches the server-owned runtime ref.
- User-business capabilities, resources, constraints, and goals must be present in the latest real user text; agent-self snapshots must exactly reconstruct from one sealed `host_product_profile` parent.

## Concerns

The native tool derives the position authority from server runtime context when available and uses a bounded default authority for local embedded calls. Full production wiring of server-owned authority snapshots and richer subject extraction remains a later integration task. The report and code intentionally do not add a new direction-confirmation path.

## Review-fix validation

```text
cd backend && PYTHONPATH=packages/harness uv run pytest tests/test_marketing_position_bootstrap.py -q
15 passed in 2.90s

cd backend && PYTHONPATH=packages/harness uv run pytest tests/test_account_direction.py tests/test_account_direction_tool.py tests/test_marketing_position_cases.py tests/test_incubation_ledger.py -q
42 passed in 7.39s

cd backend && PYTHONPATH=packages/harness uv run ruff format --check packages/harness/deerflow/marketing/position.py packages/harness/deerflow/marketing/bootstrap.py packages/harness/deerflow/tools/builtins/marketing_position_tool.py packages/harness/deerflow/tools/tools.py packages/harness/deerflow/tools/builtins/__init__.py packages/harness/deerflow/persistence/incubation_ledger/sql.py tests/test_marketing_position_bootstrap.py
All files already formatted

cd backend && PYTHONPATH=packages/harness uv run ruff check packages/harness/deerflow/marketing/position.py packages/harness/deerflow/marketing/bootstrap.py packages/harness/deerflow/tools/builtins/marketing_position_tool.py packages/harness/deerflow/tools/tools.py packages/harness/deerflow/tools/builtins/__init__.py packages/harness/deerflow/persistence/incubation_ledger/sql.py tests/test_marketing_position_bootstrap.py
All checks passed!

git diff --check
clean
```
