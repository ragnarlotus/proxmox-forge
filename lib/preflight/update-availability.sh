#!/bin/bash
# OR the configured availability conditions. Only a positive no-change
# determination across all enabled conditions permits a backup-free skip.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 2
[[ ( $# -eq 5 || $# -eq 6 ) && "$1" =~ ^[1-9][0-9]*$ && "$5" == /* ]] || exit 2
vmid="$1" packages="$2" application="$3" hooks="$4" hooks_dir="$5"
launcher="${6:-}"
for flag in "$packages" "$application" "$hooks"; do
  [[ "$flag" == true || "$flag" == false ]] || exit 2
done
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 2
if [[ "$packages" == false && "$application" == false ]]; then
  printf 'disabled\n'
  exit 0
fi
if [[ "$hooks" == true ]]; then
  for phase in pre-update update; do
    directory="$hooks_dir/$vmid/$phase"
    if [[ -d "$directory" ]]; then
      file="$(find "$directory" -maxdepth 1 -type f -name '*.sh' -print -quit)" || {
        printf 'unknown\n'
        exit 0
      }
      if [[ -n "$file" ]]; then
        printf 'hooks\n'
        exit 0
      fi
    fi
  done
fi
unknown=false
package_status=unchecked
apt_metadata="" app_metadata=""
emit() {
  printf '%s' "$1"
  if [[ "$app_metadata" =~ ^app_slug=[a-z0-9_-]+\ app_version=v?[0-9][A-Za-z0-9._+~:-]{0,127}$ ]]; then
    printf ' %s' "$app_metadata"
  fi
  if [[ "$apt_metadata" =~ ^apt_index=[0-9a-f]{64}:[0-9a-f]{64}$ ]]; then
    printf ' %s' "$apt_metadata"
  fi
  printf '\n'
}
if [[ "$packages" == true ]]; then
  apt_metadata="$(bash "$script_dir/package-updates.sh" "$vmid")"
  case $? in
    0) emit pending; exit 0 ;;
    1) package_status=1 ;;
    *) package_status=2; unknown=true ;;
  esac
fi
if [[ "$application" == true ]]; then
  app_metadata="$(bash "$script_dir/application-updates.sh" "$vmid" "$package_status" availability "$launcher")"
  app_status=$?
  # Application-only package-managed checks may have refreshed APT themselves.
  if [[ "$app_metadata" =~ ^(.*\ )?(apt_index=[0-9a-f]{64}:[0-9a-f]{64})$ ]]; then
    [[ "$package_status" != unchecked ]] || apt_metadata="${BASH_REMATCH[2]}"
    app_metadata="${BASH_REMATCH[1]% }"
  fi
  case "$app_status" in
    0) emit pending; exit 0 ;;
    1) ;;
    *) unknown=true ;;
  esac
elif [[ "$package_status" == 1 ]]; then
  # A package-only no-op still deserves an installed version in the table.
  app_metadata="$(bash "$script_dir/application-updates.sh" "$vmid" "$package_status" version-only "$launcher")" ||
    app_metadata=""
fi
if [[ "$unknown" == true ]]; then emit unknown; else emit current; fi
