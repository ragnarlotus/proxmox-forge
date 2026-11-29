#!/bin/bash
# OR the configured availability conditions. Only a positive no-change
# determination across all enabled conditions permits a backup-free skip.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 2
[[ $# -eq 5 && "$1" =~ ^[1-9][0-9]*$ && "$5" == /* ]] || exit 2
vmid="$1" packages="$2" application="$3" hooks="$4" hooks_dir="$5"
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
if [[ "$packages" == true ]]; then
  bash "$script_dir/package-updates.sh" "$vmid" >/dev/null
  case $? in
    0) printf 'pending\n'; exit 0 ;;
    1) package_status=1 ;;
    *) package_status=2; unknown=true ;;
  esac
fi
if [[ "$application" == true ]]; then
  bash "$script_dir/application-updates.sh" "$vmid" "$package_status" >/dev/null
  case $? in
    0) printf 'pending\n'; exit 0 ;;
    1) ;;
    *) unknown=true ;;
  esac
fi
if [[ "$unknown" == true ]]; then printf 'unknown\n'; else printf 'current\n'; fi
