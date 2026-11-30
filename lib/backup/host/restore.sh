#!/bin/bash
# Description: Provides an interactive, selective Proxmox host recovery utility for restoring important configuration from Forge host backups on clean or working systems.

set -u

restore_script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || {
  printf 'ERROR: could not determine restore directory\n' >&2
  exit 1
}
forge_lib_dir="$(cd "$restore_script_dir/../.." && pwd)" || {
  printf 'ERROR: could not determine Forge lib directory\n' >&2
  exit 1
}
runtime_guard="$forge_lib_dir/runtime/require-context.sh"

workspace=""
standalone_lock=false
lock_file=""

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

restore_modules="$restore_script_dir/restore"
source "$restore_modules/context.sh" || fail "could not load restore context"
trap cleanup_restore_state EXIT
restore_acquire_context

for module in wizard archive files subjects cluster; do
  source "$restore_modules/$module.sh" || fail "could not load restore module: $module"
done

restore_parse_options "$@"

for cmd in tar rsync cp mkdir mktemp rm find sort date hostname systemctl grep awk basename dirname mountpoint install mv; do
  command -v "$cmd" >/dev/null 2>&1 || fail "required command is not available: $cmd"
done

script_dir="$restore_script_dir"
backup_lib="$(cd "$script_dir/.." && pwd)" || fail "could not determine backup library directory"
read_storage="$backup_lib/read-storage.sh"; storage_path="$backup_lib/storage-path.sh"

restore_prepare_archive
choose_subjects
restore_confirm_plan

RESTORED=(); SKIPPED=(); WARNINGS=(); reboot_required=false; cluster_state_restored=false
restore_standard_subjects
[[ -n "${SELECTED[13]+x}" ]] && restore_cluster_state
restore_summary
