#!/bin/bash
# Apply preflight skip and hook execution policy to shared read-only observations.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 2
[[ ( $# -eq 6 || $# -eq 7 ) && "$1" =~ ^[1-9][0-9]*$ && "$5" == /* ]] || exit 2
vmid="$1" packages="$2" application="$3" hooks="$4" hooks_dir="$5" hooks_if_unknown="$6"
launcher="${7:-}"
for flag in "$packages" "$application" "$hooks" "$hooks_if_unknown"; do
  [[ "$flag" == true || "$flag" == false ]] || exit 2
done
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 2
source "$script_dir/../discovery/routine.sh" || exit 2

unknown=false
forge_package_status=unchecked
forge_apt_index="" forge_application_version="" forge_application_status=unchecked
forge_application_candidate=""
local_dir="$(forge_app_local_dir "$vmid" "$hooks_dir")" || local_dir=""
hook_decision=disabled
presence=1

emit() {
  printf '%s hook_decision=%s' "$1" "$hook_decision"
  [[ -z "$forge_application_version" ]] || printf ' %s' "$forge_application_version"
  [[ -z "$forge_apt_index" ]] || printf ' apt_index=%s' "$forge_apt_index"
  printf '\n'
}

# Local evidence is independent of the update master/availability gates. It
# must be obtained even when packages can independently trigger the workflow.
if [[ -n "$local_dir" ]]; then
  forge_discover_application "$vmid" availability "$launcher" "$local_dir"
fi
if [[ "$hooks" == true || -n "$local_dir" ]]; then
  forge_discover_hooks "$vmid" "$hooks_dir"
  presence=$?
fi
if [[ "$hooks" == true ]]; then
  hook_status="$(forge_discover_hook_status "$presence" "$local_dir")" || exit 2
  case "$hook_status" in
    none|current) hook_decision="$hook_status" ;;
    pending) hook_decision=run; emit pending; exit 0 ;;
    unknown|undetermined)
      if [[ "$hooks_if_unknown" == true ]]; then
        hook_decision=run; emit hooks; exit 0
      fi
      hook_decision=unknown_disabled
      ;;
  esac
fi

if [[ "$packages" == false && "$application" == false ]]; then
  emit disabled
  exit 0
fi
if [[ "$packages" == true ]]; then
  forge_discover_packages "$vmid"
  case "$forge_package_status" in
    0) emit pending; exit 0 ;;
    1)
      if [[ "$forge_package_actions" == 1 ]]; then
        emit pending; exit 0
      fi
      forge_discover_package_maintenance "$vmid"
      case $? in
        0) emit pending; exit 0 ;;
        1) ;;
        *) unknown=true ;;
      esac
      ;;
    *) unknown=true ;;
  esac
fi

if [[ "$application" == true ]]; then
  # Local detectors with custom update hooks describe those hooks, not an
  # independent built-in updater. Their decision was already made above.
  if [[ -z "$local_dir" ]]; then
    forge_discover_application "$vmid" availability "$launcher"
  fi
  if [[ -z "$local_dir" || "$presence" == 1 ]]; then
    case "$forge_application_status" in
      0) emit pending; exit 0 ;;
      1) ;;
      *) unknown=true ;;
    esac
  fi
elif [[ -z "$local_dir" && "$forge_package_status" == 1 ]]; then
  # A package-only no-op still deserves an installed version in the table.
  forge_discover_application "$vmid" version-only "$launcher"
  [[ "$forge_application_status" == 0 ]] || forge_application_version=""
fi
if [[ "$unknown" == true ]]; then emit unknown; else emit current; fi
