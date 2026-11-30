#!/bin/bash
# Shared host capacity checks. Callers invoke these only for actual increases
# and before any mutation. No resource changes or authorization here.
forge_check_host_cpu_capacity() {
  local vmid="$1" requested="$2" host_cores
  host_cores="$(getconf _NPROCESSORS_ONLN)" || {
    printf 'ERROR: cannot read host CPU count\n' >&2
    return 1
  }
  [[ "$host_cores" =~ ^[1-9][0-9]{0,6}$ ]] || {
    printf 'ERROR: invalid host CPU count\n' >&2
    return 1
  }
  (( requested <= host_cores )) || {
    printf 'ERROR: LXC %s requested %s cores exceeds %s host CPUs\n' "$vmid" "$requested" "$host_cores" >&2
    return 1
  }
}

forge_check_host_memory_capacity() {
  local vmid="$1" delta_mb="$2" min_host_free="$3" host_available_kb
  host_available_kb="$(awk '/^MemAvailable:/ { print $2; exit }' /proc/meminfo)" || {
    printf 'ERROR: cannot read host available memory\n' >&2
    return 1
  }
  [[ "$host_available_kb" =~ ^[0-9]{1,15}$ ]] || {
    printf 'ERROR: invalid host available memory\n' >&2
    return 1
  }
  (( 10#$host_available_kb >= (delta_mb + min_host_free) * 1024 )) || {
    printf 'ERROR: LXC %s needs an additional %s MiB; host available memory would fall below %s MiB\n' \
      "$vmid" "$delta_mb" "$min_host_free" >&2
    return 1
  }
}
