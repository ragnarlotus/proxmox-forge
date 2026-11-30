#!/bin/bash
# Coordinate a protected bulk update of the host and selected LXC targets.

set -u

[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] || {
  printf 'ERROR: this Forge component is internal; run mutating operations through the forge CLI\n' >&2
  exit 1
}
bash "$FORGE_RUNTIME_GUARD" || exit 1

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  # Failures before a target log exists must still be diagnosable in F141.
  if [[ -n "${FORGE_RUN_LOG:-}" ]]; then
    printf -v run_error '%q' "$*"
    if ! printf '%s level=ERROR event=run_error message=%s\n' \
      "$(date --iso-8601=seconds)" "$run_error" >> "$FORGE_RUN_LOG"; then
      printf 'WARNING: could not record Forge run error: %s\n' "$FORGE_RUN_LOG" >&2
    fi
  fi
  exit 1
}

(( $# >= 1 )) || fail "usage: update-all.sh all|lxc|scheduled VMID_CSV|selected VMID VMID..."
mode="$1"
shift
case "$mode" in
  all|lxc)
    (( $# == 0 )) || fail "unexpected targets for update mode '$mode'"
    ;;
  scheduled)
    (( $# == 1 )) || fail "scheduled updates require a resolved VMID allowlist"
    ;;
  selected)
    (( $# >= 2 )) || fail "selected updates require at least two explicit VMIDs"
    ;;
  *) fail "unsupported update mode '$mode'" ;;
esac

# Explicit selection is frozen in caller order before any update. Reject
# repeated VMIDs and malformed inputs rather than silently widening scope.
declare -a requested_ids=()
declare -A requested_set=()
if [[ "$mode" == selected ]]; then
  for id in "$@"; do
    [[ "$id" =~ ^[1-9][0-9]*$ ]] || fail "invalid explicit LXC VMID '$id'"
    [[ -z "${requested_set[$id]+x}" ]] || fail "duplicate explicit LXC VMID $id"
    requested_set[$id]=true
    requested_ids+=("$id")
  done
fi

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || fail "could not determine workflow directory"
lib_dir="$(cd "$script_dir/.." && pwd)" || fail "could not determine lib directory"

config_get_script="$lib_dir/config/get.sh"
host_update_script="$lib_dir/host/update.sh"
conflicts_script="$lib_dir/backup/lxc/conflicts.sh"
root_space_script="$lib_dir/preflight/root-space.sh"
memory_script="$lib_dir/preflight/memory.sh"
capacity_script="$lib_dir/preflight/lxc-capacity.sh"
lxc_update_script="$lib_dir/lxc/update.sh"
inventory_script="$lib_dir/results/inventory.sh"
result_record_script="$lib_dir/results/record.sh"

for helper in \
  "$config_get_script" \
  "$host_update_script" \
  "$conflicts_script" \
  "$root_space_script" \
  "$memory_script" \
  "$capacity_script" \
  "$lxc_update_script" \
  "$inventory_script" \
  "$result_record_script"; do
  [[ -r "$helper" ]] || fail "required helper is not readable: $helper"
done

# shellcheck source=/dev/null
source "$config_get_script" || fail "could not load config helpers"
config_get || fail "could not load effective Forge configuration"

# Load transaction libraries in the same guarded shell.
for helper in scope preflight results execute; do
  source "$script_dir/update-all/$helper.sh" || fail "could not load bulk update module: $helper"
done

configure_update_scope "$@"
preflight_check revalidate_scope

# F220: build a read-only inventory independently of the selected target scope.
# Neither selection nor mutation semantics may depend on the reporting model.
# shellcheck source=/dev/null
source "$result_record_script" || fail "could not load result record helper"

load_update_inventory
initialize_bulk_results
trap emit_final_inventory EXIT

freeze_update_scope
revalidate_update_authorization
check_update_preflight

begin_bulk_update
execute_host_update
execute_lxc_updates
finish_bulk_update
