#!/bin/bash
# Shared script discovery and guest execution. Source only from guarded
# callers. The wrappers own phase eligibility, health policy and recovery.

# 0: at least one hook; 1: no hooks; 2: discovery failed.
forge_lxc_has_hooks() {
  local directory="$1" found
  [[ -d "$directory" ]] || return 1
  found="$(find "$directory" -maxdepth 1 -type f -name '*.sh' -printf x -quit)" || return 2
  [[ -n "$found" ]]
}

# Enumerate regular scripts in bytewise filename order into the caller's
# scripts array. Preserve the historical health policy (no hidden names,
# follow only a symlink used as the starting directory).
forge_lxc_list_scripts() {
  local directory="$1" kind="$2" list_file rc=0
  local -a find_options=() filters=()
  scripts=()
  case "$kind" in
    hook) ;;
    health) find_options=(-H); filters=(! -name '.*') ;;
    *) return 2 ;;
  esac
  list_file="$(mktemp)" || return 2
  if (set -o pipefail; find "${find_options[@]}" "$directory" -maxdepth 1 -type f -name '*.sh' "${filters[@]}" -print0 | LC_ALL=C sort -z) > "$list_file"; then
    mapfile -d '' -t scripts < "$list_file" || rc=2
  else
    rc=2
  fi
  rm -f -- "$list_file" || return 2
  return "$rc"
}

# Preserve each public stage's event names and exact guest failure status.
forge_lxc_run_script() {
  local vmid="$1" script="$2" kind="$3" phase="${4:-}" rc
  local name="${script##*/}" event label
  local -a fields=("vmid=$vmid")
  case "$kind" in
    hook) event=hook; label=hook; fields+=("phase=$phase") ;;
    health) event=functional_health_script; label="functional health script" ;;
    *) return 2 ;;
  esac
  fields+=("script=$name")
  printf '%s=start' "$event"
  printf ' %s' "${fields[@]}"
  printf '\n'
  pct exec "$vmid" -- bash -s -- < "$script" 200>&-
  rc=$?
  if (( rc != 0 )); then
    printf 'ERROR: %s failed for LXC %s: %s (exit code: %s)\n' "$label" "$vmid" "$name" "$rc" >&2
    return "$rc"
  fi
  printf '%s=success' "$event"
  printf ' %s' "${fields[@]}"
  printf '\n'
}
