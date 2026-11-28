#!/bin/bash
# Shared read-only inspection of configured LXC resources. Source only from
# runtime-guarded internal resource helpers; never use guest text as shell code.
forge_read_resource_config() {
  local vmid="$1" config rootfs option
  local -a options=()
  # Outputs: cores, memory (MiB), disk, disk_bytes and root_volume.
  root_volume=""
  config="$(pct config "$vmid" --current 1)" || { printf 'ERROR: %s\n' "cannot read configuration of LXC $vmid" >&2; return 1; }
  cores="$(sed -n 's/^cores:[[:space:]]*//p' <<< "$config")"
  memory="$(sed -n 's/^memory:[[:space:]]*//p' <<< "$config")"
  rootfs="$(sed -n 's/^rootfs:[[:space:]]*//p' <<< "$config")"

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
