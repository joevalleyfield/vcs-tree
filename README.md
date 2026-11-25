# vcs-tree

`vcs-tree` inventories Git and Jujutsu repositories below a directory and
renders their working-copy state in one compact tree. It provides durable
history workflows for tracking movement, comparing snapshots, and
evaluating factual predicates over repository state.

## Installation

The tool is available as a `uv`-managed package. Install it globally to
make the `vcs-tree` command available in your PATH:

```bash
uv tool install vcs-tree
```

Or run it directly from a source checkout without installing:

```bash
uv run vcs-tree ~/Documents
```

## Capabilities

`vcs-tree` offers two primary surfaces:

1.  **Scanner:** Discovers Git, jj, colocated, nested, and linked-workspace
    repositories and renders their current working-copy state.
2.  **History:** Persists versioned observations (snapshots), compares them
    (deltas), and evaluates mechanical predicates over temporal facts.

### Scanner

Scan a directory and render the current working-copy state:

```bash
vcs-tree [PATH] [--flat] [--text-symbols]
```

- `--flat`: Omit directory grouping.
- `--text-symbols`: Use ASCII markers for repo types (jj, git) instead of unicode.

The scanner writes a disposable renderer cache under
`$XDG_CACHE_HOME/vcs-tree` or `~/.cache/vcs-tree`. This cache is
machine-local and does not affect repository history.

### History Workflows

The history commands operate on a machine-local authoritative ledger.
Initialize the state root once before collecting snapshots:

```bash
vcs-tree history init --state-root PATH
```

| Command | Purpose |
| --- | --- |
| `history snapshot [PATH]` | Discover repositories and persist one observation |
| `history list` | List retained snapshots without scanning repositories |
| `history delta --from ID --to ID` | Compare two retained observations |
| `history pulse [PATH]` | Capture a new observation and report movement since a baseline |
| `history query [PATH]` | Evaluate factual temporal predicates |
| `history candidates [PATH]` | Project current working-copy evidence for review consumers |

All history commands accept `--state-root PATH` to select the ledger
location. `history delta` supports `--format json`, `--all`, and
`--events-only` for different output modes. `history query` supports
`--where JSON` or `--where-file PATH` for predicate definitions.

See `vcs-tree history --help` for detailed options and exit codes.

### Importable API

The `vcs_tree` package exposes the same observation models and
deterministic projections for programmatic consumers:

- `SnapshotCollector`, `HistoryLedger`, `HistoryDeltaCalculator` for
  collection and comparison.
- `PredicateEvaluator`, `HistoryQuery` for mechanical evidence evaluation.
- `PulseOrchestrator`, `project_current_workspaces` for movement evidence.

These APIs provide facts and evidence; callers decide review priority,
project health, and follow-up actions.

## Semantic States

Commit recency has three meaningful states that are preserved distinctly
in data and rendering:

- A real date means a repository has a real committed parent.
- jj's `00000000` null root means the repository is initialized but has no
  real commit yet.
- An explicit error means repository state could not be read.

## Development

The project supports Python 3.9 and newer. Use `uv` to manage the
environment:

```bash
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv build
```

Before committing code, run the repository-local quality gate:

```bash
scripts/check
```

This runs formatting, linting, the full 100% statement-and-branch coverage
suite, and the package build.

## Project Surfaces

- `AGENTS.md` — local operating rules
- `tasks/WORKBOARD.md` — current operational index
- `docs/contracts/` — normative format and boundary documents
- `docs/recurring-pulse.md` — host adapter patterns for recurring workflows
