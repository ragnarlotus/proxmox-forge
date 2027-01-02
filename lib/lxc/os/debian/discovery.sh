#!/bin/bash
# Debian-specific stable reference and release candidate validation.
declare -a forge_debian_reference=()

forge_os_debian_discover() {
  local vmid="$1"
  local -A fields=()
  forge_os_from="$2"
  if [[ ! "$forge_os_from" =~ ^[1-9][0-9]{0,2}(\.[0-9]{1,6})*$ || ${#forge_os_from} -gt 64 ]]; then
    forge_os_from=- forge_os_reason=installed_version_unknown
    return 0
  fi
  if ! forge_os_release="$(python3 "$forge_os_dir/releases.py" "${forge_debian_reference[@]}" "$vmid" debian "$forge_os_from" </dev/null 200>&-)" ||
     ! forge_parse_fields "$forge_os_release" fields ||
     [[ "${fields[vmid]:-}" != "$vmid" || "${fields[os_id]:-}" != debian ||
        "${fields[os_version]:-}" != "$forge_os_from" ]]; then
    forge_os_release="" forge_os_reason=metadata_unavailable
    return 0
  fi
  # Cache even a failed lookup for this invocation.
  if (( ${#forge_debian_reference[@]} == 0 )); then
    if [[ "${fields[stable_version]:-}" =~ ^[1-9][0-9]{0,2}$ &&
          "${fields[stable_codename]:-}" =~ ^[a-z][a-z0-9-]{0,63}$ ]]; then
      forge_debian_reference=(--reference debian "${fields[stable_version]}" "${fields[stable_codename]}" metadata_available)
    elif [[ "${fields[stable_version]:-}" == - && "${fields[stable_codename]:-}" == - &&
          "${fields[reason]:-}" =~ ^(metadata_unavailable|metadata_invalid)$ ]]; then
      forge_debian_reference=(--reference debian - - "${fields[reason]}")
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
