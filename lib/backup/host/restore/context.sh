#!/bin/bash
# Standalone recovery lock and workspace cleanup; sourced by restore.sh.

cleanup_restore_state() {
  [[ -z "$workspace" ]] || rm -rf -- "$workspace"
  if [[ "$standalone_lock" == true && -n "$lock_file" ]]; then
    : > "$lock_file" 2>/dev/null || true
  fi
}

restore_acquire_context() {
# This is the only lib/ entry point intentionally allowed to run outside the
# public Forge CLI. It still participates in the same global lock so host
# recovery can never overlap another Forge execution.
if [[ "${FORGE_CONTEXT:-}" == active && -r "${FORGE_RUNTIME_GUARD:-}" ]]; then
  bash "$FORGE_RUNTIME_GUARD" || exit 1
else
  lock_file="/run/lock/proxmox-forge.lock"
  lock_fd=200

  command -v flock >/dev/null 2>&1 || {
    printf 'ERROR: flock is required for Forge runtime locking\n' >&2
    exit 1
  }
  [[ -r "$runtime_guard" ]] || {
    printf 'ERROR: Forge runtime guard is not readable: %s\n' "$runtime_guard" >&2
    exit 1
  }
  [[ -d /run/lock && -w /run/lock ]] || {
    printf 'ERROR: Forge lock directory is not writable: /run/lock\n' >&2
    exit 1
  }

  exec 200<>"$lock_file" || {
    printf 'ERROR: could not open Forge run lock: %s\n' "$lock_file" >&2
    exit 1
  }

  if ! flock -n "$lock_fd"; then
    holder="$(awk -F '\t' '
      $1 == "meta" && ($2 == "pid" || $2 == "run_id" || $2 == "command") {
        if (length(out)) out = out " ";
        out = out $2 "=" $3;
      }
      END { print out }
    ' "$lock_file" 2>/dev/null)"
    if [[ -z "$holder" ]]; then
      holder="$(head -n 1 "$lock_file" 2>/dev/null)"
    fi
    if [[ -n "$holder" ]]; then
      printf 'ERROR: another Forge execution is already running (%s)\n' "$holder" >&2
    else
      printf 'ERROR: another Forge execution is already running\n' >&2
    fi
    exit 1
  fi
  standalone_lock=true

  run_id="$(date '+%Y%m%dT%H%M%S')-$$" || {
    printf 'ERROR: could not create Forge restore run identifier\n' >&2
    exit 1
  }
  printf 'meta\tpid\t%s\nmeta\trun_id\t%s\nmeta\tcommand\t%s\n' \
    "$$" "$run_id" "host-restore" > "$lock_file" || {
    printf 'ERROR: could not record Forge restore lock metadata\n' >&2
    exit 1
  }

  export FORGE_CONTEXT=active
  export FORGE_RUN_ID="$run_id"
  export FORGE_LOCK_FILE="$lock_file"
  export FORGE_LOCK_FD="$lock_fd"
  export FORGE_RUNTIME_GUARD="$runtime_guard"
fi
}
