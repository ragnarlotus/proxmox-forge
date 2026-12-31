#!/bin/bash
# Locate local and versioned Community Scripts detectors and validate
# their shared, bounded, read-only guest observations.

forge_app_detector_file() {
  local directory="$1" name="$2" path
  [[ "$directory" == /* && -d "$directory" && ! -L "$directory" ]] || return 1
  [[ "$name" == installed || "$name" == available ]] || return 1
  path="$directory/$name.sh"
  [[ -f "$path" && ! -L "$path" ]]
}

# Either fixed script selects the administrator's application identity. A
# missing counterpart is unknown, never evidence about the base OS launcher.
forge_app_local_dir() {
  local vmid="$1" hooks_dir="$2" directory
  [[ "$vmid" =~ ^[1-9][0-9]*$ && "$hooks_dir" == /* ]] || return 1
  directory="$hooks_dir/$vmid/detection"
  forge_app_detector_file "$directory" installed ||
    forge_app_detector_file "$directory" available || return 1
  printf '%s\n' "$directory"
}

# Only an already verified Community Scripts launcher slug may select a
# versioned detector. Never resolve a guest hostname or path supplied by it.
forge_app_community_dir() {
  local slug="$1" root directory
  [[ "$slug" =~ ^[a-z0-9_-]+$ && "$slug" != - ]] || return 1
  root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || return 1
  root="$root/detectors"
  [[ -d "$root" && ! -L "$root" ]] || return 1
  directory="$root/$slug"
  forge_app_detector_file "$directory" installed ||
    forge_app_detector_file "$directory" available || return 1
  printf '%s\n' "$directory"
}

forge_app_detector_version() {
  [[ "$1" =~ ^v?[0-9][A-Za-z0-9._+~:-]{0,127}$ ]]
}

# Do not source local scripts on the host. stdout is reserved for the version
# token. The guest timeout also bounds a script if the host client disconnects.
forge_app_detector_run() (
  set -o pipefail
  local vmid="$1" directory="$2" name="$3"
  shift 3
  [[ "$vmid" =~ ^[1-9][0-9]*$ ]] || return 2
  forge_app_detector_file "$directory" "$name" || return 2
  # Validate raw bytes before shell capture (which could strip NUL bytes or
  # trailing lines). Bound output and preserve the guest's exit status.
  timeout -k 5 35 pct exec "$vmid" -- timeout -k 2 30 bash -s -- "$@" \
    < "$directory/$name.sh" 200>&- 2>/dev/null |
    python3 -c 'import re, sys
data = sys.stdin.buffer.read(131)
if not re.fullmatch(rb"v?[0-9][A-Za-z0-9._+~:-]{0,127}\n?", data):
    sys.exit(2)
sys.stdout.buffer.write(data.rstrip(b"\n"))
' 200>&-
)

forge_app_detector_installed() {
  local output
  output="$(forge_app_detector_run "$1" "$2" installed)" || return 2
  forge_app_detector_version "$output" || return 2
  printf '%s\n' "$output"
}

# The detector, not Forge's version sorter, determines compatibility/order.
# 0 + a distinct candidate: pending; 1 + matching installed token: current.
# An empty or malformed response, including a transport failure, is unknown.
forge_app_detector_available() {
  local vmid="$1" directory="$2" installed="$3" output rc=0
  [[ "$installed" == - ]] || forge_app_detector_version "$installed" || return 2
  output="$(forge_app_detector_run "$vmid" "$directory" available "$installed")" || rc=$?
  case "$rc" in
    0)
      forge_app_detector_version "$output" || return 2
      [[ "${output#v}" != "${installed#v}" ]] || return 2
      printf '%s\n' "$output"
      ;;
    1)
      [[ "$installed" != - && "${output#v}" == "${installed#v}" ]] || return 2
      return 1
      ;;
    *) return 2 ;;
  esac
}

# A reserved non-Community-Scripts identity prevents local versions being
# associated with the base distribution's launcher or changelog metadata.
forge_app_local_observation() {
  local vmid="$1" directory="$2" mode="$3" version=- candidate rc=0
  version="$(forge_app_detector_installed "$vmid" "$directory")" || version=-
  printf 'app_slug=@local app_version=%s' "$version"
  if [[ "$mode" == version-only ]]; then
    printf '\n'
    return 0
  fi
  candidate="$(forge_app_detector_available "$vmid" "$directory" "$version")" || rc=$?
  if [[ "$mode" == report && "$rc" == 0 ]]; then
    printf ' app_candidate=%s' "$candidate"
  fi
  printf '\n'
  return "$rc"
}
