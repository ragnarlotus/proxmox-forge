#!/bin/bash
# 0 pending, 1 current, 2 unknown. Availability mode requires a confirmed
# updater no-op for 1; report mode concerns verified application versions.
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
apt_requirement_rc=unchecked
if [[ "$package_status" == unchecked ]]; then
  python3 "$script_dir/releases.py" --requires-apt "$slug" 200>&- <<< "$definition"
  apt_requirement_rc=$?
  if [[ "$apt_requirement_rc" == 0 ]]; then
    apt_metadata="$(bash "$script_dir/../apt/availability.sh" "$vmid")"
    case $? in
      0) package_status=0 ;;
      1) package_status=1 ;;
      *) package_status=2 ;;
    esac
  fi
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
# Installed and candidate evidence are independent: retain a valid generic
# installed version even if only the available detector is needed.
version="$(forge_app_read_version "$vmid" "$slug" "$kind" "$observed" "$definition")" || version=-
# A generic pending component may lack a primary candidate in report mode.
# Fill that gap without overriding any already established pending work.
if [[ "$rc" == 2 || ( "$mode" == report && "$rc" == 0 && -z "$candidate" ) ]]; then
  if directory="$(forge_app_community_dir "$slug")"; then
    fallback_rc=0
    fallback_candidate="$(forge_app_detector_available "$vmid" "$directory" "$version")" || fallback_rc=$?
    case "$fallback_rc" in
      0) rc=0; candidate="$fallback_candidate" ;;
      1)
        # Matching detector versions settle the advisory comparison even
        # when independent updater or APT prerequisites are unresolved.
        # Never use that report decision to relax the protected gate.
        if [[ "$rc" == 2 && "$mode" == report ]]; then
          rc=1
        elif [[ "$rc" == 2 && "$definition_available" == true ]]; then
          if [[ "$package_status" == 1 ]]; then
            rc=1
          else
            # Preserve unresolved application APT prerequisites, but do
            # not conflate independent package and application evidence.
            if [[ "$apt_requirement_rc" == unchecked ]]; then
              python3 "$script_dir/releases.py" --requires-apt "$slug" 200>&- <<< "$definition"
              apt_requirement_rc=$?
            fi
            [[ "$apt_requirement_rc" != 1 ]] || rc=1
          fi
        fi
        ;;
    esac
  fi
fi
metadata=""
if [[ "$version" != - || "$mode" == report ]]; then
  metadata="app_slug=$slug app_version=$version"
fi
if [[ "$mode" == report && "$rc" == 0 && -n "$candidate" &&
      "${candidate#v}" != "${version#v}" ]]; then
  metadata+=" app_candidate=$candidate"
fi
if [[ "$apt_metadata" =~ ^apt_index=[0-9a-f]{64}:[0-9a-f]{64}$ ]]; then
  metadata+="${metadata:+ }$apt_metadata"
fi
[[ -z "$metadata" ]] || printf '%s\n' "$metadata"
exit "$rc"
