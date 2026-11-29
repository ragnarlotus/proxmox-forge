#!/bin/bash
# Description: Updates the operating-system packages of one running APT-based LXC; it does not perform logging or orchestration.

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

run_update_command() {
  local description="$1"
  shift

  # The guest updater must not inherit Forge's active flock descriptor.
  "$@" 200>&-
  local result=$?

  if (( result != 0 )); then
    printf 'ERROR: %s failed for LXC %s (exit code: %s)\n' \
      "$description" "$vmid" "$result" >&2
    exit "$result"
  fi
}

[[ $# -ge 1 && $# -le 3 ]] || fail "usage: os.sh VMID [PACKAGE_MANAGER [APT_INDEX]]"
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
    reused=false
    if [[ "$apt_index" =~ ^[0-9a-f]{64}:[0-9a-f]{64}$ ]]; then
      script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" ||
        fail "could not resolve package update directory"
      current="$(bash "$script_dir/../../preflight/apt-index-fingerprint.sh" "$vmid" full 2>/dev/null)" ||
        current=""
      [[ "$current" != "$apt_index" ]] || reused=true
    fi
    if [[ "$reused" == true ]]; then
      printf 'apt_index_refresh=reused vmid=%s\n' "$vmid"
    else
      run_update_command "apt-get update" \
        pct exec "$vmid" -- \
          env DEBIAN_FRONTEND=noninteractive APT_LISTCHANGES_FRONTEND=none NEEDRESTART_MODE=a \
          apt-get update </dev/null
    fi

    run_update_command "apt-get dist-upgrade" \
      pct exec "$vmid" -- \
        env DEBIAN_FRONTEND=noninteractive APT_LISTCHANGES_FRONTEND=none NEEDRESTART_MODE=a \
        apt-get -y \
          -o Dpkg::Options::=--force-confdef \
          -o Dpkg::Options::=--force-confold \
          dist-upgrade </dev/null

    run_update_command "apt-get autoremove" \
      pct exec "$vmid" -- \
        env DEBIAN_FRONTEND=noninteractive APT_LISTCHANGES_FRONTEND=none NEEDRESTART_MODE=a \
        apt-get -y \
          -o Dpkg::Options::=--force-confdef \
          -o Dpkg::Options::=--force-confold \
          autoremove </dev/null
    ;;
  *)
    fail "LXC $vmid has unsupported package manager '$package_manager'"
    ;;
esac

printf 'os_update=success vmid=%s package_manager=%s\n' "$vmid" "$package_manager"
