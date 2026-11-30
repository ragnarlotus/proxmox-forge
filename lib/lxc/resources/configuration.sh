#!/bin/bash
# Shared read-only inspection of configured LXC resources. Source only from
# runtime-guarded internal resource helpers; never use guest text as shell code.
# Read explicit limits without guessing defaults. Missing fields remain empty
# for temporary changes, which must be able to restore the exact original.
# Outputs: cores, memory (MiB), rootfs.
forge_read_explicit_resource_config() {
  local vmid="$1" config line
  local seen_cores=false seen_memory=false seen_rootfs=false
  config="$(pct config "$vmid" --current 1)" || { printf 'ERROR: %s\n' "cannot read configuration of LXC $vmid" >&2; return 1; }
  cores="" memory="" rootfs=""
  while IFS= read -r line; do
    if [[ "$line" =~ ^cores:[[:space:]]*(.*)$ ]]; then
      if [[ "$seen_cores" == true ]]; then
        printf 'ERROR: ambiguous CPU configuration of LXC %s\n' "$vmid" >&2
        return 1
      fi
      seen_cores=true
      cores="${BASH_REMATCH[1]}"
    elif [[ "$line" =~ ^memory:[[:space:]]*(.*)$ ]]; then
      if [[ "$seen_memory" == true ]]; then
        printf 'ERROR: ambiguous RAM configuration of LXC %s\n' "$vmid" >&2
        return 1
      fi
      seen_memory=true
      memory="${BASH_REMATCH[1]}"
    elif [[ "$line" =~ ^rootfs:[[:space:]]*(.*)$ ]]; then
      # Full inspection rejects ambiguous rootfs; temporary CPU/RAM reading
      # deliberately does not require a valid root volume.
      if [[ "$seen_rootfs" == true ]]; then
        rootfs+=$'\n'
      fi
      seen_rootfs=true
      rootfs+="${BASH_REMATCH[1]}"
    fi
  done <<< "$config"
  if [[ ( -n "$cores" && ! "$cores" =~ ^[1-9][0-9]{0,6}$ ) ||
        ( -n "$memory" && ! "$memory" =~ ^[1-9][0-9]{0,6}$ ) ]]; then
    printf 'ERROR: invalid CPU or RAM configuration of LXC %s\n' "$vmid" >&2
    return 1
  fi
  return 0
}

forge_read_resource_config() {
  local vmid="$1" rootfs option
  local -a options=()
  # Outputs: cores, memory (MiB), disk, disk_bytes and root_volume.
  root_volume=""
  forge_read_explicit_resource_config "$vmid" || return 1

  # Proxmox allows all available cores when no explicit core count is set.
  # Measure the guest's available CPU count in that case, rather than inventing
  # a limit. The default configured memory is 512 MiB (pct.conf).
  if [[ -z "$cores" ]]; then
    cores="$(pct exec "$vmid" -- nproc </dev/null 200>&-)" || { printf 'ERROR: %s\n' "cannot read available CPU count for LXC $vmid" >&2; return 1; }
  fi
  memory="${memory:-512}"
  [[ "$cores" =~ ^[1-9][0-9]{0,6}$ && "$memory" =~ ^[1-9][0-9]{0,6}$ ]] || { printf 'ERROR: %s\n' "invalid CPU or RAM configuration of LXC $vmid" >&2; return 1; }

  # Only the root volume's configured total capacity counts. Bind mounts,
  # additional volumes, filesystem occupation and free bytes are irrelevant.
  [[ -n "$rootfs" && "$rootfs" != *$'\n'* ]] || { printf 'ERROR: %s\n' "missing or ambiguous rootfs configuration of LXC $vmid" >&2; return 1; }
  disk=""
  IFS=',' read -r -a options <<< "$rootfs"
  for option in "${options[@]:1}"; do
    if [[ "$option" == size=* ]]; then
      [[ -z "$disk" ]] || { printf 'ERROR: %s\n' "ambiguous rootfs size for LXC $vmid" >&2; return 1; }
      disk="${option#size=}"
    fi
  done
  [[ "$disk" =~ ^[0-9]{1,12}([.][0-9]{1,6})?[KMGT]?$ ]] || { printf 'ERROR: %s\n' "unknown rootfs size for LXC $vmid" >&2; return 1; }
  disk_bytes="$(LC_ALL=C numfmt --from=iec --round=down -- "$disk")" || { printf 'ERROR: %s\n' "cannot convert rootfs size for LXC $vmid" >&2; return 1; }
  [[ "$disk_bytes" =~ ^[1-9][0-9]{0,17}$ ]] || { printf 'ERROR: %s\n' "invalid rootfs capacity for LXC $vmid" >&2; return 1; }
  root_volume="${options[0]#volume=}"
}
