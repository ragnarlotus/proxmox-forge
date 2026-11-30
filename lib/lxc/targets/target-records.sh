#!/bin/bash
# Shared read-only identity collection and policy classification. Source
# only from guarded components. Snapshot records are data, never shell code.

forge_lxc_error() { printf 'ERROR: %s\n' "$*" >&2; return 1; }

forge_lxc_read_config() {
  local vmid="$1" file line name="" template=false
  [[ "$vmid" =~ ^[1-9][0-9]*$ ]] || return 1
  file="/etc/pve/lxc/$vmid.conf"
  [[ -f "$file" && -r "$file" ]] || { forge_lxc_error "LXC configuration is unavailable: $file"; return 1; }
  while IFS= read -r line || [[ -n "$line" ]]; do
    if [[ -z "$name" && "$line" =~ ^hostname:[[:space:]]*(.*)$ ]]; then
      name="${BASH_REMATCH[1]}"
    fi
    if [[ "$line" =~ ^template:[[:space:]]*1([[:space:]]|$) ]]; then
      template=true
    fi
  done < "$file" || return 1
  [[ "$name" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] ||
    { forge_lxc_error "invalid hostname for LXC $vmid"; return 1; }
  printf '%s %s\n' "$name" "$template"
}

forge_lxc_read_target() {
  local vmid="$1" config name template state
  config="${2:-}"
  if [[ -z "$config" ]]; then
    config="$(forge_lxc_read_config "$vmid")" || return 1
  fi
  read -r name template <<< "$config"
  state="$(pct status "$vmid")" || { forge_lxc_error "could not read state for LXC $vmid"; return 1; }
  state="${state#status: }"
  [[ "$state" == running || "$state" == stopped ]] ||
    { forge_lxc_error "unsupported state for LXC $vmid: $state"; return 1; }
  printf 'type=lxc vmid=%s name=%s state=%s template=%s\n' "$vmid" "$name" "$state" "$template"
}

forge_lxc_config_ids() {
  local file id
  [[ -d /etc/pve/lxc ]] || { forge_lxc_error "Proxmox LXC inventory directory is unavailable"; return 1; }
  # Preserve the existing glob order for automatic updates.
  for file in /etc/pve/lxc/*.conf; do
    [[ -e "$file" ]] || continue
    id="${file##*/}"; id="${id%.conf}"
    [[ "$id" =~ ^[1-9][0-9]*$ ]] || { forge_lxc_error "invalid LXC config filename: $file"; return 1; }
    printf '%s\n' "$id"
  done
}

forge_lxc_collect_inventory() {
  local ids id record
  ids="$(forge_lxc_config_ids)" || return 1
  while IFS= read -r id; do
    [[ -n "$id" ]] || continue
    record="$(forge_lxc_read_target "$id")" || return 1
    printf '%s\n' "$record"
  done <<< "$ids"
}

forge_lxc_resolve_live() {
  local target="$1" ids id config name template found="" found_config=""
  local -a matches=()
  if [[ "$target" =~ ^[0-9]+$ ]]; then
    forge_lxc_read_target "$target"
    return $?
  fi
  ids="$(forge_lxc_config_ids)" || return 1
  while IFS= read -r id; do
    [[ -n "$id" ]] || continue
    config="$(forge_lxc_read_config "$id")" || return 1
    read -r name template <<< "$config"
    [[ "$name" == "$target" ]] || continue
    matches+=("$id")
    found="$id"; found_config="$config"
  done <<< "$ids"
  case "${#matches[@]}" in
    0) forge_lxc_error "no LXC exists with exact name '$target'" ;;
    1) forge_lxc_read_target "$found" "$found_config" ;;
    *) forge_lxc_error "LXC name '$target' is ambiguous; exact matches: VMIDs ${matches[*]}" ;;
  esac
}

# The CLI and its children share the same validated record format.
forge_lxc_parse_record() {
  local pattern='^type=lxc vmid=([1-9][0-9]*) name=([A-Za-z0-9][A-Za-z0-9_.-]*) state=(running|stopped) template=(true|false)$'
  [[ "$1" =~ $pattern ]] || return 1
  LXC_ID="${BASH_REMATCH[1]}" LXC_NAME="${BASH_REMATCH[2]}" LXC_STATE="${BASH_REMATCH[3]}" LXC_TEMPLATE="${BASH_REMATCH[4]}"
}

forge_lxc_load_snapshot() {
  local row
  declare -ga FORGE_INVENTORY_IDS=()
  declare -gA FORGE_INVENTORY_RECORDS=() FORGE_INVENTORY_NAMES=()
  while IFS= read -r row; do
    [[ -n "$row" ]] || continue
    forge_lxc_parse_record "$row" || return 1
    [[ -z "${FORGE_INVENTORY_RECORDS[$LXC_ID]+x}" ]] || return 1
    FORGE_INVENTORY_IDS+=("$LXC_ID")
    FORGE_INVENTORY_RECORDS[$LXC_ID]="$row"
    FORGE_INVENTORY_NAMES[$LXC_ID]="$LXC_NAME"
  done <<< "$1"
}

forge_lxc_resolve_snapshot() {
  local target="$1" id
  local -a matches=()
  if [[ "$target" =~ ^[0-9]+$ ]]; then
    [[ "$target" =~ ^[1-9][0-9]*$ && -n "${FORGE_INVENTORY_RECORDS[$target]+x}" ]] ||
      { forge_lxc_error "no LXC exists with exact VMID '$target'"; return 1; }
    printf '%s\n' "${FORGE_INVENTORY_RECORDS[$target]}"
    return 0
  fi
  for id in "${FORGE_INVENTORY_IDS[@]}"; do
    [[ "${FORGE_INVENTORY_NAMES[$id]}" != "$target" ]] || matches+=("$id")
  done
  case "${#matches[@]}" in
    0) forge_lxc_error "no LXC exists with exact name '$target'" ;;
    1) printf '%s\n' "${FORGE_INVENTORY_RECORDS[${matches[0]}]}" ;;
    *) forge_lxc_error "LXC name '$target' is ambiguous; exact matches: VMIDs ${matches[*]}" ;;
  esac
}

forge_lxc_load_run_snapshot() {
  local line snapshot="" complete=0
  [[ -r "${FORGE_LOCK_FILE:-}" ]] || return 1
  while IFS= read -r line; do
    case "$line" in
      $'meta\tlxc_inventory_complete\ttrue') ((complete+=1)) ;;
      $'inventory\t'*) snapshot+="${line#*$'\t'}"$'\n' ;;
    esac
  done < "$FORGE_LOCK_FILE"
  (( complete == 1 )) || return 1
  forge_lxc_load_snapshot "$snapshot"
}

# Apply the same precedence for both selection and reporting. The optional
# third argument is a canonical numeric scheduled allowlist (including empty).
forge_lxc_policy() {
  local update_stopped="$1" exclusions="$2"
  if [[ "$LXC_TEMPLATE" == true ]]; then
    printf 'template\n'
  elif [[ "$LXC_STATE" == stopped && "$update_stopped" != true ]]; then
    printf 'stopped\n'
  elif lxc_is_excluded "$LXC_ID" "$LXC_NAME" "$exclusions"; then
    printf 'excluded\n'
  elif [[ $# == 3 ]] && ! lxc_is_scheduled "$LXC_ID" "$3"; then
    printf 'scheduled_not_authorized\n'
  else
    printf 'eligible\n'
  fi
}
