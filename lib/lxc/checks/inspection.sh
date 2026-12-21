#!/bin/bash
# Temporary startup and original-state restoration for a stopped guest's
# inspection. The guarded owner verifies selection/state and owns EXIT traps.
forge_inspection_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || return 1
source "$forge_inspection_dir/readiness.sh" || return 1

forge_inspection_vmid=""

forge_inspection_start() {
  local vmid="$1"
  [[ -z "$forge_inspection_vmid" && "$vmid" =~ ^[1-9][0-9]*$ ]] || return 1
  # Register before pct start so even a partial startup can be restored.
  forge_inspection_vmid="$vmid"
  pct start "$vmid" </dev/null 200>&- >&2 &&
    forge_lxc_wait_ready "$vmid" "$SECONDS" sh -c ':'
}

forge_inspection_restore() {
  [[ -n "$forge_inspection_vmid" ]] || return 0
  local state
  state="$(bash "$forge_inspection_dir/get-state.sh" "$forge_inspection_vmid")" || return 1
  if [[ "$state" == running ]]; then
    pct shutdown "$forge_inspection_vmid" </dev/null 200>&- >&2 || return 1
    state="$(bash "$forge_inspection_dir/get-state.sh" "$forge_inspection_vmid")" || return 1
  fi
  [[ "$state" == stopped ]] || return 1
  forge_inspection_vmid=""
}
