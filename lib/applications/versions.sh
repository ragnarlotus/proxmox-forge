#!/bin/bash
# Read installed versions from mechanism evidence, native probes or the fallback library.
# Read-only library sourced by guarded Forge components.

source "$(dirname -- "${BASH_SOURCE[0]}")/detectors.sh" || return 1

# Transitional native adapters retained for DET02–DET06. Do not extend
# this slug-specific dispatch; new probes must identify installation mechanisms.
forge_app_probe() {
  local vmid="$1" slug="$2" output version
  [[ "$vmid" =~ ^[0-9]+$ ]] || return 1
  case "$slug" in
    caddy)            output="$(pct exec "$vmid" -- caddy version </dev/null 200>&- 2>/dev/null)" || return 1 ;;
    pihole)           output="$(pct exec "$vmid" -- /usr/local/bin/pihole -v </dev/null 200>&- 2>/dev/null)" || return 1 ;;
    vaultwarden)      output="$(pct exec "$vmid" -- /opt/vaultwarden/bin/vaultwarden --version </dev/null 200>&- 2>/dev/null)" ||
                        output="$(pct exec "$vmid" -- /usr/bin/vaultwarden --version </dev/null 200>&- 2>/dev/null)" || return 1 ;;
    docmost)          output="$(pct exec "$vmid" -- node -p "require('/opt/docmost/apps/server/package.json').version" </dev/null 200>&- 2>/dev/null)" || return 1 ;;
    immich)           output="$(pct exec "$vmid" -- node -p "require('/opt/immich/app/package.json').version" </dev/null 200>&- 2>/dev/null)" || return 1 ;;
    *) return 2 ;;
  esac
  case "$slug" in
    caddy)
      [[ "$output" =~ ^(v[0-9][A-Za-z0-9._+~-]*)([[:space:]]|$) ]] || return 1
      version="${BASH_REMATCH[1]}"
      ;;
    pihole)
      [[ "$output" =~ (^|$'\n')Core[[:space:]]version[[:space:]]is[[:space:]](v[0-9][A-Za-z0-9._+~-]*) ]] || return 1
      version="${BASH_REMATCH[2]}"
      ;;
    vaultwarden)
      # The executable prints its main version on the first line and may
      # follow it with independent Web-Vault information or warnings.
      local first_line
      first_line="${output%%$'\n'*}"
      [[ "$first_line" =~ ^[Vv]aultwarden[[:space:]]+(v?[0-9][A-Za-z0-9._+~-]*)$ ]] || return 1
      version="${BASH_REMATCH[1]}"
      ;;
    docmost|immich)
      [[ "$output" != *$'\n'* ]] || return 1
      version="$output"
      ;;
  esac
  [[ "$version" =~ ^v?[0-9][A-Za-z0-9._+~:-]*$ ]] || return 1
  printf '%s\n' "$version"
}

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

# Prefer native installed-version evidence. Reuse an observed marker or probe
# even when it is unknown; do not repeat guest or release checks in preflight.
# Resolve other marker names from the shared, read-only official definition.
forge_app_read_generic_version() {
  local vmid="$1" slug="$2" kind="${3:-}" version="${4:-}" definition="${5:-}" rc parser
  if [[ "$kind" == probe ]]; then
    [[ "$version" =~ ^v?[0-9][A-Za-z0-9._+~:-]{0,127}$ ]] || return 1
    printf '%s\n' "$version"
    return 0
  fi
  forge_app_probe "$vmid" "$slug"
  rc=$?
  (( rc != 0 )) || return 0
  if [[ "$kind" == marker ]]; then
    [[ "$version" =~ ^v?[0-9][A-Za-z0-9._+~:-]{0,127}$ ]] || return 1
    printf '%s\n' "$version"
    return 0
  fi
  # Native adapter failures retain their existing canonical-marker fallback.
  # Generic applications use the canonical definition cache; a fifth argument
  # means preflight has already attempted that lookup, even if it failed.
  if (( rc == 2 && $# < 5 )); then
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
