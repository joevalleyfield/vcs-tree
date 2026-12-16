Filed as: 261216-blocking-scan-and-shallow-boundary-category
FKA:
AKA:
Legacy index:

keywords: cli, scanner, blocking, pulse, shallow, boundary, warnings

Parent:
Depends on:
Blocks:
Blocked by:
Related: 261209-config-id-and-history-record-parsing, 261204-launchd-pulse-template

# Add blocking scan mode and informational shallow-boundary category

Add a foreground `--blocking` option to `vcs-tree` so callers can wait for all repository status checks to finish without partial stall output or early background-deadline cancellation, and separate benign shallow-clone `history_boundary` records from exceptional pulse warnings.

## Current Reality
- `vcs-tree` (`src/vcs_tree/scanner.py`) always prints a partial `(listening @ ...)` display after `stall_threshold` (2.0s) and cancels remaining futures at `BACKGROUND_WAIT`.
- `PulseOrchestrator` (`src/vcs_tree/pulse.py`) places `history_boundary.state == "shallow"` records into `warnings` without an informational category, so healthy shallow vendor/reference clones (`vader.vim`, `third_party/panache`, `hermes-agent`) inflate `persistent_warnings` in `render_summary` even on an `exit 0` (`complete`) pulse.

## Desired Reality
- `vcs-tree --blocking` waits until all discovered repository futures complete, skipping the partial stall display and `BACKGROUND_WAIT` cancellation, then writes the cache and prints one complete `(done @ ...)` tree.
- `_snapshot_warnings()` marks `kind == "boundary"` with `stage == "shallow"` as `"category": "informational"` (while non-shallow boundaries remain `"category": "warning"`).
- `_summary()` excludes `"informational"` records from `new_warnings`/`persistent_warnings`/`recovered_warnings` and counts active shallow boundaries in `informational_boundaries`, rendered in `render_summary()` as `boundaries: <N> shallow` when non-zero.

## Gap Analysis
- `src/vcs_tree/cli.py`: add `--blocking` flag and pass `blocking=args.blocking` to `vcs_tree()`.
- `src/vcs_tree/scanner.py`: add `blocking=False` parameter to `vcs_tree()`.
- `src/vcs_tree/pulse.py`: tag shallow boundary warnings with `"category": "informational"` and exclude them from warning counts in `_summary()`.
- `src/vcs_tree/pulse_render.py`: render `boundaries: <N> shallow` when `informational_boundaries > 0`.
- `tests/test_cli.py`, `tests/test_scanner.py`, `tests/test_pulse.py`, `tests/test_pulse_render.py`: unit coverage at 100% statement and branch coverage.

## Known Facts / Assumptions / Unknowns
- **Fact:** In generation 44 of `/Users/tim/Documents`, `delta.outcome` was `partial` (`exit 3`) due to two deleted archived repos (`Archive/Code/Tools/codex-apply/.scratch/codex` and `Archive/Code/toas-trajectory-labels`), while three healthy shallow clones (`vader.vim`, `third_party/panache`, `hermes-agent`) emitted persistent `boundary`/`shallow` warnings.

## Decisions
- Shallow-clone boundaries remain recorded in `warnings` with `"category": "informational"` for audit/JSON compatibility, while being excluded from `new_warnings`/`persistent_warnings`/`recovered_warnings` and summarized separately as `informational_boundaries`.
- `--blocking` keeps per-repository `REPO_TIMEOUT` safety while disabling the 2.0s partial stall print and `BACKGROUND_WAIT` cutoff.

## Evidence
- `./scripts/check` passed (`45 files already formatted`, `ruff check` clean, `410 passed`, `100.00%` statement and branch coverage across `3655` statements and `1270` branches, `uv build` succeeded).
- Also fixed a loop-exit race in `scanner.vcs_tree()` (`len(results) == len(futures_list)` instead of `all(future.done() ...)`) caught by `test_vcs_tree_blocking_waits_past_stall_and_deadline`.
- Live `uv run vcs-tree history pulse /Users/tim/Documents --state-root /Users/tim/.local/state/vcs-tree --format summary` (gen `44 -> 45`) exited `0` (`complete`) with `warnings: 0 new, 0 persistent, 4 recovered` and `boundaries: 3 shallow`.
