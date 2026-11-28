#!/bin/bash
# Apply only explicitly authorized permanent increases. The caller owns the
# recovery boundary and is responsible for an applicable authorization record.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] || {
  printf 'ERROR: this Forge component is internal; run it through the forge CLI\n' >&2
  exit 1
}
bash "$FORGE_RUNTIME_GUARD" || exit 1
mutation_started=false
fail() {
  printf 'ERROR: %s\n' "$*" >&2
  # The update workflow distinguishes preflight refusal from a potentially
  # partial mutation, which must be recovered from its same-run backup.
  if [[ "$mutation_started" == true ]]; then exit 3; fi
  exit 1
}

[[ $# -eq 8 ]] ||
  fail "usage: permanent-resources.sh VMID REQUIRED_CORES REQUIRED_RAM_MB REQUIRED_DISK_GIB APPROVED_CORES APPROVED_RAM_MB APPROVED_DISK_GIB MIN_HOST_FREE_MB"
vmid="$1"
required_cores="$2" required_memory="$3" required_disk="$4"
approved_cores="$5" approved_memory="$6" approved_disk="$7"
min_host_free="$8"
[[ "$vmid" =~ ^[1-9][0-9]*$ ]] || fail "invalid VMID"
[[ "${FORGE_LXC_BACKUP_PREFLIGHT_OK:-}" == true ]] ||
  fail "LXC recovery preflight was not completed"
for value in "$required_cores" "$required_memory" "$required_disk" "$min_host_free"; do
  [[ "$value" =~ ^[1-9][0-9]{0,6}$ ]] || fail "invalid required resource value"
done
for pair in "$approved_cores:$required_cores" "$approved_memory:$required_memory" "$approved_disk:$required_disk"; do
  [[ "${pair%%:*}" == 0 || "${pair%%:*}" == "${pair#*:}" ]] ||
    fail "approved value must be zero or the exact authorized requirement"
done
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
source "$script_dir/resource-config.sh" || exit 1
forge_read_resource_config "$vmid" || exit 1
required_bytes=$((required_disk * 1073741824))
set_cores=0 set_memory=0 set_disk=0

# Recheck live configuration; an externally increased value must never be
# reduced, while a new deficit outside the approval must block the update.
if (( cores < required_cores )); then
  (( approved_cores == required_cores )) || fail "LXC $vmid CPU deficit is not authorized"
  set_cores="$required_cores"
  host_cores="$(getconf _NPROCESSORS_ONLN)" || fail "cannot read host CPU count"
  [[ "$host_cores" =~ ^[1-9][0-9]*$ ]] || fail "invalid host CPU count"
  (( set_cores <= host_cores )) || fail "LXC $vmid requested CPU count exceeds host CPUs"
fi
if (( memory < required_memory )); then
  (( approved_memory == required_memory )) || fail "LXC $vmid memory deficit is not authorized"
  set_memory="$required_memory"
  host_available="$(awk '/^MemAvailable:/ { print $2; exit }' /proc/meminfo)" ||
    fail "cannot read host available memory"
  [[ "$host_available" =~ ^[0-9]{1,15}$ ]] || fail "invalid host available memory"
  delta=$((set_memory - memory))
  (( host_available >= (delta + min_host_free) * 1024 )) ||
    fail "LXC $vmid needs $delta additional MiB; insufficient host memory"
fi
if (( disk_bytes < required_bytes )); then
  (( approved_disk == required_disk )) || fail "LXC $vmid rootfs deficit is not authorized"
  set_disk="$required_disk"
  [[ "$root_volume" =~ ^([A-Za-z0-9][A-Za-z0-9_.-]*):[^,[:space:]]+$ ]] ||
    fail "LXC $vmid rootfs is not a storage-backed volume"
  storage="${BASH_REMATCH[1]}"
  node="$(hostname -s)" || fail "cannot read Proxmox node name"
  [[ "$node" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || fail "invalid Proxmox node name"
  storage_info="$(pvesh get "/nodes/$node/storage/$storage/status" --output-format json)" ||
    fail "cannot inspect storage $storage"
  available="$(python3 -c '
import json, sys
try:
    data = json.load(sys.stdin)
    if not isinstance(data, dict) or data.get("active") not in (1, True, "1") or data.get("enabled") not in (1, True, "1"):
        raise ValueError("storage is not active and enabled")
    available = data["avail"]
    if type(available) is not int or not 0 <= available < 10**18:
        raise ValueError("invalid available capacity")
    print(available)
except (ValueError, KeyError, TypeError) as exc:
    sys.exit(str(exc))
' <<< "$storage_info")" || fail "cannot validate available space on storage $storage"
  (( available >= required_bytes - disk_bytes )) ||
    fail "LXC $vmid needs additional rootfs space; insufficient capacity on $storage"
fi

if (( set_cores == 0 && set_memory == 0 && set_disk == 0 )); then
  printf 'permanent_resources=unchanged vmid=%s reason=limits_already_sufficient\n' "$vmid"
  exit 0
fi

# Validate every required resource before any change. A resize uses an
# absolute size, never a relative addition; Proxmox rejects shrinking.
# No rollback of disk size is attempted by this helper. On partial failure
# the calling workflow must stop updates and handle backup recovery.
options=()
(( set_cores == 0 )) || options+=(--cores "$set_cores")
(( set_memory == 0 )) || options+=(--memory "$set_memory")
if (( ${#options[@]} )); then
  mutation_started=true
  pct set "$vmid" "${options[@]}" </dev/null 200>&- ||
    fail "cannot apply permanent CPU/RAM increases for LXC $vmid"
  forge_read_resource_config "$vmid" || fail "cannot verify updated CPU/RAM for LXC $vmid"
  (( cores >= required_cores && memory >= required_memory )) ||
    fail "permanent CPU/RAM increases could not be verified for LXC $vmid"
fi
if (( set_disk > 0 )); then
  # Re-read the volume after CPU/RAM changes. Refuse any newly changed
  # storage location and never issue resize if capacity is already enough.
  [[ "$root_volume" == "$storage:"* ]] ||
    fail "rootfs storage changed during resource adjustment for LXC $vmid"
  if (( disk_bytes < required_bytes )); then
    mutation_started=true
    pct resize "$vmid" rootfs "${set_disk}G" </dev/null 200>&- ||
      fail "cannot expand LXC $vmid rootfs; inspect configuration and backup before retry"
  fi
fi
forge_read_resource_config "$vmid" || fail "cannot verify permanent resources for LXC $vmid"
(( cores >= required_cores && memory >= required_memory && disk_bytes >= required_bytes )) ||
  fail "permanent resource increases could not be verified for LXC $vmid"
printf 'permanent_resources=applied vmid=%s cores=%s memory_mb=%s rootfs=%s\n' \
  "$vmid" "$cores" "$memory" "$disk"
