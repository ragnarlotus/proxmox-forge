#!/bin/bash
# Description: Inventory all local LXCs (including unselected ones) for final results.
# Read-only: does not change actual update selection.
set -u

[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] || {
  printf 'ERROR: this Forge component is internal; run it through the forge CLI\n' >&2
  exit 1
}
bash "$FORGE_RUNTIME_GUARD" || exit 1

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

[[ $# -eq 2 || $# -eq 3 ]] || fail "usage: inventory.sh UPDATE_STOPPED_LXC EXCLUDE [SCHEDULED_UPDATE_LXC]"
update_stopped="$1"
exclusions="$2"
scheduled_scope=false
scheduled_allowlist=""
if (( $# == 3 )); then
  scheduled_scope=true
  scheduled_allowlist="$3"
fi
[[ "$update_stopped" == true || "$update_stopped" == false ]] || fail "invalid stopped-LXC policy"

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || fail "could not resolve script directory"
exclude_script="$script_dir/../lxc/exclusions.sh"
[[ -r "$exclude_script" ]] || fail "exclusion helper is not readable"
# shellcheck source=/dev/null
source "$exclude_script" || fail "could not load exclusion helper"

source "$script_dir/../lxc/target-records.sh" || fail "cannot load target records"
if [[ "${FORGE_LXC_SNAPSHOT_READY:-}" == revalidated ]]; then
  forge_lxc_load_run_snapshot || fail "invalid revalidated LXC inventory"
else
  snapshot="$(forge_lxc_collect_inventory)" || fail "could not read complete LXC inventory"
  forge_lxc_load_snapshot "$snapshot" || fail "invalid LXC inventory"
fi
(( ${#FORGE_INVENTORY_IDS[@]} > 0 )) || exit 0
ordered="$(printf '%s\n' "${FORGE_INVENTORY_IDS[@]}" | LC_ALL=C sort -n)" || fail "cannot order LXC inventory"
while IFS= read -r vmid; do
  forge_lxc_parse_record "${FORGE_INVENTORY_RECORDS[$vmid]}" || fail "invalid LXC target record"
  policy="$(forge_lxc_policy "$@")" || fail "invalid LXC inventory policy"
  printf '%s\t%s\t%s\t%s\n' "$LXC_ID" "$LXC_NAME" "$LXC_STATE" "$policy"
done <<< "$ordered"
