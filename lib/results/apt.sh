#!/bin/bash
# Description: Shared APT result observations, held-package warnings and durable upgrade counts.
# Source only from a guarded Forge update workflow.

FORGE_APT_DIR=""
FORGE_APT_ACTIVE=false
FORGE_APT_COUNT="-"
FORGE_APT_FINISHED=false

source "$(dirname -- "${BASH_SOURCE[0]}")/../package-managers/apt/state.sh" || return 1

forge_apt_begin() {
  local target="$1"
  FORGE_APT_COUNT="-"
  FORGE_APT_DIR="$(mktemp -d)" || {
    FORGE_APT_DIR=""
    return 1
  }
  if ! forge_apt_snapshot_sorted "$target" "$FORGE_APT_DIR/before"; then
    forge_apt_cleanup
    return 1
  fi

}

forge_apt_finalize() {
  local target="$1" value after="${2:-}"
  [[ "$FORGE_APT_FINISHED" != true ]] || return 0
  FORGE_APT_FINISHED=true
  if [[ "$FORGE_APT_ACTIVE" == true && -n "$FORGE_APT_DIR" ]]; then
    # The caller supplies a verified observation only when no intervening
    # stage can have changed packages. Failed/empty observations are not reused.
    if [[ ! -s "$after" ]]; then
      after="$FORGE_APT_DIR/after"
      if ! forge_apt_snapshot_sorted "$target" "$after"; then
        after=""
      fi
    fi
    if [[ -n "$after" ]]; then
      value="$(forge_apt_delta "$FORGE_APT_DIR/before" "$after" "$FORGE_APT_DIR/changed")"
      if [[ "$value" =~ ^[0-9]+$ ]]; then
        FORGE_APT_COUNT="$value"
      fi
    fi
  fi
  forge_apt_cleanup
  # Only the bulk coordinator owns the final result_target line.
  # Transfer the measured fact to it without capturing/reformatting updater output.
  if [[ "${FORGE_RESULTS_AGGREGATE:-}" == bulk && -n "${FORGE_APT_RESULT_FILE:-}" ]]; then
    printf '%s\n' "$FORGE_APT_COUNT" > "$FORGE_APT_RESULT_FILE" ||
      printf 'WARNING: could not transfer APT count to bulk summary\n' >&2
  fi
}

forge_apt_cleanup() {
  if [[ -n "$FORGE_APT_DIR" ]]; then
    rm -rf -- "$FORGE_APT_DIR"
    FORGE_APT_DIR=""
  fi
}

# Report the held-package stage once, without overriding the primary update
# outcome. Append nonfatal diagnostics to the caller's result_warning.
forge_apt_inspect_held() {
  local target="$1" log_file="$2" capture_script="$3" write_script="$4" held_script="$5"
  local held_result label identity scope

  bash "$capture_script" "$log_file" held_packages -- bash "$held_script" "$target"
  held_result=$?
  if (( held_result == 0 )); then
    return 0
  fi

  if [[ -n "$result_warning" ]]; then result_warning+="; "; fi
  result_warning+="held-package inspection failed (exit $held_result)"
  if [[ "$target" == host ]]; then
    label="on Proxmox host"
    identity="type=host"
    scope=host
  else
    label="for LXC $target"
    identity="vmid=$target"
    scope=LXC
  fi
  printf 'WARNING: could not inspect held APT packages %s (exit code %s)\n' \
    "$label" "$held_result" >&2
  bash "$write_script" "$log_file" WARN held_packages \
    "$identity" "status=unknown" "exit_code=$held_result" || \
    printf 'ERROR: could not log %s held-package warning\n' "$scope" >&2
  return 0
}
