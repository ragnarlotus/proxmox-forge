#!/bin/bash
# Description: Run optional per-LXC functional health scripts inside the guest,
# in lexical order, stopping on the first failed or unreadable script.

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

[[ $# -eq 2 ]] || fail "usage: health-scripts.sh VMID HEALTH_SCRIPTS_DIR"
vmid="$1"
health_scripts_dir="$2"
[[ "$vmid" =~ ^[0-9]+$ ]] || fail "VMID must be numeric"
[[ "$health_scripts_dir" == /* ]] || fail "HEALTH_SCRIPTS_DIR must be absolute"
command -v pct >/dev/null 2>&1 || fail "pct is not available"

target_dir="$health_scripts_dir/$vmid"
if [[ ! -e "$target_dir" ]]; then
  printf 'functional_health=skipped vmid=%s reason=no_target_directory\n' "$vmid"
  exit 0
fi
[[ -d "$target_dir" ]] || fail "functional health path is not a directory: $target_dir"
[[ -r "$target_dir" && -x "$target_dir" ]] || fail "functional health directory is inaccessible: $target_dir"

# Preserve lexical order and health-specific validation.
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || fail "could not determine health script directory"
source "$script_dir/script-files.sh" || fail "could not load script helpers"
export LC_ALL=C
declare -a scripts=()
forge_lxc_list_scripts "$target_dir" health || fail "cannot enumerate functional health scripts"

count=0
for script in "${scripts[@]}"; do
  [[ -f "$script" && ! -L "$script" ]] || continue
  [[ -r "$script" ]] || fail "functional health script is not readable: $script"
  forge_lxc_run_script "$vmid" "$script" health || exit $?
  count=$((count + 1))
done

if (( count == 0 )); then
  printf 'functional_health=skipped vmid=%s reason=no_scripts\n' "$vmid"
else
  printf 'functional_health=ok vmid=%s count=%s\n' "$vmid" "$count"
fi
