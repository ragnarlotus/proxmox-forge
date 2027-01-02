#!/bin/bash
# Shared installed-OS and stable-release observation for running LXC guests.
# Call from a guarded owner; reuse one in-memory stable reference per batch.
# No compatibility policy, prompts, backups, guest startup or migration.

forge_os_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || return 1
forge_os_lxc_dir="${forge_os_dir%/*}"
source "${forge_os_lxc_dir%/*}/runtime/record-fields.sh" || return 1
source "$forge_os_dir/debian/discovery.sh" || return 1

forge_os_discover() {
  local vmid="$1" name="$2" target_record
  local -A fields=()
  forge_os_info="" forge_os_release=""
  forge_os_status=unknown forge_os_reason=inspection_unavailable
  forge_os_from=- forge_os_stable=- forge_os_target=- forge_os_codename=-
  [[ "$vmid" =~ ^[1-9][0-9]*$ && "$name" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || return 1
  target_record="type=lxc vmid=$vmid name=$name state=running template=false"
  if ! forge_os_info="$(bash "$forge_os_lxc_dir/checks/get-info.sh" "$vmid" all "$target_record" 2>/dev/null)" ||
     ! forge_parse_fields "$forge_os_info" fields ||
     [[ "${fields[type]:-}" != lxc || "${fields[vmid]:-}" != "$vmid" ||
        "${fields[name]:-}" != "$name" || "${fields[state]:-}" != running ||
        "${fields[template]:-}" != false ]]; then
    forge_os_info=""
    return 0
  fi
  case "${fields[os_id]:-}" in
    debian) forge_os_debian_discover "$vmid" "${fields[os_version]:-}" ;;
    unknown|'') forge_os_reason=installed_os_unknown ;;
    *) forge_os_status=unsupported forge_os_reason=distribution_not_supported ;;
  esac
}
