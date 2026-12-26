#!/usr/bin/env bash
set -euo pipefail

# Nightly runner for `vcs-tree history pulse`.
# Writes latest-pulse.json for single-read inspection, rotates the log when
# oversized, and propagates exit code 3 (partial/warning pulse) directly.

vcs_tree_bin="${VCS_TREE_BIN:-vcs-tree}"
target_root="${VCS_TREE_ROOT:-${HOME}/Documents}"
state_root="${VCS_TREE_STATE_ROOT:-${HOME}/.local/state/vcs-tree}"
json_out="${VCS_TREE_JSON_OUT:-${state_root}/latest-pulse.json}"
log_file="${VCS_TREE_LOG_FILE:-${HOME}/Library/Logs/vcs-tree-pulse.log}"
log_max_bytes="${VCS_TREE_LOG_MAX_BYTES:-5242880}"

timestamp() {
  date -u '+%Y-%m-%dT%H:%M:%SZ'
}

rotate_log_if_needed() {
  if [ -n "$log_file" ] && [ -f "$log_file" ] && [ "$log_max_bytes" -gt 0 ]; then
    size="$(wc -c < "$log_file" | tr -d ' ')"
    if [ "$size" -ge "$log_max_bytes" ]; then
      cp "$log_file" "${log_file}.1"
      : > "$log_file"
    fi
  fi
}

rotate_log_if_needed

echo "[$(timestamp)] Starting vcs-tree history pulse: root=${target_root} state_root=${state_root}"

set +e
"$vcs_tree_bin" history pulse "$target_root" --state-root "$state_root" --format summary --json-out "$json_out"
rc=$?
set -e

case "$rc" in
  0|3)
    set +e
    "$vcs_tree_bin" history prune --state-root "$state_root" >/dev/null
    prune_rc=$?
    set -e
    if [ "$prune_rc" -ne 0 ]; then
      echo "[$(timestamp)] Warning: vcs-tree history prune failed (exit ${prune_rc})" >&2
    fi
    if [ "$rc" -eq 0 ]; then
      echo "[$(timestamp)] Completed vcs-tree history pulse (exit 0)"
      exit 0
    fi
    echo "[$(timestamp)] Completed vcs-tree history pulse with warnings/partial status (exit 3)"
    exit 3
    ;;
  *)
    echo "[$(timestamp)] Failed vcs-tree history pulse (exit ${rc})" >&2
    exit "$rc"
    ;;
esac
