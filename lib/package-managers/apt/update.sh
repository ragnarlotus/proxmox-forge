#!/bin/bash
# Description: Updates APT packages on the local host or in one running LXC; no logging or recovery orchestration.

set -u

[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] || {
  printf 'ERROR: this Forge component is internal; run mutating operations through the forge CLI\n' >&2
  exit 1
}
bash "$FORGE_RUNTIME_GUARD" || exit 1

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

[[ $# -ge 1 && $# -le 3 ]] || fail "usage: update.sh host|VMID [PACKAGE_MANAGER [APT_INDEX]]"

if [[ "$1" == host ]]; then
  [[ $# -eq 1 ]] || fail "host package update does not accept additional arguments"
  command -v apt-get >/dev/null 2>&1 || fail "apt-get is not available"
  script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" ||
    fail "could not resolve package update directory"
  source "$script_dir/commands.sh" || fail "could not load APT update helper"
  forge_apt_update_packages host false || exit $?
  printf 'host_packages_update=success\n'
  exit 0
fi

vmid="$1"
package_manager="${2:-}"
apt_index="${3:-}"
[[ "$vmid" =~ ^[0-9]+$ ]] || fail "VMID must be numeric"

command -v pct >/dev/null 2>&1 || fail "pct is not available"

if [[ -z "$package_manager" ]]; then
  package_manager="$(pct exec "$vmid" -- sh -c '
    if command -v apt-get >/dev/null 2>&1; then
      printf apt
    else
      printf unknown
    fi
  ' </dev/null 200>&-)" || fail "could not determine package manager for LXC $vmid"
fi

case "$package_manager" in
  apt)
    script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" ||
      fail "could not resolve package update directory"
    source "$script_dir/commands.sh" || fail "could not load APT update helper"
    reused=false
    if [[ "$apt_index" =~ ^[0-9a-f]{64}:[0-9a-f]{64}$ ]]; then
      current="$(bash "$script_dir/index-fingerprint.sh" "$vmid" full 2>/dev/null)" ||
        current=""
      [[ "$current" != "$apt_index" ]] || reused=true
    fi
    if [[ "$reused" == true ]]; then
      printf 'apt_index_refresh=reused vmid=%s\n' "$vmid"
    fi
    forge_apt_update_packages "$vmid" "$reused" || exit $?
    ;;
  *)
    fail "LXC $vmid has unsupported package manager '$package_manager'"
    ;;
esac

printf 'packages_update=success vmid=%s package_manager=%s\n' "$vmid" "$package_manager"
