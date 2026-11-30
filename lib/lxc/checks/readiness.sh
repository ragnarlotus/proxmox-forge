#!/bin/bash
# Shared, read-only readiness polling. Source from guarded LXC workflows.
FORGE_LXC_READINESS_TIMEOUT=30

# Accept the caller's start time so logged elapsed time and the polling
# deadline share the same origin. Preserve the caller's guest probe command.
forge_lxc_wait_ready() {
  local vmid="$1" started_seconds="$2"
  shift 2
  while (( SECONDS - started_seconds < FORGE_LXC_READINESS_TIMEOUT )); do
    if timeout 2 pct exec "$vmid" -- "$@" </dev/null 200>&- >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  return 1
}
