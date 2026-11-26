Filed as: 261126-offline-e2e-cli
FKA:
AKA:
Legacy index:

keywords: testing, e2e, cli, offline, sandbox

Parent:
Depends on:
Blocks:
Blocked by:
Related: 260802-end-to-end-workflow-testing, 260803-evaluate-mechanical-predicates

# Prefer installed venv CLI entrypoint in E2E tests

Allow `tests/test_e2e_workflow.py` and `tests/test_query_e2e.py` to invoke the
installed `vcs-tree` console-script entrypoint in the active Python environment
without requiring network access via `uv run`.

## Current Reality

`run_cli` in `tests/test_e2e_workflow.py` and `tests/test_query_e2e.py`
unconditionally invokes `["uv", "run", "vcs-tree", ...]`. When `UV_CACHE_DIR`
is cold or network access is unavailable (such as inside a sandbox), `uv run`
attempts to resolve `hatchling` from PyPI and fails all 8 E2E tests.

## Desired Reality

`run_cli` resolves the sibling `vcs-tree` console-script entrypoint next to
`sys.executable` when present, falling back to `uv run vcs-tree` otherwise.
All 401 tests pass offline in the active `.venv`.

## Decisions

- Keep `run_cli` local to each test module per local test isolation practice.
- Fall back to `["uv", "run", "vcs-tree", ...]` if the sibling entrypoint does
  not exist.

## Evidence

- `.venv/bin/ruff format --check src/vcs_tree tests` (44 files formatted)
- `.venv/bin/ruff check src/vcs_tree tests` (all checks passed)
- `.venv/bin/pytest -q`: 401 passed in 5.27s with 100.00% statement and branch
  coverage (3640 statements, 1264 branches).
