Filed as: 261226-jj-bookmarks-and-pulse-observability
FKA:
AKA:
Legacy index:

keywords: jj, bookmarks, pulse, warnings, summary, launchd, observability

Parent:
Depends on:
Blocks:
Blocked by:
Related: 261204-launchd-pulse-template, 261216-blocking-scan-and-shallow-boundary-category

# Fix jj bookmark Option<Commit> errors, surface refresh warnings, and improve pulse observability

Eliminate bogus `<error: no value set to option<commit>>` bookmark targets in `JjAdapter`, surface workspace-level `jj.working_copy_refresh` failures in pulse warnings, render actionable warning details in `render_summary()`, and make nightly `run-pulse.sh` agent-first (`--json-out`, `exit 3` propagation, log rotation).

## Current Reality
- `JjAdapter._bookmarks()` (`src/vcs_tree/jj_adapter.py`) evaluates `self.normal_target().commit_id()`, `self.removed_targets().map(|c| c.commit_id())`, and `self.added_targets().map(|c| c.commit_id())` directly. Under `jj 0.48.0`, absent/deleted `Option<Commit>` values emit `<Error: No value set to Option<Commit>>`, which `_id()` lowercases and stores as an `object_id`, triggering `@scan|enrichment|missing_object` (`exit 3`).
- `_snapshot_warnings()` (`src/vcs_tree/pulse.py`) inspects only `repository["collection"]` and `history_boundary`, silently ignoring failed `workspaces[*].working_copy.refresh` attempts (e.g., `Archive/Code/toas-py315` `EDEADLK` panic) when `--ignore-working-copy` fallback succeeds.
- `render_summary()` (`src/vcs_tree/pulse_render.py`) prints only aggregate warning counts without listing which repositories or warnings fired.
- `scripts/run-pulse.sh` remaps `exit 3 -> 0`, writes no standalone machine-readable latest-pulse file, and appends to `vcs-tree-pulse.log` without rotation.

## Desired Reality
- `JjAdapter._bookmarks()` guards `normal_target()`, `removed_targets()`, and `added_targets()` against absent `Option<Commit>` values, and `_parse_bookmark()` rejects any `<error:` target string as a `jj.bookmarks` `parse_error`.
- `_snapshot_warnings()` emits a warning record for any workspace with `working_copy.refresh.state == "failed"`, while keeping pulse `outcome` `complete` (`exit 0`) when fallback `@` succeeded.
- `render_summary()` prints bounded inline warning lines (lifecycle, repository path/key, component/kind/stage, and message/`object_ids`) whenever non-informational warnings are present.
- `vcs-tree history pulse` supports `--json-out PATH` (atomic write of canonical pulse JSON alongside any `--format` stdout output).
- `scripts/run-pulse.sh` passes `--json-out "${state_root}/latest-pulse.json"`, propagates `exit 3` directly, and performs simple size-based rotation on the log file when configured or present.

## Acceptance Criteria
- Real `jj` E2E test with a deleted bookmark produces empty targets (never `<error:` strings) and zero `missing_object` warnings.
- Unit tests cover `_parse_bookmark()` rejecting `<error:` strings, `_snapshot_warnings()` surfacing `working_copy.refresh.state == "failed"` without flipping `outcome` to `partial`, `render_summary()` rendering warning details, `--json-out`, and `run-pulse.sh` propagating `exit 3` + log rotation.
- `./scripts/check` passes (ruff format, ruff lint, pytest at 100% statement and branch coverage, `uv build`).

## Decisions
- Failed `working_copy.refresh` with successful `--ignore-working-copy` fallback is surfaced in `_snapshot_warnings()` as a warning, without flipping `outcome.state` to `partial` (`exit 3`), consistent with `docs/contracts/history-snapshot-v2.md`.
- `scripts/run-pulse.sh` propagates `exit 3` directly so `launchctl list` surfaces partial pulses in one call, paired with eliminating spurious `exit 3` triggers.

## Evidence
- `./scripts/check` passed (`45 files already formatted`, `ruff check` clean, `416 passed`, `100.00%` statement and branch coverage across `3716` statements and `1296` branches, `uv build` succeeded).
- Real `jj` adapter and E2E tests verified deleted bookmarks produce empty targets (no `<Error: No value set to Option<Commit>>`) and clean `exit 0` pulses with `--json-out`.
