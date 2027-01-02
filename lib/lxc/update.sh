#!/bin/bash
# Coordinate one protected LXC update, from live target validation to final result.

set -u

[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] || {
  printf 'ERROR: this Forge component is internal; run mutating operations through the forge CLI\n' >&2
  exit 1
}
bash "$FORGE_RUNTIME_GUARD" || exit 1

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  # Failures before a target log exists must still be diagnosable in F141.
  if [[ -n "${FORGE_RUN_LOG:-}" ]]; then
    printf -v run_error '%q' "$*"
    if ! printf '%s level=ERROR event=run_error message=%s\n' \
      "$(date --iso-8601=seconds)" "$run_error" >> "$FORGE_RUN_LOG"; then
      printf 'WARNING: could not record Forge run error: %s\n' "$FORGE_RUN_LOG" >&2
    fi
  fi
  exit 1
}

declare -A RECORD_FIELDS=()

[[ $# -ge 1 && $# -le 2 ]] || fail "usage: update.sh VMID_OR_NAME [explicit|scope]"
target="$1"
selection_mode="${2:-explicit}"

case "$selection_mode" in
  explicit|scope) ;;
  *) fail "unsupported LXC selection mode '$selection_mode'" ;;
esac

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || fail "could not determine LXC script directory"
lib_dir="$(cd "$script_dir/.." && pwd)" || fail "could not determine lib directory"

source "$lib_dir/runtime/record-fields.sh" || fail "could not load record parser"
source "$script_dir/checks/readiness.sh" || fail "could not load LXC readiness helper"
config_get_script="$lib_dir/config/get.sh"
target_script="$script_dir/targets/get-target.sh"
state_script="$script_dir/checks/get-state.sh"
requirements_script="$script_dir/checks/check-requirements.sh"
backup_create_script="$lib_dir/backup/lxc/create.sh"
recovery_script="$script_dir/recover.sh"
resource_script="$script_dir/resources/temporary.sh"
packages_update_script="$lib_dir/package-managers/apt/update.sh"
application_update_script="$script_dir/update/application.sh"
hooks_script="$script_dir/scripts/hooks.sh"
fstrim_script="$script_dir/update/fstrim.sh"
health_script="$script_dir/checks/health.sh"
held_packages_script="$lib_dir/package-managers/apt/held-packages.sh"
reboot_script="$lib_dir/postflight/reboot-required.sh"
log_init_script="$lib_dir/logging/init.sh"
log_capture_script="$lib_dir/logging/capture.sh"
log_write_script="$lib_dir/logging/write.sh"
result_record_script="$lib_dir/results/record.sh"
apt_results_script="$lib_dir/results/apt.sh"
app_results_script="$lib_dir/results/application.sh"

for helper in \
  "$config_get_script" \
  "$target_script" \
  "$state_script" \
  "$requirements_script" \
  "$backup_create_script" \
  "$recovery_script" \
  "$packages_update_script" \
  "$application_update_script" \
  "$hooks_script" \
  "$fstrim_script" \
  "$health_script" \
  "$held_packages_script" \
  "$reboot_script" \
  "$log_init_script" \
  "$log_capture_script" \
  "$log_write_script" \
  "$result_record_script" \
  "$apt_results_script" \
  "$app_results_script"; do
  [[ -r "$helper" ]] || fail "required helper is not readable: $helper"
done

command -v mktemp >/dev/null 2>&1 || fail "mktemp is not available"
command -v tee >/dev/null 2>&1 || fail "tee is not available"

# shellcheck source=/dev/null
source "$config_get_script" || fail "could not load config helpers"
config_get || fail "could not load effective Forge configuration"
# shellcheck source=/dev/null
source "$result_record_script" || fail "could not load result record helper"
FORGE_RESULT_TABLE=true
# shellcheck source=/dev/null
source "$apt_results_script" || fail "could not load APT results helper"
# shellcheck source=/dev/null
source "$app_results_script" || fail "could not load application version helper"

# Load cohesive transaction helpers after the runtime guard and config.
for helper in lifecycle protection stages postflight outcome; do
  source "$script_dir/update/$helper.sh" || fail "could not load LXC update module: $helper"
done

# Resource cleanup also executes when an update is interrupted. A failed cleanup
# must not conceal the original command failure.
resource_state_file=""
resource_cleanup_pending=false
builtin_probe_dir=""
trap forge_lxc_exit_cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

resolve_update_target
load_update_authorization
initialize_target_log

backup_volume=""
package_manager=""
application_updater=""
declare -A hook_planned=([pre-update]=false [update]=false [post-update]=false)
builtin_changed=false
builtin_unknown=false
builtin_apt_before=""
builtin_apt_after=""
builtin_app_before="-"
result_warning=""
result_recovery="-"
temp_cores="${CONFIG[LXC_UPDATE_TEMP_CORES]:-0}"
temp_memory="${CONFIG[LXC_UPDATE_TEMP_MEMORY_MB]:-0}"

# Keep the transaction sequence explicit. Failed mandatory stages terminate
# via finish_failed, preserving the primary exit code and recovery policy.
start_update_guest
if [[ "$os_migration_planned" == true ]]; then
  forge_os_result_begin || finish_failed requirements 1 "installed OS does not match the authorized source release"
fi
check_update_requirements
plan_update_stages
create_update_backup
apply_update_resources
execute_update_stages
restore_update_resources
verify_update_health
check_update_reboot
verify_final_os
finish_success
