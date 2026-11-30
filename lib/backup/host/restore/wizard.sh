#!/bin/bash
# Restore options, subject selection, confirmation and final presentation.

help() {
  cat <<'HELP'
Forge Proxmox Host Restore

Usage: restore.sh [OPTIONS]

Options:
  -h, --help                 Show this help and exit.
  --backup FILE_OR_PATH      Preselect a backup. Bare names are resolved inside
                             the detected/passed backup directory; absolute paths
                             are used directly.
  --backup-dir DIRECTORY     Directory containing host backups. If omitted, Forge
                             tries the Proxmox backup storage + /pve and otherwise
                             asks for the path.
  --dry-run                  Validate and run the interactive plan without writes.

With no parameters, the script shows the parameter summary and starts the wizard.
Backups are listed newest first with dates in YYYY-MM-DD HH:MM format.

Restore subjects:
   0  ALL standard subjects (excludes Proxmox cluster state)
   1  Proxmox configuration
   2  Network
   3  Storage & mounts
   4  APT repositories & custom configuration
   5  Forge configuration and custom scripts
   6  Custom services & schedules
   7  Host security
   8  System tuning
   9  Local users & authentication
  10  Root SSH & credentials
  11  Root shell & editor configuration
  12  Root application configuration & state
  13  Proxmox cluster state (ADVANCED; config.db recovery)
  14  Local executables (/usr/local/bin)

Notes:
  - Restore is manual/selective, never automatic after update failure, and never
    creates another backup before restoring.
  - Network and local authentication require explicit confirmation.
  - Granular Proxmox restore excludes pmxcfs private identity/secrets. Full pmxcfs
    recovery uses subject 13 instead and supersedes subject 1.
  - Cluster-state recovery is for a lost-node recovery scenario. Forge refuses it
    while guests are running or on a detected multi-node cluster, stops pve-cluster,
    replaces config.db with mode 0600, and leaves the host requiring reboot.
  - Package-generated caches/state and transient pmxcfs status files are excluded.

Examples:
  restore.sh
  restore.sh --backup-dir /mnt/tomasz/backups/pve
  restore.sh --backup bv-config-2026-09-26_03-00-02.tar.gz
  restore.sh --backup /mnt/tomasz/backups/pve/bv-config-2026-09-26_03-00-02.tar.gz
  restore.sh --dry-run
HELP
}

restore_parse_options() {
  backup_input=""; backup_dir_input=""; dry_run=false; original_argc=$#
  while (( $# )); do
    case "$1" in
      -h|--help) help; exit 0 ;;
      --backup) [[ $# -ge 2 ]] || fail "--backup requires FILE_OR_PATH"; backup_input="$2"; shift 2 ;;
      --backup-dir) [[ $# -ge 2 ]] || fail "--backup-dir requires DIRECTORY"; backup_dir_input="$2"; shift 2 ;;
      --dry-run) dry_run=true; shift ;;
      *) fail "unknown option '$1' (use --help)" ;;
    esac
  done
  if (( original_argc == 0 )); then
    printf 'Parameters: [--backup FILE_OR_PATH] [--backup-dir DIRECTORY] [--dry-run] [-h|--help]\n'
    printf 'No parameters supplied: starting the interactive restore wizard. Use --help for details.\n\n'
  fi
}

subject_name() {
  case "$1" in
    1) echo 'Proxmox configuration';; 2) echo 'Network';; 3) echo 'Storage & mounts';;
    4) echo 'APT repositories & custom configuration';; 5) echo 'Forge configuration and custom scripts';;
    6) echo 'Custom services & schedules';; 7) echo 'Host security';; 8) echo 'System tuning';;
    9) echo 'Local users & authentication';; 10) echo 'Root SSH & credentials';;
    11) echo 'Root shell & editor configuration';; 12) echo 'Root application configuration & state';;
    13) echo 'Proxmox cluster state (ADVANCED)';; 14) echo 'Local executables (/usr/local/bin)';;
  esac
}

choose_subjects() {
  local a t valid
  declare -gA SELECTED=()
  while true; do
    cat <<'MENU'

What do you want to restore?

   [0] ALL standard subjects (excludes Proxmox cluster state)
   [1] Proxmox configuration
   [2] Network
   [3] Storage & mounts
   [4] APT repositories & custom configuration
   [5] Forge configuration and custom scripts
   [6] Custom services & schedules
   [7] Host security
   [8] System tuning
   [9] Local users & authentication
  [10] Root SSH & credentials
  [11] Root shell & editor configuration
  [12] Root application configuration & state
  [13] Proxmox cluster state (ADVANCED; alternate to subject 1)
  [14] Local executables (/usr/local/bin)
MENU
    printf '\nSelection (comma-separated): '; IFS= read -r a || fail "could not read restore selection"
    a="${a//[[:space:]]/}"; [[ -n "$a" ]] || continue; SELECTED=()
    if [[ "$a" == 0 ]]; then for t in {1..12} 14; do SELECTED[$t]=1; done; break; fi
    IFS=',' read -r -a tokens <<<"$a"; valid=true
    for t in "${tokens[@]}"; do [[ "$t" =~ ^([1-9]|1[0-4])$ ]] && SELECTED[$t]=1 || { valid=false; break; }; done
    [[ "$valid" == true && ${#SELECTED[@]} -gt 0 ]] && break
    printf 'Invalid selection.\n' >&2
  done
  if [[ -n "${SELECTED[13]+x}" && -n "${SELECTED[1]+x}" ]]; then unset 'SELECTED[1]'; printf 'Cluster state selected: granular Proxmox configuration deselected.\n'; fi
}

restore_confirm_plan() {

  printf '\nRestore plan:\n'; for n in $(printf '%s\n' "${!SELECTED[@]}" | sort -n); do printf '  - %s\n' "$(subject_name "$n")"; done
  [[ "$dry_run" == true ]] && printf '  - DRY RUN: no changes will be written\n'
  printf '\nContinue with this restore plan? [yes/no]: '; IFS= read -r answer || fail "could not read confirmation"
  [[ "$answer" == yes ]] || { printf 'Restore cancelled.\n'; exit 0; }
}

restore_summary() {
printf '\n=== Restore summary ===\nBackup: %s (%s)\n' "$backup_file" "$archive_time"; [[ "$dry_run" == true ]] && printf 'Mode: DRY RUN\n'
printf '\nRestored/planned:\n'; (( ${#RESTORED[@]} )) && printf '  - %s\n' "${RESTORED[@]}" || printf '  - none\n'
if (( ${#SKIPPED[@]} )); then printf '\nSkipped:\n'; printf '  - %s\n' "${SKIPPED[@]}"; fi
if (( ${#WARNINGS[@]} )); then printf '\nReview:\n'; printf '  - %s\n' "${WARNINGS[@]}"; fi
cat <<'NEXT'

Post-restore checks:
  1. Review Proxmox storage and Datacenter configuration.
  2. Verify VM/LXC configuration and referenced storage/mount paths.
  3. If network files were restored, verify interface names before reboot.
  4. Review restored custom systemd services and enable/start only those required.
  5. Review APT repositories before the next package operation.
NEXT
[[ "$cluster_state_restored" == true ]] && printf '  6. Cluster state restored: verify hostname/hosts and reboot before normal Proxmox operation.\n'
[[ "$cluster_state_restored" != true && "$reboot_required" == true ]] && printf '  6. A reboot is recommended after the selected restore operations.\n'
printf '\nrestore=success type=host backup=%s dry_run=%s\n' "$backup_file" "$dry_run"
}
