#!/bin/bash
# Description: Updates local Proxmox VE host packages non-interactively with APT; it does not perform logging, recovery, or orchestration.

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

[[ $# -eq 0 ]] || fail "os.sh does not accept arguments"
command -v apt-get >/dev/null 2>&1 || fail "apt-get is not available"

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || fail "could not resolve package update directory"
source "$script_dir/../../runtime/apt-commands.sh" || fail "could not load APT update helper"
forge_apt_update_packages host false || exit $?

printf 'host_os_update=success\n'
