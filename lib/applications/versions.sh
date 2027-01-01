#!/bin/bash
# Read installed versions from mechanism evidence or the fallback library.
# Read-only library sourced by guarded Forge components.

source "$(dirname -- "${BASH_SOURCE[0]}")/detectors.sh" || return 1

# Community Scripts' check_for_gh_release stores the installed release in
# /root/.<app>. Use the verified launcher slug as the marker name.
# Missing/unparseable files remain unknown. Never execute a script to inspect.
forge_app_marker_version() {
  local vmid="$1" slug="$2" output
  [[ "$vmid" =~ ^[0-9]+$ && "$slug" =~ ^[a-z0-9_-]+$ ]] || return 1
  output="$(pct exec "$vmid" -- cat "/root/.$slug" </dev/null 200>&- 2>/dev/null)" || return 1
  [[ "$output" =~ ^v?[0-9][A-Za-z0-9._+~:-]*$ ]] || return 1
  printf '%s\n' "$output"
}

# Prefer generic installed-version evidence. Reuse an observed marker or probe
# even when it is unknown; do not repeat guest or release checks in preflight.
# Resolve other marker names from the shared, read-only official definition.
forge_app_read_generic_version() {
  local vmid="$1" slug="$2" kind="${3:-}" version="${4:-}" definition="${5:-}" parser
  if [[ "$kind" == probe || "$kind" == marker ]]; then
    [[ "$version" =~ ^v?[0-9][A-Za-z0-9._+~:-]{0,127}$ ]] || return 1
    printf '%s\n' "$version"
    return 0
  fi
  # A fifth argument means preflight already attempted the lookup.
  if (( $# < 5 )); then
    definition="$(forge_app_definition "$slug" 2>/dev/null)" || definition=""
  fi
  if [[ -n "$definition" ]]; then
    parser="$(dirname -- "${BASH_SOURCE[0]}")/releases.py"
    python3 "$parser" --installed-version "$vmid" "$slug" 200>&- <<< "$definition"
    return $?
  fi
  forge_app_marker_version "$vmid" "$slug"
}

# All installed-version consumers (including final/recovered results) use
# the same precedence. A library script only fills missing valid evidence.
forge_app_read_version() {
  local vmid="$1" slug="$2" version directory
  if version="$(forge_app_read_generic_version "$@")" &&
     forge_app_detector_version "$version"; then
    printf '%s\n' "$version"
    return 0
  fi
  directory="$(forge_app_community_dir "$slug")" || return 1
  forge_app_detector_installed "$vmid" "$directory"
}
