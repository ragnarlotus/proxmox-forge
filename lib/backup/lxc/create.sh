#!/bin/bash
# Description: Creates one synchronous LXC backup using the applicable Proxmox backup policy and returns the exact created recovery volume.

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

list_backup_volumes() {
  local storage="$1"
  local output result line volume

  output="$(LC_ALL=C pvesm list "$storage" --vmid "$vmid" --content backup 2>&1)"
  result=$?

  if (( result != 0 )); then
    printf '%s\n' "$output" >&2
    return "$result"
  fi

  while IFS= read -r line; do
    read -r volume _ <<<"$line"

    case "${volume:-}" in
      "$storage":*) printf '%s\n' "$volume" ;;
    esac
  done <<<"$output" | LC_ALL=C sort -u
}

[[ $# -eq 1 ]] || fail "usage: create.sh VMID"
vmid="$1"
[[ "$vmid" =~ ^[0-9]+$ ]] || fail "VMID must be numeric"

for command_name in vzdump pvesh pvesm python3 hostname; do
  command -v "$command_name" >/dev/null 2>&1 || fail "$command_name is not available"
done

[[ -f "/etc/pve/lxc/${vmid}.conf" ]] || fail "LXC $vmid does not exist on this Proxmox host"

node="$(hostname -s)" || fail "could not determine local Proxmox node name"
[[ -n "$node" ]] || fail "local Proxmox node name is empty"

jobs_json="$(pvesh get /cluster/backup --output-format json)" || \
  fail "could not read Proxmox backup jobs through pvesh"

usage_text="$(vzdump help 2>&1)" || fail "could not read vzdump CLI usage"

script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || fail "could not resolve backup helper directory"
mapfile -d '' -t fields < <(
  USAGE_TEXT="$usage_text" python3 "$script_dir/../backup-jobs.py" plan "$node" "$vmid" <<< "$jobs_json"
)

(( ${#fields[@]} >= 3 )) || fail "backup policy returned no execution parameters"
(( (${#fields[@]} - 1) % 2 == 0 )) || fail "backup policy returned malformed execution parameters"

storage="${fields[0]}"
command=(vzdump "$vmid")

for ((i = 1; i < ${#fields[@]}; i += 2)); do
  command+=("${fields[i]}" "${fields[i + 1]}")
done

before_backups="$(list_backup_volumes "$storage")" || \
  fail "could not list existing backups for LXC $vmid on storage $storage"

# Capture the live vzdump stream while retaining its reported archive path.
# The global Proxmox lock can delay this command while other jobs create
# backups, so a before/after inventory diff is not sufficient.
vzdump_output="$(mktemp)" || fail "cannot create temporary vzdump output capture"
trap 'rm -f -- "$vzdump_output"' EXIT
"${command[@]}" 2>&1 | tee "$vzdump_output"
capture_results=("${PIPESTATUS[@]}")
create_result="${capture_results[0]}"
(( capture_results[1] == 0 )) || fail "could not capture vzdump output for recovery identification"

if (( create_result != 0 )); then
  printf 'ERROR: Proxmox vzdump backup failed for LXC %s (exit code: %s)\n' \
    "$vmid" "$create_result" >&2
  exit "$create_result"
fi

after_backups="$(list_backup_volumes "$storage")" || \
  fail "backup succeeded but available backups could not be listed afterwards"

declare -A existing=()
while IFS= read -r volume; do
  [[ -n "$volume" ]] && existing["$volume"]=1
done <<<"$before_backups"

new_backups=()
while IFS= read -r volume; do
  [[ -n "$volume" ]] || continue
  [[ -n "${existing[$volume]+x}" ]] || new_backups+=("$volume")
done <<<"$after_backups"

# File-based vzdump backups report the actual archive path. Match it to
# a newly listed pvesm volume rather than picking the newest volume, since a
# scheduled job may have completed while this vzdump waited for the lock.
mapfile -t created_paths < <(
  LC_ALL=C sed -nE "s/^INFO: creating vzdump archive '(.+)'$/\\1/p" "$vzdump_output"
)
if (( ${#created_paths[@]} > 1 )); then
  fail "vzdump reported multiple created archives; recovery volume is ambiguous"
fi

backup_volume=""
if (( ${#created_paths[@]} == 1 )); then
  matches=()
  for volume in "${new_backups[@]}"; do
    volume_path="$(pvesm path "$volume")" ||
      fail "could not resolve created backup volume $volume"
    [[ "$volume_path" == "${created_paths[0]}" ]] && matches+=("$volume")
  done
  if (( ${#matches[@]} != 1 )); then
    fail "vzdump archive does not uniquely match a newly listed backup (new volumes: ${#new_backups[@]}, matches: ${#matches[@]})"
  fi
  backup_volume="${matches[0]}"
elif (( ${#new_backups[@]} == 1 )); then
  # Non-file backup providers may not report a local archive path.
  backup_volume="${new_backups[0]}"
else
  fail "backup task succeeded but the exact created recovery volume could not be identified (new volumes: ${#new_backups[@]})"
fi

printf 'backup=success vmid=%s storage=%s volume=%s\n' \
  "$vmid" "$storage" "$backup_volume"
