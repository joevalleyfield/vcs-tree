Filed as: 261226-bounded-ledger-storage-and-rolloff
FKA:
AKA:
Legacy index:

keywords: ledger, storage, retention, prune, migrate, gzip, performance

Parent:
Depends on:
Blocks:
Blocked by:
Related: 261226-jj-bookmarks-and-pulse-observability

# Split monolithic snapshots.json into bounded per-snapshot storage with archive rolloff and pruning

Eliminate gigabyte-scale I/O stalls on `history inspect`, `history list`, and nightly `history pulse` by splitting `snapshots.json` into a lightweight metadata index plus per-snapshot gzipped manifests, making `HistoryLedger.open()` lazy, eliminating redundant multi-pass reads and double JSON serialization, and adding explicit `migrate` and `prune` (cold `archive/` rolloff + `objects.json` mark-and-sweep) wired into `run-pulse.sh`.

## Current Reality
- `snapshots.json` has grown to 1.29 GB across 55 generations (~30 MB/night), and `objects.json` is 217 MB (347,138 objects).
- `HistoryLedger.open()` eagerly reads and SHA-256-checksums all four files (`repositories.json`, `objects.json`, `generations.json`, `snapshots.json`) on every command, including `history inspect` and `history list`.
- `_atomic_write()` serializes the entire JSON payload twice (once for `_checksum()`, once for `_json_bytes()`), and a single `history pulse` reads `snapshots.json` 3x and `objects.json` 5x before rewriting both whole files.
- `manifest.json` hardcodes `"retention": "indefinite"` with no rolloff or object garbage collection.

## Desired Reality
- Split snapshot layout: `snapshots.json` holds lightweight metadata entries (`snapshot_id`, `generation`, `captured_at`, `root`, `outcome`, `store_id`, `manifest_file`) while each full manifest lives in `snapshots/<snapshot_id>.json.gz` (checksummed JSON inside gzip). Legacy inline `manifest` entries remain readable for backwards compatibility.
- `HistoryLedger.open()` validates `manifest.json` immediately and checks/loads `objects.json` and snapshot manifests lazily on demand (with optional eager verification where needed), while in-process caching avoids redundant `objects.json` reloads during a single command.
- `_atomic_write()` encodes `value` to canonical JSON bytes once and reuses those bytes for both SHA-256 checksumming and writing.
- `vcs-tree history migrate` safely converts a legacy monolithic `snapshots.json` into the split per-snapshot `.json.gz` layout, keeping a timestamped backup (`snapshots.json.bak`) until manually removed.
- `vcs-tree history prune [--retain N]` (default 30 generations) rolls off snapshots beyond the hot window into `archive/` (outside the active index) and mark-and-sweeps `objects.json` to retain only objects referenced by active hot snapshots.
- `scripts/run-pulse.sh` runs `vcs-tree history prune` after a successful/partial pulse so the hot working set stays bounded automatically.

## Acceptance Criteria
- `history inspect` and `history list` do not read `objects.json` or per-snapshot manifest payloads.
- `history pulse` loads only the selected predecessor snapshot (not all 30+ retained snapshots) and avoids redundant `objects.json` disk reloads.
- `history migrate` converts a legacy inline `snapshots.json` store losslessly into split `.json.gz` storage with backup preservation and full checksum verification.
- `history prune --retain N` moves older snapshots to `archive/`, preserves the N most recent hot snapshots, and sweeps unreferenced entries from `objects.json`.
- `./scripts/check` passes (ruff format, ruff lint, pytest at 100% statement and branch coverage, `uv build`).
- Live `/Users/tim/.local/state/vcs-tree` migrated safely with backup, `uv tool` reinstalled, and `history inspect`/`history list` verified fast and healthy.

## Evidence
- `./scripts/check` passed (`45 files already formatted`, `ruff check` clean, `425 passed`, `100.00%` statement and branch coverage across `3947` statements and `1418` branches, `uv build` succeeded).
- Verified split per-snapshot `.json.gz` storage, lazy `HistoryLedger.open(verify_components=False)`, single-pass `_encode_checked()` serialization, in-process `objects.json` cache, `history migrate` with `snapshots.json.bak`, and `history prune` (cold `archive/` rolloff + transitive `objects.json` mark-and-sweep).
