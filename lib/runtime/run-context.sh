#!/bin/bash
# Global lock, authenticated handoff, private run cache and runtime state lifecycle.
# Internal sourced library; functions run in the owning Forge shell.

acquire_run_lock() {
  [[ -r "$RUNTIME_GUARD_SCRIPT" ]] || {
    printf 'ERROR: Forge runtime guard is not readable: %s\n' "$RUNTIME_GUARD_SCRIPT" >&2
    exit 1
  }
  command -v flock >/dev/null 2>&1 || {
    printf 'ERROR: flock is required for Forge runtime locking\n' >&2
    exit 1
  }
  [[ -d /run/lock && -w /run/lock ]] || {
    printf 'ERROR: Forge lock directory is not writable: /run/lock\n' >&2
    exit 1
  }

  # A self-update followed by re-exec must retain the SAME locked descriptor:
  # reopening FD 200 would briefly release the lock between Forge revisions.
  if [[ "${FORGE_SELF_UPDATE_REEXEC:-}" == 1 ]]; then
    unset FORGE_SELF_UPDATE_REEXEC
    [[ -e "/proc/$BASHPID/fd/$LOCK_FD" ]] || {
      printf 'ERROR: inherited Forge lock is unavailable\n' >&2
      exit 1
    }
    inherited_lock="$(readlink "/proc/$BASHPID/fd/$LOCK_FD")" || exit 1
    [[ "$inherited_lock" == "$LOCK_FILE" ]] || {
      printf 'ERROR: inherited Forge lock is not the expected lock file\n' >&2
      exit 1
    }
  else
    exec 200<>"$LOCK_FILE" || {
      printf 'ERROR: could not open Forge run lock: %s\n' "$LOCK_FILE" >&2
      exit 1
    }
  fi

  # The tmux worker is created while its short-lived CLI parent holds the lock.
  # Give that specific worker time to acquire the same lock after handoff.
  if [[ "${FORGE_PERSISTENT_INNER:-}" == 1 ]]; then
    flock -w 15 "$LOCK_FD"
  else
    flock -n "$LOCK_FD"
  fi
  if (( $? != 0 )); then
    holder="$(awk -F '\t' '
      $1 == "meta" && ($2 == "pid" || $2 == "run_id" || $2 == "command") {
        if (length(out)) out = out " ";
        out = out $2 "=" $3;
      }
      END { print out }
    ' "$LOCK_FILE" 2>/dev/null)"
    if [[ -z "$holder" ]]; then
      holder="$(head -n 1 "$LOCK_FILE" 2>/dev/null)"
    fi
    if [[ -n "$holder" ]]; then
      printf 'ERROR: another Forge execution is already running (%s)\n' "$holder" >&2
    else
      printf 'ERROR: another Forge execution is already running\n' >&2
    fi
    exit 1
  fi
}

read_runtime_handoff() {
  # A persistent LXC worker consumes the previous launcher's plan exactly once.
  # Read it under the newly acquired lock, before replacing run metadata.
  handoff_config="" handoff_plan="" handoff_valid=false
  handoff_cache_id="" run_cache_dir=""
  if [[ "${FORGE_PERSISTENT_INNER:-}" == 1 && -n "${FORGE_RESOURCE_HANDOFF:-}" ]]; then
    if grep -Fq "/system.slice/$FORGE_PERSISTENT_UNIT" "/proc/$BASHPID/cgroup" &&
       grep -Fxq $'meta\trun_id\t'"$FORGE_RESOURCE_HANDOFF" "$LOCK_FILE" &&
       grep -Fxq $'meta\tcommand\t'"$*" "$LOCK_FILE" &&
       grep -Fxq $'meta\tresource_plan_complete\ttrue' "$LOCK_FILE"; then
      handoff_config="$(grep '^config' "$LOCK_FILE")"
      handoff_plan="$(awk -F '\t' '$1=="plan" || ($1=="meta" && $2=="resource_plan_complete")' "$LOCK_FILE")"
      handoff_valid=true
      handoff_cache_id="$FORGE_RESOURCE_HANDOFF"
    fi
  fi
  unset FORGE_RESOURCE_HANDOFF
}

# The CLI alone owns the disposable definition cache. Keep the previous run's
# directory only for an authenticated, single-use resource-plan handoff.
prepare_definition_cache() {
  local needed=false cache_id entry
  case "${1:-}:${2:-}" in
    lxc:update|update:all|update:scheduled|lxc:check|check:all) needed=true ;;
  esac
  [[ "$needed" == true || -e "$RUN_CACHE_ROOT" || -L "$RUN_CACHE_ROOT" ]] || return 0
  [[ ! -L "$RUN_CACHE_ROOT" ]] || fail "unsafe Forge runtime cache directory"
  if [[ ! -e "$RUN_CACHE_ROOT" ]]; then
    [[ -z "$handoff_cache_id" ]] || fail "missing persistent definition cache"
    (umask 077; mkdir -m 0700 -- "$RUN_CACHE_ROOT") || fail "cannot create Forge runtime cache"
  fi
  [[ -d "$RUN_CACHE_ROOT" && "$(stat -c '%u:%a' -- "$RUN_CACHE_ROOT")" == "$EUID:700" ]] ||
    fail "Forge runtime cache is not a private, owned directory"
  cache_id="${handoff_cache_id:-$run_id}"
  [[ "$cache_id" =~ ^[0-9]{8}T[0-9]{6}-[1-9][0-9]*$ ]] || fail "invalid runtime cache identifier"

  # The global lock excludes other runs. Remove abandoned run directories,
  # never follow symlinks or delete files outside the dedicated root.
  for entry in "$RUN_CACHE_ROOT"/*; do
    [[ "${entry##*/}" =~ ^[0-9]{8}T[0-9]{6}-[1-9][0-9]*$ ]] || continue
    [[ "${entry##*/}" != "$cache_id" ]] || continue
    [[ -d "$entry" && ! -L "$entry" && "$(stat -c '%u:%a' -- "$entry")" == "$EUID:700" ]] ||
      fail "unsafe abandoned Forge cache directory"
    rm -rf -- "$entry" || fail "cannot remove abandoned Forge cache"
  done
  [[ "$needed" == true ]] || return 0
  entry="$RUN_CACHE_ROOT/$cache_id"
  if [[ -z "$handoff_cache_id" ]]; then
    (umask 077; mkdir -m 0700 -- "$entry" && mkdir -m 0700 -- "$entry/community-scripts") ||
      fail "cannot create private definition cache for this run"
  fi
  [[ -d "$entry" && ! -L "$entry" && "$(stat -c '%u:%a' -- "$entry")" == "$EUID:700" &&
     -d "$entry/community-scripts" && ! -L "$entry/community-scripts" &&
     "$(stat -c '%u:%a' -- "$entry/community-scripts")" == "$EUID:700" ]] ||
    fail "missing or unsafe persistent definition cache"
  run_cache_dir="$entry"
  export FORGE_DEFINITION_CACHE="$entry/community-scripts"
}

cleanup_run_state() {
  local exit_code="${1:-$?}"
  finish_run_log "$exit_code"
  if [[ -n "$run_cache_dir" ]]; then
    rm -rf -- "$run_cache_dir" || printf 'WARNING: could not remove Forge definition cache\n' >&2
  fi
  # The parent still owns the run lock while the compact pipeline drains.
  if [[ "${FORGE_UI_UNIFIED:-}" != true ]]; then
    : > "$LOCK_FILE" 2>/dev/null || true
  fi
}

initialize_runtime() {
  read_runtime_handoff "$@"
  trap cleanup_run_state EXIT

  run_id="$(date '+%Y%m%dT%H%M%S')-$$" || {
    printf 'ERROR: could not create Forge run identifier\n' >&2
    exit 1
  }
  command_name="${*:-none}"
  printf 'meta\tpid\t%s\nmeta\trun_id\t%s\nmeta\tcommand\t%s\n' \
    "$$" "$run_id" "$command_name" > "$LOCK_FILE" || {
    printf 'ERROR: could not record Forge run lock metadata\n' >&2
    exit 1
  }

  export FORGE_CONTEXT=active
  export FORGE_RUN_ID="$run_id"
  export FORGE_LOCK_FILE="$LOCK_FILE"
  export FORGE_LOCK_FD="$LOCK_FD"
  export FORGE_RUNTIME_GUARD="$RUNTIME_GUARD_SCRIPT"
  unset FORGE_RUNTIME_CONFIG_READY
  unset FORGE_LXC_ENVIRONMENT_READY
  unset FORGE_LXC_BACKUP_ONLY_VMIDS
  prepare_definition_cache "$@"
}

write_runtime_state() {
  local key
  local -a keys=()

  mapfile -t keys < <(printf '%s\n' "${!CONFIG[@]}" | LC_ALL=C sort)

  {
    printf 'meta\tpid\t%s\n' "$$"
    printf 'meta\trun_id\t%s\n' "$run_id"
    printf 'meta\tcommand\t%s\n' "$command_name"
    for key in "${keys[@]}"; do
      printf 'config\t%s\t%s\n' "$key" "${CONFIG[$key]}"
    done
  } > "$LOCK_FILE" || fail "could not record effective Forge run state"
}
