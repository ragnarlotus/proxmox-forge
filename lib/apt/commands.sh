#!/bin/bash
# Shared APT update policy. Source only from guarded Forge workflows.
# Availability probes share the upgrade operation, but retain their own
# strict refresh, simulation, timeout and locale settings.

forge_apt_upgrade_operation() {
  if [[ "$1" == host ]]; then
    printf 'full-upgrade\n'
  elif [[ "$1" =~ ^[0-9]+$ ]]; then
    printf 'dist-upgrade\n'
  else
    return 2
  fi
}

forge_apt_run_update() {
  local target="$1" operation="$2" result label
  local -a command=(env DEBIAN_FRONTEND=noninteractive APT_LISTCHANGES_FRONTEND=none NEEDRESTART_MODE=a apt-get)

  case "$operation" in
    update) ;;
    full-upgrade|dist-upgrade|autoremove)
      command+=(-y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)
      ;;
    *) return 2 ;;
  esac
  command+=("$operation")

  if [[ "$target" == host ]]; then
    label="Proxmox host"
    "${command[@]}"
    result=$?
  elif [[ "$target" =~ ^[0-9]+$ ]]; then
    label="LXC $target"
    # Only the guest command loses Forge's active lock and caller stdin.
    pct exec "$target" -- "${command[@]}" </dev/null 200>&-
    result=$?
  else
    return 2
  fi

  if (( result != 0 )); then
    printf 'ERROR: apt-get %s failed for %s (exit code: %s)\n' \
      "$operation" "$label" "$result" >&2
  fi
  return "$result"
}

# A verified reused index is an LXC-only optimization; the guarded update entry point owns
# fingerprint validation and its reuse message. Never retry a failed stage.
forge_apt_update_packages() {
  local target="$1" reused="$2" upgrade
  upgrade="$(forge_apt_upgrade_operation "$target")" || return 2
  if [[ "$target" == host || "$reused" != true ]]; then
    forge_apt_run_update "$target" update || return $?
  fi
  forge_apt_run_update "$target" "$upgrade" || return $?
  forge_apt_run_update "$target" autoremove
}
