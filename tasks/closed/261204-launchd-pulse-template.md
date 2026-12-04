Filed as: 261204-launchd-pulse-template
FKA:
AKA:
Legacy index:

keywords: launchd, schedule, pulse, host-ops

Parent:
Depends on:
Blocks:
Blocked by:
Related: 260802-recurring-movement-pulse

# Provide standalone launchd pulse template and installer

Give `vcs-tree` a standalone, host-portable `launchd` template, runner, and installer for nightly history pulsing so it can run independently of any coordinator or agent harness.

## Current Reality
`vcs-tree` owns pulse semantics (`vcs-tree history pulse`), while scheduling has been handled ad hoc by interactive/agent sessions. There is no versioned `launchd` template, runner wrapper, or installer in `Projects/vcs-tree`.

## Desired Reality
`Projects/vcs-tree` contains a standalone `launchd` plist template, a runner script, and an idempotent installer (`--dry-run` and `--uninstall` supported) that renders a host/user-scoped label (`local.<hostname>.<user>.vcs-tree.pulse`) into `~/Library/LaunchAgents/` when explicitly approved.

## Gap Analysis
- No `launchd/` template exists in `Projects/vcs-tree`.
- No runner wrapper handles nightly invocation and exit code `3` (partial/warning pulse) logging cleanly.
- No idempotent `install-launchd.sh` renders `<hostname>`/`<user>`, validates with `plutil -lint`, and supports `--dry-run` / `--uninstall`.

## Known Facts / Assumptions / Unknowns
- **Fact:** `vcs-tree history pulse /Users/tim/Documents --state-root /Users/tim/.local/state/vcs-tree --format summary` exits with code `3` when warnings/partial status are present.
- **Fact:** `~/Library/LaunchAgents/` runs in the per-user GUI domain (`gui/<uid>`).
- **Assumption:** Rendering `local.<hostname>.<user>.vcs-tree.pulse` (e.g. `local.darkengram.tim.vcs-tree.pulse` via `scutil --get LocalHostName` and `$USER`) keeps the repo portable while scoping installed plists clearly.

## Investigations
- Check `Projects/vcs-tree/scripts/` conventions before placing the runner and installer.

## Models / Forecasts / Risks
- Running `launchctl bootstrap` during tests or unapproved agent runs would mutate host state; `--dry-run` and explicit user-approval gating prevent unintended side effects.

## Transformations
- Add `launchd/local.vcs-tree.pulse.plist.tmpl` (`StartCalendarInterval` `23:00`, `WorkingDirectory` `/Users/tim/Documents`, `PATH` including `/Users/tim/.local/bin`, logs to `~/Library/Logs/vcs-tree-pulse.log`).
- Add `scripts/run-pulse.sh` invoking `vcs-tree history pulse /Users/tim/Documents --state-root /Users/tim/.local/state/vcs-tree --format summary` with timestamped logging and explicit exit-code `3` handling.
- Add `scripts/install-launchd.sh` supporting `--dry-run`, `--uninstall`, `plutil -lint`, and idempotent `launchctl bootout` / `bootstrap gui/$(id -u)`.
- Add tests covering template rendering, label generation, and runner exit-code handling.

## Evidence
- `scripts/install-launchd.sh --dry-run` rendered `local.darkengram.tim.vcs-tree.pulse` and passed `plutil -lint`.
- `uv run ruff format --check src/vcs_tree tests`, `uv run ruff check src/vcs_tree tests`, and `uv run pytest -q` passed (405 passed, 100.00% statement and branch coverage) without touching `~/Library/LaunchAgents/` or live `launchd`.
- `uv build` could not run in the offline sandbox (`hatchling>=1.27` not cached locally).

## Decisions
- `vcs-tree` owns its own `launchd` template rather than deferring to `agent-boundaries`, so it can stand alone or be coordinated/superseded later.
- `scripts/run-pulse.sh` treats exit code `3` (partial/warning pulse) as a logged warning and exits `0` so `launchd` does not mark warning pulses as failed runs, while propagating all other non-zero exit codes.

## Open Fronts
- Live `launchctl bootstrap` installation awaits explicit human approval after implementation.

## Next Actions
- Run `./scripts/install-launchd.sh` when ready to install and bootstrap `local.darkengram.tim.vcs-tree.pulse` on the host.
