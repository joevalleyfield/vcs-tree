#!/usr/bin/env bash
set -euo pipefail

# Idempotent launchd installer for vcs-tree nightly pulse.
# Usage: scripts/install-launchd.sh [--dry-run] [--uninstall]

dry_run=0
uninstall=0

while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run)
      dry_run=1
      shift
      ;;
    --uninstall)
      uninstall=1
      shift
      ;;
    --help|-h)
      echo "Usage: $0 [--dry-run] [--uninstall]"
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 2
      ;;
  esac
done

if [ "$dry_run" -eq 1 ] && [ "$uninstall" -eq 1 ]; then
  echo "Cannot combine --dry-run and --uninstall" >&2
  exit 2
fi

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
template_path="${repo_root}/launchd/local.vcs-tree.pulse.plist.tmpl"
runner_path="${repo_root}/scripts/run-pulse.sh"

sanitize_label_part() {
  printf '%s' "$1" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9._-]+/-/g; s/^-+//; s/-+$//'
}

raw_host="${LAUNCHD_HOSTNAME:-$(scutil --get LocalHostName 2>/dev/null || hostname -s)}"
raw_user="${LAUNCHD_USER:-${USER:-$(id -un)}}"
host_part="$(sanitize_label_part "$raw_host")"
user_part="$(sanitize_label_part "$raw_user")"

label="local.${host_part}.${user_part}.vcs-tree.pulse"
agents_dir="${LAUNCHD_AGENTS_DIR:-${HOME}/Library/LaunchAgents}"
logs_dir="${LAUNCHD_LOGS_DIR:-${HOME}/Library/Logs}"
plist_path="${agents_dir}/${label}.plist"
working_dir="${VCS_TREE_ROOT:-${HOME}/Documents}"
log_path="${logs_dir}/vcs-tree-pulse.log"

if [ "$uninstall" -eq 1 ]; then
  uid="$(id -u)"
  launchctl bootout "gui/${uid}/${label}" 2>/dev/null || true
  rm -f "$plist_path"
  echo "Uninstalled ${label} (${plist_path})"
  exit 0
fi

if [ ! -f "$template_path" ]; then
  echo "Missing template: ${template_path}" >&2
  exit 1
fi

if [ ! -x "$runner_path" ]; then
  echo "Runner script is missing or not executable: ${runner_path}" >&2
  exit 1
fi

escape_sed() {
  printf '%s' "$1" | sed -e 's/[\/&]/\\&/g'
}

rendered_tmp="$(mktemp "${TMPDIR:-/tmp}/vcs-tree-plist.XXXXXX")"
trap 'rm -f "$rendered_tmp"' EXIT

sed \
  -e "s/__LABEL__/$(escape_sed "$label")/g" \
  -e "s/__RUNNER_PATH__/$(escape_sed "$runner_path")/g" \
  -e "s/__WORKING_DIR__/$(escape_sed "$working_dir")/g" \
  -e "s/__HOME__/$(escape_sed "$HOME")/g" \
  -e "s/__LOG_PATH__/$(escape_sed "$log_path")/g" \
  "$template_path" > "$rendered_tmp"

plutil -lint "$rendered_tmp" >/dev/null

if [ "$dry_run" -eq 1 ]; then
  echo "# Label: ${label}"
  echo "# Target: ${plist_path}"
  cat "$rendered_tmp"
  exit 0
fi

mkdir -p "$agents_dir" "$logs_dir"
cp "$rendered_tmp" "$plist_path"
chmod 644 "$plist_path"

uid="$(id -u)"
launchctl bootout "gui/${uid}/${label}" 2>/dev/null || true
launchctl bootstrap "gui/${uid}" "$plist_path"
echo "Installed and bootstrapped ${label} at ${plist_path}"
