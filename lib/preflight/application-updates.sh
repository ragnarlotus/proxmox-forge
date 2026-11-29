#!/bin/bash
# 0 pending, 1 confirmed no application release, 2 unknown.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 2
[[ ( $# -eq 1 || $# -eq 2 ) && "$1" =~ ^[1-9][0-9]*$ ]] || exit 2
vmid="$1"
package_status="${2:-unchecked}"
[[ "$package_status" =~ ^(0|1|2|unchecked)$ ]] || exit 2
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
python3 "$script_dir/application-releases.py" "$vmid" "$slug" "$package_status" 200>&-
