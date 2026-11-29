#!/bin/bash
# Description: Resolves an exact LXC VMID or hostname and returns its canonical target record with name, state, and template flag.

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

[[ $# -eq 1 || ( $# -eq 2 && "$1" == --inventory && "$2" == all ) ]] || fail "usage: get-target.sh VMID_OR_NAME|--inventory all"
target="$1"
[[ -n "$target" ]] || fail "target must not be empty"

run_id="${FORGE_RUN_ID:-}"
[[ -n "$run_id" ]] || fail "Forge run identifier is unavailable"
[[ "${FORGE_LXC_ENVIRONMENT_READY:-}" == "$run_id" ]] || \
  fail "LXC environment was not validated for this Forge run"

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
source "$script_dir/target-records.sh" || exit 1
if (( $# == 2 )); then
  forge_lxc_collect_inventory
else
  forge_lxc_resolve_live "$target"
fi
