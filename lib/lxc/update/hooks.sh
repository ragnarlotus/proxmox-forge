#!/bin/bash
# Description: Executes one phase of an LXC's local Forge hooks inside that container in lexical order; it does not perform logging or orchestration.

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

[[ $# -eq 3 ]] || fail "usage: hooks.sh VMID HOOKS_DIR PHASE"
vmid="$1"
hooks_dir="$2"
phase="$3"
case "$phase" in pre-update|update|post-update) ;; *) fail "unsupported hook phase '$phase'" ;; esac

[[ "$vmid" =~ ^[0-9]+$ ]] || fail "VMID must be numeric"
[[ "$hooks_dir" == /* ]] || fail "HOOKS_DIR must be an absolute path"
command -v pct >/dev/null 2>&1 || fail "pct is not available"

target_dir="$hooks_dir/$vmid/$phase"

if [[ ! -d "$target_dir" ]]; then
  printf 'hooks=skipped vmid=%s phase=%s reason=no_target_directory\n' "$vmid" "$phase"
  exit 0
fi

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || fail "could not determine hook directory"
source "$script_dir/../script-files.sh" || fail "could not load script helpers"
declare -a scripts=()
forge_lxc_list_scripts "$target_dir" hook || fail "cannot enumerate $phase hooks"

if (( ${#scripts[@]} == 0 )); then
  printf 'hooks=skipped vmid=%s phase=%s reason=no_scripts\n' "$vmid" "$phase"
  exit 0
fi

for script in "${scripts[@]}"; do
  forge_lxc_run_script "$vmid" "$script" hook "$phase" || exit $?
done

printf 'hooks=success vmid=%s phase=%s count=%s\n' "$vmid" "$phase" "${#scripts[@]}"
