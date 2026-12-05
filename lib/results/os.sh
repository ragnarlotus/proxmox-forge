#!/bin/bash
# Installed OS evidence for the authorized migration transaction. Sourced only
# by the guarded LXC coordinator; no guest start or mutation is performed.

forge_os_result_observe() (
  set -o pipefail
  timeout 15s pct exec "$1" -- cat /etc/os-release </dev/null 200>&- |
    python3 "$lib_dir/lxc/os/identity.py" 200>&-
)

forge_os_result_begin() {
  os_result_started=true
  local observed
  observed="$(forge_os_result_observe "$vmid")" || return 1
  forge_result_os_valid "$observed" && [[ "$observed" != "-" ]] || return 1
  os_result_before="$observed"
  [[ "$observed" == "debian:${FORGE_PLAN_OS_FROM[$vmid]}:"* ]] || return 1
}

forge_os_result_collect() {
  local observed
  os_result_after="-"
  observed="$(forge_os_result_observe "$vmid")" || return 1
  forge_result_os_valid "$observed" && [[ "$observed" != "-" ]] || return 1
  os_result_after="$observed"
}
