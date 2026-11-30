#!/bin/bash
# Compare current Proxmox LXC limits with official Community Scripts defaults.
# Read-only. Exit 2: not Community Scripts; exit 1: inspection failed.
set -u

[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] || {
  printf 'ERROR: this Forge component is internal; run it through the forge CLI\n' >&2
  exit 1
}
bash "$FORGE_RUNTIME_GUARD" || exit 1

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}
[[ ( $# -eq 1 || $# -eq 2 ) && "$1" =~ ^[1-9][0-9]*$ ]] || fail "usage: resource-requirements.sh VMID [LAUNCHER_RECORD]"
vmid="$1"
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1

defaults="$(bash "$script_dir/../applications/resources.sh" "$@")"
rc=$?
(( rc != 2 )) || exit 2
(( rc == 0 )) || fail "cannot determine resource requirements for LXC $vmid"
mapfile -t fields <<< "$defaults"
[[ "${#fields[@]}" == 3 &&
   "${fields[0]}" =~ ^APP_DEFAULT_CPU=[1-9][0-9]{0,6}$ &&
   "${fields[1]}" =~ ^APP_DEFAULT_RAM=[1-9][0-9]{0,6}$ &&
   "${fields[2]}" =~ ^APP_DEFAULT_DISK=[1-9][0-9]{0,6}$ ]] ||
  fail "invalid resource requirements for LXC $vmid"
required_cores="${fields[0]#*=}"
required_memory="${fields[1]#*=}"
required_disk="${fields[2]#*=}"

source "$script_dir/resource-config.sh" || exit 1
forge_read_resource_config "$vmid" || exit 1
required_bytes=$((required_disk * 1073741824))

status=sufficient
if (( cores < required_cores || memory < required_memory || disk_bytes < required_bytes )); then
  status=insufficient
fi
printf 'resources=%s vmid=%s current_cores=%s required_cores=%s current_memory_mb=%s required_memory_mb=%s current_disk=%s current_disk_bytes=%s required_disk_gib=%s\n' \
  "$status" "$vmid" "$cores" "$required_cores" "$memory" "$required_memory" "$disk" "$disk_bytes" "$required_disk"
