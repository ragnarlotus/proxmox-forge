#!/bin/bash
# Description: Observe free root space and available memory in one guest call.
set -u

[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 1
[[ $# -eq 1 && "$1" =~ ^[1-9][0-9]*$ ]] || {
  printf 'ERROR: usage: lxc-capacity.sh VMID\n' >&2
  exit 1
}
pct exec "$1" -- env LC_ALL=C sh -c '
  # Keep the two observations independent: the existing validators report
  # the relevant missing or insufficient resource in their original order.
  root_free_kb=unknown
  mem_available_kb=unknown
  if disk=$(df -Pk /); then
    root_free_kb=$(printf "%s\n" "$disk" | awk "NR==2 {print \$4; exit}") || root_free_kb=unknown
  fi
  mem_available_kb=$(awk "/^MemAvailable:/ {print \$2; exit}" /proc/meminfo) || mem_available_kb=unknown
  case "$root_free_kb" in ""|*[!0-9]*) root_free_kb=unknown ;; esac
  case "$mem_available_kb" in ""|*[!0-9]*) mem_available_kb=unknown ;; esac
  printf "root_free_kb=%s mem_available_kb=%s\n" "$root_free_kb" "$mem_available_kb"
' </dev/null 200>&-
