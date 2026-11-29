#!/bin/bash
# Description: Enforces minimum available memory before updates, querying running LXCs read-only when needed.

set -u

[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] || {
  printf 'ERROR: this Forge component is internal; run it through the forge CLI\n' >&2
  exit 1
}
bash "$FORGE_RUNTIME_GUARD" || exit 1

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

[[ $# -eq 2 || $# -eq 3 ]] || fail "usage: memory.sh host|VMID MIN_RAM_AVAILABLE_MB [MEM_AVAILABLE_KB]"
target="$1"
minimum_mb="$2"
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || fail "could not resolve preflight directory"
source "$script_dir/capacity-values.sh" || fail "could not load capacity validation helper"
minimum_kb="$(forge_capacity_minimum_kib "$minimum_mb" "available memory")" || exit 1

if [[ $# -eq 3 ]]; then
  available_kb="$3"
else
  [[ "$target" =~ ^[0-9]+$ ]] || fail "a running LXC VMID is required to query available memory"
  available_kb="$(pct exec "$target" -- awk '/^MemAvailable:/ {print $2; exit}' /proc/meminfo </dev/null 200>&-)" || fail "could not inspect available memory of LXC $target"
fi

available_kb="$(forge_capacity_measurement_kib "$available_kb" "$target" "available-memory")" || exit 1

if (( available_kb < minimum_kb )); then
  fail "$target has insufficient available memory: ${available_kb} KiB available, ${minimum_kb} KiB required"
fi

printf 'memory=ok target=%s available_kb=%s minimum_mb=%s\n' "$target" "$available_kb" "$minimum_mb"
