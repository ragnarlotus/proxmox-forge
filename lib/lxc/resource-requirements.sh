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
[[ $# -eq 1 && "$1" =~ ^[1-9][0-9]*$ ]] || fail "usage: resource-requirements.sh VMID"
vmid="$1"
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1

defaults="$(bash "$script_dir/community-resources.sh" "$vmid")"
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

config="$(pct config "$vmid" --current 1)" || fail "cannot read configuration of LXC $vmid"
cores="$(sed -n 's/^cores:[[:space:]]*//p' <<< "$config")"
memory="$(sed -n 's/^memory:[[:space:]]*//p' <<< "$config")"
rootfs="$(sed -n 's/^rootfs:[[:space:]]*//p' <<< "$config")"

# Proxmox allows all available cores when no explicit core count is set.
# Measure the guest's available CPU count in that case, rather than inventing
# a limit. The default configured memory is 512 MiB (pct.conf).
if [[ -z "$cores" ]]; then
  cores="$(pct exec "$vmid" -- nproc </dev/null 200>&-)" ||
    fail "cannot read available CPU count for LXC $vmid"
fi
memory="${memory:-512}"
[[ "$cores" =~ ^[1-9][0-9]{0,6}$ && "$memory" =~ ^[1-9][0-9]{0,6}$ ]] ||
  fail "invalid CPU or RAM configuration of LXC $vmid"

# Only the root volume's configured total capacity counts. Bind mounts,
# additional volumes, filesystem occupation and free bytes are irrelevant.
[[ -n "$rootfs" && "$rootfs" != *$'\n'* ]] ||
  fail "missing or ambiguous rootfs configuration of LXC $vmid"
disk=""
IFS=',' read -r -a options <<< "$rootfs"
for option in "${options[@]:1}"; do
  if [[ "$option" == size=* ]]; then
    [[ -z "$disk" ]] || fail "ambiguous rootfs size for LXC $vmid"
    disk="${option#size=}"
  fi
done
[[ "$disk" =~ ^[0-9]{1,12}([.][0-9]{1,6})?[KMGT]?$ ]] ||
  fail "unknown rootfs size for LXC $vmid"
disk_bytes="$(LC_ALL=C numfmt --from=iec --round=down -- "$disk")" ||
  fail "cannot convert rootfs size for LXC $vmid"
[[ "$disk_bytes" =~ ^[1-9][0-9]{0,17}$ ]] ||
  fail "invalid rootfs capacity for LXC $vmid"
required_bytes=$((required_disk * 1073741824))

status=sufficient
if (( cores < required_cores || memory < required_memory || disk_bytes < required_bytes )); then
  status=insufficient
fi
printf 'resources=%s vmid=%s current_cores=%s required_cores=%s current_memory_mb=%s required_memory_mb=%s current_disk=%s current_disk_bytes=%s required_disk_gib=%s\n' \
  "$status" "$vmid" "$cores" "$required_cores" "$memory" "$required_memory" "$disk" "$disk_bytes" "$required_disk"
