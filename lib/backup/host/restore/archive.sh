#!/bin/bash
# Select and validate a host backup and prepare the private extraction workspace.

normalize_dir() {
  local d="$1"
  [[ "$d" == /* && -d "$d" ]] || return 1
  if find "$d" -maxdepth 1 -type f -name '*-config-*.tar.gz' -print -quit | grep -q .; then printf '%s\n' "$d"; return; fi
  if [[ -d "$d/pve" ]] && find "$d/pve" -maxdepth 1 -type f -name '*-config-*.tar.gz' -print -quit | grep -q .; then printf '%s\n' "$d/pve"; return; fi
  printf '%s\n' "$d"
}

auto_dir() {
  local s p
  [[ -r "$read_storage" && -r "$storage_path" ]] || return 1
  s="$(bash "$read_storage" 2>/dev/null)" || return 1
  p="$(bash "$storage_path" "$s" 2>/dev/null)" || return 1
  [[ -d "$p/pve" ]] || return 1
  printf '%s/pve\n' "$p"
}

choose_dir() {
  local d
  if [[ -n "$backup_dir_input" ]]; then normalize_dir "$backup_dir_input" || fail "invalid backup directory: $backup_dir_input"; return; fi
  if d="$(auto_dir)"; then printf '%s\n' "$d"; return; fi
  printf 'No Proxmox backup storage could be resolved automatically.\n' >&2
  while true; do
    printf 'Enter the directory containing Forge host backups: ' >&2
    IFS= read -r d || fail "could not read backup directory"
    normalize_dir "$d" && return
    printf 'Invalid directory. Use an existing absolute path.\n' >&2
  done
}

choose_backup() {
  local d="$1" epoch path answer i=0
  BACKUPS=()
  printf '\nBackup directory: %s\n\nAvailable backups (newest first):\n\n' "$d" >&2
  while IFS='|' read -r epoch path; do
    [[ -n "$path" ]] || continue
    BACKUPS+=("$path"); i=$((i + 1))
    printf '  [%d] %s  %s\n' "$i" "$(date -d "@$epoch" '+%Y-%m-%d %H:%M')" "$(basename -- "$path")" >&2
  done < <(find "$d" -maxdepth 1 -type f -name '*-config-*.tar.gz' -printf '%T@|%p\n' | LC_ALL=C sort -t'|' -k1,1nr)
  (( ${#BACKUPS[@]} )) || fail "no Forge host backups found in $d"
  while true; do
    printf '\nSelect backup [1-%d] (q to quit): ' "${#BACKUPS[@]}" >&2
    IFS= read -r answer || fail "could not read backup selection"
    [[ "$answer" =~ ^[qQ]$ ]] && exit 0
    [[ "$answer" =~ ^[0-9]+$ ]] && (( answer >= 1 && answer <= ${#BACKUPS[@]} )) && { printf '%s\n' "${BACKUPS[answer-1]}"; return; }
    printf 'Invalid selection.\n' >&2
  done
}

restore_prepare_archive() {
  backup_dir=""; backup_file=""
  if [[ -n "$backup_input" && "$backup_input" == /* ]]; then
    backup_file="$backup_input"
  else
    backup_dir="$(choose_dir)"
    if [[ -n "$backup_input" ]]; then
      [[ "$backup_input" != */* ]] || fail "relative backup paths are not supported"
      backup_file="$backup_dir/$backup_input"
    else
      backup_file="$(choose_backup "$backup_dir")"
    fi
  fi
  [[ "$backup_file" == *.tar.gz && -f "$backup_file" && -r "$backup_file" ]] || fail "invalid/unreadable backup: $backup_file"
  archive_list="$(tar -tzf "$backup_file")" || fail "backup archive is not readable"
  printf '%s\n' "$archive_list" | grep -Eq '(^/|(^|/)\.\.(/|$))' && fail "backup archive contains an unsafe path"
  archive_time="$(date -r "$backup_file" '+%Y-%m-%d %H:%M')"
  printf '\nSelected backup:\n  Date: %s\n  File: %s\n' "$archive_time" "$backup_file"
  workspace="$(mktemp -d /root/proxmox-forge-host-restore.XXXXXX)" || fail "could not create restore workspace"
  tar -xzf "$backup_file" -C "$workspace" || fail "could not extract backup"
  [[ -d "$workspace/etc" || -d "$workspace/root" || -d "$workspace/var/lib/pve-cluster" || -d "$workspace/usr/local/bin" ]] || fail "unrecognized Forge host backup layout"
}
