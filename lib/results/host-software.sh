#!/bin/bash
# Read-only local Proxmox host software facts for the final results.
# Never execute an updater, guess a version, or change host state.

forge_host_software() {
  local reboot_helper="${1:-}" pve_output="" os_id="" os_version=""
  local running="" reboot_record="" installed="" value
  local record_pattern='^reboot_required=(yes|no|unknown) type=host marker=(yes|no) kernel_update=(yes|no|unknown) running_kernel=([^[:space:]]+) latest_installed_kernel=([^[:space:]]+)$'
  local -a facts=()

  # Proxmox reports the version of the installed pve-manager package.
  if command -v pveversion >/dev/null 2>&1; then
    pve_output="$(pveversion 2>/dev/null)" || pve_output=""
    if [[ "$pve_output" =~ ^pve-manager/([0-9][A-Za-z0-9.+~:-]*)/ ]]; then
      facts+=("Proxmox VE ${BASH_REMATCH[1]}")
    fi
  fi

  # Read ID and VERSION_ID as data, never source an OS-supplied shell file.
  if [[ -r /etc/os-release ]]; then
    os_id="$(sed -n 's/^ID=//p' /etc/os-release | head -n 1)"
    os_version="$(sed -n 's/^VERSION_ID=//p' /etc/os-release | head -n 1)"
    os_id="${os_id#\"}"; os_id="${os_id%\"}"
    os_version="${os_version#\"}"; os_version="${os_version%\"}"
    if [[ "$os_id" == debian && "$os_version" =~ ^[0-9]+(\.[0-9]+)*$ ]]; then
      facts+=("Debian $os_version")
    fi
  fi

  # The successful postflight already observed both kernel versions. An
  # explicitly supplied empty record represents an unsuccessful observation.
  # Only the failure path before postflight needs its own kernel inventory.
  if (( $# >= 2 )); then
    reboot_record="$2"
  elif [[ -r "$reboot_helper" ]]; then
    reboot_record="$(bash "$reboot_helper" host 2>/dev/null)" || reboot_record=""
  fi
  if [[ "$reboot_record" =~ $record_pattern ]]; then
    running="${BASH_REMATCH[4]}"
    installed="${BASH_REMATCH[5]}"
  elif command -v uname >/dev/null 2>&1; then
    # Preserve independently verifiable running-kernel facts if the detector fails.
    running="$(uname -r 2>/dev/null)" || running=""
  fi
  if [[ "$running" =~ ^[0-9][A-Za-z0-9._+~:-]*-pve$ ]]; then
    facts+=("Kernel running $running")
    # The newest installed kernel need not be the kernel selected for next boot.
    if [[ "$installed" =~ ^[0-9][A-Za-z0-9._+~:-]*-pve$ && "$installed" != "$running" ]]; then
      facts+=("Latest installed kernel $installed")
    fi
  fi

  if (("${#facts[@]}" == 0)); then
    return 0
  fi
  local joined=""
  for value in "${facts[@]}"; do
    [[ -z "$joined" ]] || joined+="; "
    joined+="$value"
  done
  printf '%s\n' "$joined"
}
