#!/bin/bash
# 0 pending, 1 confirmed no application release, 2 unknown.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 2
[[ $# -ge 1 && $# -le 3 && "$1" =~ ^[1-9][0-9]*$ ]] || exit 2
vmid="$1"
package_status="${2:-unchecked}"
mode="${3:-availability}"
[[ "$package_status" =~ ^(0|1|2|unchecked)$ && "$mode" =~ ^(availability|version-only)$ ]] || exit 2
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 2
source "$script_dir/../results/application.sh" || exit 2
launcher="$(timeout 15 pct exec "$vmid" -- sh -c '
  if [ ! -x /usr/bin/update ]; then
    printf "absent\n"
  else
    for addon in /usr/local/bin/update_*; do
      [ ! -e "$addon" ] || { printf "addons\n"; exit 0; }
    done
    printf "present\n"
    head -c 8192 /usr/bin/update
  fi
' </dev/null 200>&- 2>/dev/null)" || exit 2
case "$launcher" in
  absent) exit 1 ;;
  present$'\n'*) launcher="${launcher#*$'\n'}" ;;
  *) exit 2 ;;
esac
slug="$(forge_app_parse_slug "$launcher")" || exit 2
[[ "$slug" =~ ^[a-z0-9_-]+$ ]] || exit 2
# With the application condition disabled, collect only installed-version
# evidence for the final results. No availability check or APT refresh.
if [[ "$mode" == version-only ]]; then
  if version="$(forge_app_read_version "$vmid" "$slug")"; then
    printf 'app_slug=%s app_version=%s\n' "$slug" "$version"
  fi
  exit 0
fi
# In application-only mode, package-managed applications still need fresh
# package metadata. Keep this call under the inherited Forge lock.
if [[ "$package_status" == unchecked ]]; then
  case "$slug" in
    debian|audiobookshelf|plex|wireguard)
      bash "$script_dir/package-updates.sh" "$vmid" >/dev/null
      case $? in
        0) package_status=0 ;;
        1) package_status=1 ;;
        *) package_status=2 ;;
      esac
      ;;
  esac
fi
# Never execute an upstream script during availability inspection.
observation="$(python3 "$script_dir/application-releases.py" "$vmid" "$slug" "$package_status" 200>&-)"
rc=$?
kind="" observed=""
if [[ "$observation" =~ ^(probe|marker)\ (-|v?[0-9][A-Za-z0-9._+~:-]{0,127})$ ]]; then
  kind="${BASH_REMATCH[1]}"
  observed="${BASH_REMATCH[2]}"
fi
if version="$(forge_app_read_version "$vmid" "$slug" "$kind" "$observed")"; then
  printf 'app_slug=%s app_version=%s\n' "$slug" "$version"
fi
exit "$rc"
