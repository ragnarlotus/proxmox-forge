#!/bin/bash
# Shared installed-OS and stable-release observation for running LXC guests.
# Call from a guarded owner; reuse one in-memory stable reference per batch.
# No compatibility policy, prompts, backups, guest startup or migration.

forge_os_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || return 1
forge_os_lxc_dir="${forge_os_dir%/*}"
source "${forge_os_lxc_dir%/*}/runtime/record-fields.sh" || return 1
declare -a forge_os_reference=()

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
  if [[ "${fields[os_id]:-}" != debian ]]; then
    if [[ -z "${fields[os_id]:-}" || "${fields[os_id]}" == unknown ]]; then
      forge_os_reason=installed_os_unknown
    else
      forge_os_status=unsupported forge_os_reason=distribution_not_supported
    fi
    return 0
  fi
  forge_os_from="${fields[os_version]:-}"
  if [[ ! "$forge_os_from" =~ ^[1-9][0-9]{0,2}(\.[0-9]{1,6})*$ || ${#forge_os_from} -gt 64 ]]; then
    forge_os_from=- forge_os_reason=installed_version_unknown
    return 0
  fi
  if ! forge_os_release="$(python3 "$forge_os_dir/releases.py" "${forge_os_reference[@]}" "$vmid" debian "$forge_os_from" </dev/null 200>&-)" ||
     ! forge_parse_fields "$forge_os_release" fields ||
     [[ "${fields[vmid]:-}" != "$vmid" || "${fields[os_id]:-}" != debian ||
        "${fields[os_version]:-}" != "$forge_os_from" ]]; then
    forge_os_release="" forge_os_reason=metadata_unavailable
    return 0
  fi
  # Cache even a failed lookup for this invocation.
  if (( ${#forge_os_reference[@]} == 0 )); then
    if [[ "${fields[stable_version]:-}" =~ ^[1-9][0-9]{0,2}$ &&
          "${fields[stable_codename]:-}" =~ ^[a-z][a-z0-9-]{0,63}$ ]]; then
      forge_os_reference=(--reference "${fields[stable_version]}" "${fields[stable_codename]}" metadata_available)
    elif [[ "${fields[stable_version]:-}" == - && "${fields[stable_codename]:-}" == - &&
          "${fields[reason]:-}" =~ ^(metadata_unavailable|metadata_invalid)$ ]]; then
      forge_os_reference=(--reference - - "${fields[reason]}")
    fi
  fi
  forge_os_reason="${fields[reason]:-metadata_unavailable}"
  [[ "$forge_os_reason" =~ ^[a-z_]+$ ]] || forge_os_reason=metadata_unavailable
  case "${fields[os_release_status]:-}" in
    current|ahead|unsupported|intermediate_required|available)
      forge_os_status="${fields[os_release_status]}"
      ;;
    *) return 0 ;;
  esac
  if [[ "${fields[stable_version]:-}" =~ ^[1-9][0-9]{0,2}$ ]]; then
    forge_os_stable="${fields[stable_version]}"
  fi
  [[ "$forge_os_status" == available ]] || return 0
  if [[ "${fields[target_version]:-}" =~ ^[1-9][0-9]{0,2}$ &&
        "${fields[target_codename]:-}" =~ ^[a-z][a-z0-9-]{0,63}$ ]] &&
     (( 10#${forge_os_from%%.*} + 1 == 10#${fields[target_version]} )); then
    forge_os_target="${fields[target_version]}" forge_os_codename="${fields[target_codename]}"
  else
    forge_os_status=unknown forge_os_reason=invalid_candidate
  fi
}
