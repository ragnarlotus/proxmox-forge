#!/bin/bash
# Shared application version observation: 0 pending, 1 current, 2 unknown.
# The installed-only query does not compare available releases.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 2
[[ $# -ge 1 && $# -le 5 && "$1" =~ ^[1-9][0-9]*$ ]] || exit 2
vmid="$1"
package_status="${2:-unchecked}"
mode="${3:-availability}"
[[ "$package_status" =~ ^(0|1|2|unchecked)$ && "$mode" =~ ^(availability|version-only)$ ]] || exit 2
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 2
source "$script_dir/launcher.sh" || exit 2
source "$script_dir/definitions.sh" || exit 2
source "$script_dir/versions.sh" || exit 2
local_dir="${5:-}"
if [[ -n "$local_dir" ]]; then
  forge_app_local_observation "$vmid" "$local_dir" "$mode"
  exit $?
fi
launcher="${4:-}"
if [[ -z "$launcher" ]]; then
  launcher="$(forge_app_inspect_launcher "$vmid")" || exit 2
fi
forge_app_load_launcher "$launcher" || exit 2
[[ "$FORGE_LAUNCHER_KIND" != error ]] || exit 2
[[ "$FORGE_LAUNCHER_EXECUTABLE" == true ]] || exit 1
[[ "$FORGE_LAUNCHER_ADDONS" == false && "$FORGE_LAUNCHER_KIND" == official ]] || exit 2
slug="$FORGE_LAUNCHER_SLUG"
# With the application condition disabled, collect only installed-version
# evidence for the final results. No availability check or APT refresh.
if [[ "$mode" == version-only ]]; then
  if version="$(forge_app_read_version "$vmid" "$slug")"; then
    printf 'app_slug=%s app_version=%s\n' "$slug" "$version"
  fi
  exit 0
fi
# Inspect the canonical definition as data and resolve APT prerequisites in
# the shared mechanism classifier. Generic APT discovery requires actual
# updater evidence; unavailable definitions do not imply an APT prerequisite.
# Keep APT under the lock.
apt_metadata="" observation="" definition=""
rc=2
definition_available=false
if definition="$(forge_app_definition "$slug" 2>/dev/null)"; then
  definition_available=true
fi
if [[ "$package_status" == unchecked ]]; then
  if python3 "$script_dir/releases.py" --requires-apt "$slug" 200>&- <<< "$definition"; then
    apt_metadata="$(bash "$script_dir/../package-managers/apt/availability.sh" "$vmid")"
    case $? in
      0) package_status=0 ;;
      1) package_status=1 ;;
      *) package_status=2 ;;
    esac
    apt_metadata="${apt_metadata%%$'\n'*}"
  fi
fi
if [[ "$definition_available" == true ]]; then
  observation="$(python3 "$script_dir/releases.py" "$vmid" "$slug" "$package_status" 200>&- <<< "$definition")"
  rc=$?
fi
kind="" observed="" available=""
if [[ "$observation" =~ (^|$'\n')available\ (v?[0-9][A-Za-z0-9._+~:-]{0,127})$ ]]; then
  available="${BASH_REMATCH[2]}"
  observation="${observation%available *}"
  observation="${observation%$'\n'}"
fi
if [[ "$observation" =~ ^(probe|marker)\ (-|v?[0-9][A-Za-z0-9._+~:-]{0,127})$ ]]; then
  kind="${BASH_REMATCH[1]}"
  observed="${BASH_REMATCH[2]}"
fi
# Installed and candidate evidence are independent: retain a valid generic
# installed version even if only the available detector is needed.
version="$(forge_app_read_version "$vmid" "$slug" "$kind" "$observed" "$definition")" || version=-
# Only fill unresolved primary availability; a verified equal application
# version must not be overridden by a fallback when a component is pending.
if [[ "$rc" == 2 || ( "$rc" == 0 && -z "$available" ) ]]; then
  if directory="$(forge_app_community_dir "$slug")"; then
    fallback_rc=0
    fallback_candidate="$(forge_app_detector_available "$vmid" "$directory" "$version")" || fallback_rc=$?
    case "$fallback_rc" in
      0) rc=0; available="$fallback_candidate" ;;
      1)
        # Equality fills unresolved version evidence, never erasing
        # independently verified pending component updates.
        [[ "$rc" != 2 ]] || rc=1
        ;;
    esac
  fi
fi
metadata="app_slug=$slug app_version=$version"
if [[ "$rc" == 0 && -n "$available" &&
      "${available#v}" != "${version#v}" ]]; then
  metadata+=" app_candidate=$available"
fi
if [[ "$apt_metadata" =~ ^apt_index=[0-9a-f]{64}:[0-9a-f]{64}$ ]]; then
  metadata+="${metadata:+ }$apt_metadata"
fi
[[ -z "$metadata" ]] || printf '%s\n' "$metadata"
exit "$rc"
