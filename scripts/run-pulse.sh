#!/usr/bin/env bash
set -euo pipefail

# Nightly runner for `vcs-tree history pulse`.
# Handles exit code 3 (partial/warning pulse) explicitly with timestamped logging.

vcs_tree_bin="${VCS_TREE_BIN:-vcs-tree}"
target_root="${VCS_TREE_ROOT:-${HOME}/Documents}"
state_root="${VCS_TREE_STATE_ROOT:-${HOME}/.local/state/vcs-tree}"

timestamp() {
  date -u '+%Y-%m-%dT%H:%M:%SZ'
}

echo "[$(timestamp)] Starting vcs-tree history pulse: root=${target_root} state_root=${state_root}"

set +e
"$vcs_tree_bin" history pulse "$target_root" --state-root "$state_root" --format summary
rc=$?
set -e

case "$rc" in
  0)
    echo "[$(timestamp)] Completed vcs-tree history pulse (exit 0)"
    exit 0
    ;;
  3)
    echo "[$(timestamp)] Completed vcs-tree history pulse with warnings/partial status (exit 3)"
    exit 0
    ;;
  *)
    echo "[$(timestamp)] Failed vcs-tree history pulse (exit ${rc})" >&2
    exit "$rc"
    ;;
esac
