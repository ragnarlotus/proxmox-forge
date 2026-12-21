#!/bin/bash
# Apply the configured preflight skip policy to shared routine-update evidence.
# Only a positive no-change determination across all enabled conditions skips.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 2
[[ ( $# -eq 5 || $# -eq 6 ) && "$1" =~ ^[1-9][0-9]*$ && "$5" == /* ]] || exit 2
vmid="$1" packages="$2" application="$3" hooks="$4" hooks_dir="$5"
launcher="${6:-}"
for flag in "$packages" "$application" "$hooks"; do
  [[ "$flag" == true || "$flag" == false ]] || exit 2
done
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 2
source "$script_dir/../discovery/routine.sh" || exit 2
if [[ "$packages" == false && "$application" == false ]]; then
  printf 'disabled\n'
  exit 0
fi
if [[ "$hooks" == true ]]; then
  forge_discover_hooks "$vmid" "$hooks_dir"
  case $? in
    0) printf 'hooks\n'; exit 0 ;;
    1) ;;
    *) printf 'unknown\n'; exit 0 ;;
  esac
fi
unknown=false
forge_package_status=unchecked
forge_apt_index="" forge_application_version=""
emit() {
  printf '%s' "$1"
  [[ -z "$forge_application_version" ]] || printf ' %s' "$forge_application_version"
  [[ -z "$forge_apt_index" ]] || printf ' apt_index=%s' "$forge_apt_index"
  printf '\n'
}
if [[ "$packages" == true ]]; then
  forge_discover_packages "$vmid" gate
  case "$forge_package_status" in
    0) emit pending; exit 0 ;;
    1) ;;
    *) unknown=true ;;
  esac
fi
if [[ "$application" == true ]]; then
  forge_discover_application "$vmid" availability "$launcher"
  case "$forge_application_status" in
    0) emit pending; exit 0 ;;
    1) ;;
    *) unknown=true ;;
  esac
elif [[ "$forge_package_status" == 1 ]]; then
  # A package-only no-op still deserves an installed version in the table.
  forge_discover_application "$vmid" version-only "$launcher"
  [[ "$forge_application_status" == 0 ]] || forge_application_version=""
fi
if [[ "$unknown" == true ]]; then emit unknown; else emit current; fi
