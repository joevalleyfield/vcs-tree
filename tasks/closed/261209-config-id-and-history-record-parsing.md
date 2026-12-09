Filed as: 261209-config-id-and-history-record-parsing
FKA:
AKA:
Legacy index:

keywords: jj, git, workspace-family, config-id, history, parse-error

Parent:
Depends on:
Blocks:
Blocked by:
Related: 261204-launchd-pulse-template

# Handle absent jj config-id and embedded-newline history records

Fix two `vcs-tree` collection bugs surfaced by the generation 36 nightly pulse (`exit 3`, 60 repositories with stage errors):
1. Missing `.jj/repo/config-id` files in untouched/older Jujutsu repositories currently raise `identity_unavailable` (`CollectionState.ERROR`).
2. Multi-line/CR-containing commit subjects in `jj log` and `git log` break `\n`-delimited record splitting and emit `parse_error`.

## Current Reality
- `JjAdapter._workspace_family()` treats any `FileNotFoundError` when reading `(target / "config-id")` as `CollectionState.ERROR` (`identity_unavailable`), even when `.jj/repo` is a valid directory and Jujutsu (`0.48.0`) simply has not lazily created `config-id` yet.
- `JjAdapter._history()` and `GitAdapter._history()` terminate records with `\n` and split output with `splitlines()`, causing commits whose `description.first_line()` / `%s` contains embedded `\n` or `\r` (e.g. `Archive/Code/zed` commit `1a7958e6191696e7fdd8aaddce6e4739aef504e8`) to split mid-record.

## Desired Reality
- When `.jj/repo` (or its resolved pointer target) is a valid directory and `config-id` is absent, `_workspace_family()` returns `family_id: None` with `CollectionState.COMPLETE` (while still returning `ERROR` if `.jj/repo` is missing or `config-id` exists but is empty/unreadable).
- `JjAdapter._history()` and `GitAdapter._history()` use `\x1e` (ASCII Record Separator) to delimit records (falling back to `splitlines()` when `\x1e` is absent) and normalize parsed `summary` to its first line.

## Gap Analysis
- `src/vcs_tree/jj_adapter.py`: `_workspace_family()`, `_history()`, and `_parse_history()`.
- `src/vcs_tree/git_adapter.py`: `_history()` and `_parse_commit()`.
- `tests/test_jj_adapter.py` and `tests/test_git_adapter.py`: unit test coverage at 100% statement and branch coverage.

## Known Facts / Assumptions / Unknowns
- **Fact:** In `jj 0.48.0`, `.jj/repo/config-id` is created lazily when per-repo config is written; 49 `.jj/repo` stores (55 workspace entries) lacked it in generation 36.
- **Fact:** `Archive/Code/zed` produced 1 `git.history` and 38 `jj.history` `parse_error`s under `\n` splitting, and parses cleanly with `\x1e`.

## Investigations
- Reproduced `zed` `jj` parse errors on commit `1a7958e6191696e7fdd8aaddce6e4739aef504e8` and verified `\x1e` record separation.

## Models / Forecasts / Risks
- Existing unit tests mock `jj log` / `git log` outputs with `\n`-terminated lines; keeping a `splitlines()` fallback when `\x1e` is absent preserves compatibility without weakening real `\x1e` parsing.

## Transformations
- Update `JjAdapter._workspace_family()` to distinguish missing/invalid `.jj/repo` from absent `config-id`.
- Update `JjAdapter._history()` / `_parse_history()` and `GitAdapter._history()` / `_parse_commit()` to use `\x1e` record separators and first-line summary normalization.
- Add regression tests in `tests/test_jj_adapter.py` and `tests/test_git_adapter.py`.

## Evidence
- `./scripts/check` passed (`45 files already formatted`, `ruff check` clean, `407 passed`, `100.00%` statement and branch coverage across `3649` statements and `1268` branches, `uv build` succeeded).
- Verified `JjAdapter("/Users/tim/Documents/Archive/Code/zed").collect()` (`complete` across all stages, `47208` history records) and `GitAdapter("/Users/tim/Documents/Archive/Code/zed").collect()` (`complete`, `47206` history records).
- Verified `JjAdapter("/Users/tim/Documents/Projects/provenance-trailers").collect()` (`workspace_family` `complete` with `family_id: None`).

## Decisions
- Absent `config-id` in an existing `.jj/repo` directory is a normal `COMPLETE` observation with `family_id: None`, not an error.

## Open Fronts
- None.

## Next Actions
- Implement fixes, add tests, run `scripts/check`, and close task.
