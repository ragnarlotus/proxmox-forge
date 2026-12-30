#!/bin/bash
# 0 pending, 1 confirmed no application release, 2 unknown.
# Report mode also retains a verified application candidate when available.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 2
[[ $# -ge 1 && $# -le 5 && "$1" =~ ^[1-9][0-9]*$ ]] || exit 2
vmid="$1"
package_status="${2:-unchecked}"
mode="${3:-availability}"
[[ "$package_status" =~ ^(0|1|2|unchecked)$ && "$mode" =~ ^(availability|version-only|report)$ ]] || exit 2
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 2
source "$script_dir/launcher.sh" || exit 2
source "$script_dir/definitions.sh" || exit 2
source "$script_dir/versions.sh" || exit 2
local_dir="${5:-}"
if [[ -n "$local_dir" ]]; then
  source "$script_dir/detectors.sh" || exit 2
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
# updater evidence; only the remaining legacy adapters retain their prior
# requirements when definitions are unavailable. Keep APT under the lock.
apt_metadata="" observation="" definition=""
rc=2
definition_available=false
if definition="$(forge_app_definition "$slug" 2>/dev/null)"; then
  definition_available=true
fi
if [[ "$package_status" == unchecked ]] &&
   python3 "$script_dir/releases.py" --requires-apt "$slug" 200>&- <<< "$definition"; then
  apt_metadata="$(bash "$script_dir/../apt/availability.sh" "$vmid")"
  case $? in
    0) package_status=0 ;;
    1) package_status=1 ;;
    *) package_status=2 ;;
  esac
fi
if [[ "$definition_available" == true ]]; then
  release_args=()
  [[ "$mode" != report ]] || release_args+=(--report)
  observation="$(python3 "$script_dir/releases.py" "${release_args[@]}" "$vmid" "$slug" "$package_status" 200>&- <<< "$definition")"
  rc=$?
fi
kind="" observed="" candidate=""
if [[ "$mode" == report && "$observation" =~ (^|$'\n')candidate\ (v?[0-9][A-Za-z0-9._+~:-]{0,127})$ ]]; then
  candidate="${BASH_REMATCH[2]}"
  observation="${observation%candidate *}"
  observation="${observation%$'\n'}"
fi
if [[ "$observation" =~ ^(probe|marker)\ (-|v?[0-9][A-Za-z0-9._+~:-]{0,127})$ ]]; then
  kind="${BASH_REMATCH[1]}"
  observed="${BASH_REMATCH[2]}"
fi
metadata=""
if version="$(forge_app_read_version "$vmid" "$slug" "$kind" "$observed" "$definition")"; then
  metadata="app_slug=$slug app_version=$version"
elif [[ "$mode" == report ]]; then
  metadata="app_slug=$slug app_version=-"
fi
if [[ "$mode" == report && "$rc" == 0 && -n "$candidate" ]]; then
  metadata+=" app_candidate=$candidate"
fi
if [[ "$apt_metadata" =~ ^apt_index=[0-9a-f]{64}:[0-9a-f]{64}$ ]]; then
  metadata+="${metadata:+ }$apt_metadata"
fi
[[ -z "$metadata" ]] || printf '%s\n' "$metadata"
exit "$rc"
