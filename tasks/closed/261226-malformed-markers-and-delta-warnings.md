Filed as: 261226-malformed-markers-and-delta-warnings
FKA:
AKA:
Legacy index:

keywords: discovery, git, markers, delta, warnings, lifecycle

Parent:
Depends on:
Blocks:
Blocked by:
Related: 261226-jj-bookmarks-and-pulse-observability

# Treat empty .git directories as malformed discovery markers and fix comparison_incomplete lifecycle

Avoid minting bogus repository records for interrupted/empty `.git` directories (without `HEAD`), track scan-level discovery errors in `_snapshot_warnings()`, and stop amplifying persistent component failures into permanently "new" `comparison_incomplete` warnings.

## Current Reality
- `_discover()` (`src/vcs_tree/snapshot.py`) treats any directory named `.git` as an eligible Git repository root, even an empty `.git` directory without `HEAD` (e.g., an interrupted `git init`). That assigns a permanent `repo-XXXX` key, fails `git.identity` with a misleading `boundary_error` pointing at a parent repo, and sets `history_boundary: unknown`.
- `_snapshot_warnings()` (`src/vcs_tree/pulse.py`) inspects only `snapshot.repositories`, omitting `snapshot.scan["outcome"]["errors"]`.
- `HistoryDeltaCalculator._compare_repo()` (`src/vcs_tree/delta.py`) emits 3+ `comparison_incomplete` events (`refs`, `workspaces`, `history`) even when `identity` failed in both snapshots, and `classify_warning_lifecycles()` (`src/vcs_tree/pulse_semantics.py`) marks every `comparison_only` warning as `lifecycle: "new"`, inflating `new_warnings` on every subsequent pulse.

## Desired Reality
- `docs/contracts/nested-discovery-v1.md` and `_discover()` treat a `.git` directory missing `HEAD` as a `malformed_marker` discovery error rather than an eligible Git root, while zero-byte `.git`/`.jj` file boundary markers remain silently ignored.
- `_snapshot_warnings()` includes `snapshot.scan["outcome"]["errors"]` under `@scan|discovery|...` so discovery errors participate in `new`/`persistent`/`recovered` lifecycle tracking and summary rendering.
- Persistent incomplete comparisons (`from_state != "complete"` and `to_state != "complete"`) are classified as `persistent` rather than `new`, and repositories whose `identity` failed in both snapshots emit a single `identity` `comparison_incomplete` warning instead of fanning out into `not_requested -> not_requested` child-component warnings.

## Acceptance Criteria
- Real-filesystem tests verify that an empty `.git` directory without `HEAD` emits a `malformed_marker` discovery error without minting a repository record, while a zero-byte `.git` file is silently ignored and valid sibling repositories are preserved.
- Unit tests cover scan-level warning lifecycle (`new`/`persistent`/`recovered`), `identity`-failed delta suppression, and `comparison_incomplete` `persistent` vs `new` classification.
- `./scripts/check` passes (ruff format, ruff lint, pytest at 100% statement and branch coverage, `uv build`).

## Evidence
- `./scripts/check` passed (`45 files already formatted`, `ruff check` clean, `420 passed`, `100.00%` statement and branch coverage across `3729` statements and `1302` branches, `uv build` succeeded).
- Verified empty `.git` directory without `HEAD` emits a `malformed_marker` scan error without creating a repository record, zero-byte `.git` files are silently ignored, scan errors flow through `_snapshot_warnings()` lifecycle, and persistent `identity` / `comparison_incomplete` warnings classify as `persistent` instead of `new`.
