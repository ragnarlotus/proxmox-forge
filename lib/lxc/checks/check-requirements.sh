#!/bin/bash
# Description: Performs read-only checks that determine whether an LXC satisfies the current requirements to begin an update, reusing an already-resolved target record when supplied; it never creates backups or mutates the target.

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

[[ $# -ge 1 && $# -le 2 ]] || fail "usage: check-requirements.sh VMID_OR_NAME [TARGET_RECORD]"
target="$1"
target_record="${2:-}"

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || fail "could not determine script directory"
lib_dir="$(cd "$script_dir/../.." && pwd)" || fail "could not determine lib directory"
info_script="$script_dir/get-info.sh"
root_space_script="$lib_dir/preflight/root-space.sh"
memory_script="$lib_dir/preflight/memory.sh"
source "$lib_dir/runtime/record-fields.sh" || fail "could not load record parser"
source "$lib_dir/config/get.sh" || fail "could not load config"
config_get || fail "could not load effective config"
[[ -r "$root_space_script" ]] || fail "space helper is not readable"
[[ -r "$memory_script" ]] || fail "memory helper is not readable"

[[ -r "$info_script" ]] || fail "required helper is not readable: $info_script"

if [[ -n "$target_record" ]]; then
  info="$(bash "$info_script" "$target" "" "$target_record")" || \
    fail "could not collect LXC information for '$target'"
else
  info="$(bash "$info_script" "$target")" || \
    fail "could not collect LXC information for '$target'"
fi
printf '%s\n' "$info"

declare -A info_fields=()
forge_parse_fields "$info" info_fields || fail "invalid LXC information record"

vmid="${info_fields[vmid]:-}"
name="${info_fields[name]:-}"
state="${info_fields[state]:-}"
template="${info_fields[template]:-}"
package_manager="${info_fields[package_manager]:-}"
dpkg_audit="${info_fields[dpkg_audit]:-}"
package_process="${info_fields[package_process]:-}"
application_updater="${info_fields[application_updater]:-}"
root_free_kb="${info_fields[root_free_kb]:-}"
mem_available_kb="${info_fields[mem_available_kb]:-}"

[[ -n "$vmid" ]] || fail "LXC information returned no vmid"
[[ -n "$name" ]] || fail "LXC information returned no name"
[[ -n "$state" ]] || fail "LXC information returned no state"
[[ -n "$template" ]] || fail "LXC information returned no template"
[[ -n "$package_manager" ]] || fail "LXC information returned no package_manager"
[[ -n "$dpkg_audit" ]] || fail "LXC information returned no dpkg_audit"
[[ -n "$package_process" ]] || fail "LXC information returned no package_process"
[[ -n "$application_updater" ]] || fail "LXC information returned no application_updater"
[[ -n "$root_free_kb" ]] || fail "LXC information returned no root_free_kb"
bash "$root_space_script" "$vmid" "${CONFIG[MIN_ROOT_DISK_FREE_MB]}" "$root_free_kb" || fail "LXC $vmid root space preflight failed"
[[ -n "$mem_available_kb" ]] || fail "LXC information returned no mem_available_kb"
bash "$memory_script" "$vmid" "${CONFIG[MIN_RAM_AVAILABLE_MB]}" "$mem_available_kb" || fail "LXC $vmid memory preflight failed"

[[ "$package_manager" != unknown ]] || fail "LXC $vmid has no supported package manager"

case "$dpkg_audit" in
  issues) fail "LXC $vmid has dpkg audit issues" ;;
  error) fail "LXC $vmid dpkg audit could not complete" ;;
esac

[[ "$package_process" == none ]] || fail "LXC $vmid has an active package-manager process: $package_process"

printf 'requirements=ok vmid=%s name=%s state=%s template=%s package_manager=%s application_updater=%s\n' \
  "$vmid" "$name" "$state" "$template" "$package_manager" "$application_updater"
