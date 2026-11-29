#!/bin/bash
# Description: Orchestrates one protected LXC update, temporarily starts an eligible stopped guest and restores its original state, delegates update stages, and attempts same-run backup recovery after post-mutation failure.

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

parse_record() {
  local record="$1"
  local field key

  RECORD_FIELDS=()
  for field in $record; do
    [[ "$field" == *=* ]] || continue
    key="${field%%=*}"
    RECORD_FIELDS["$key"]="${field#*=}"
  done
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

config_get_script="$lib_dir/config/get.sh"
target_script="$script_dir/get-target.sh"
state_script="$script_dir/get-state.sh"
requirements_script="$lib_dir/workflows/check-requirements.sh"
backup_create_script="$lib_dir/backup/lxc/create.sh"
recovery_script="$script_dir/recover.sh"
resource_script="$script_dir/resources.sh"
os_update_script="$script_dir/update/os.sh"
application_update_script="$script_dir/update/application.sh"
hooks_script="$script_dir/update/hooks.sh"
fstrim_script="$script_dir/update/fstrim.sh"
health_script="$script_dir/health.sh"
held_packages_script="$lib_dir/preflight/held-packages.sh"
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
  "$os_update_script" \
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
# Resource cleanup also executes when an update is interrupted. A failed cleanup
# must not conceal the original command failure.
resource_state_file=""
resource_cleanup_pending=false
builtin_probe_dir=""
forge_lxc_exit_cleanup() {
  local exit_code=$?
  trap - EXIT
  if [[ "$resource_cleanup_pending" == true && -n "$resource_state_file" && -s "$resource_state_file" ]]; then
    if ! bash "$resource_script" restore "$vmid" "$resource_state_file"; then
      printf 'ERROR: temporary resources for LXC %s could not be restored; state: %s\n' \
        "$vmid" "$resource_state_file" >&2
      (( exit_code != 0 )) || exit_code=1
    fi
  fi
  if [[ -n "$resource_state_file" && ! -s "$resource_state_file" ]]; then
    rm -f -- "$resource_state_file"
  fi
  [[ -z "$builtin_probe_dir" ]] || rm -rf -- "$builtin_probe_dir"
  forge_apt_cleanup
  exit "$exit_code"
}
trap forge_lxc_exit_cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

target_record="$(bash "$target_script" "$target")" || fail "could not resolve LXC target '$target'"
parse_record "$target_record"
vmid="${RECORD_FIELDS[vmid]:-}"
name="${RECORD_FIELDS[name]:-}"
state="${RECORD_FIELDS[state]:-}"
template="${RECORD_FIELDS[template]:-}"
[[ -n "$vmid" ]] || fail "target record returned no vmid"
[[ -n "$name" ]] || fail "target record returned no name"
[[ -n "$state" ]] || fail "target record returned no state"
[[ -n "$template" ]] || fail "target record returned no template flag"

[[ "$template" == false ]] || fail "LXC $vmid is a template and cannot be updated"

case "$state" in
  running)
    ;;
  stopped)
    [[ "$selection_mode" == explicit || "${CONFIG[UPDATE_STOPPED_LXC]}" == true ]] ||
      fail "LXC $vmid is stopped; UPDATE_STOPPED_LXC is disabled"
    ;;
  *)
    fail "unsupported LXC state '$state' for VMID $vmid"
    ;;
esac

initial_state="$state"
permanent_limits=()
permanent_applied=false
preflight_app_slug="" preflight_app_version="-" preflight_apt_index=""
if [[ "${FORGE_RUNTIME_CONFIG_READY:-}" == true || "${FORGE_RESOURCE_PLAN_READY:-}" == true ]]; then
  [[ "${FORGE_RESOURCE_PLAN_READY:-}" == true ]] || fail "resource authorization missing"
  source "$script_dir/resource-decisions.sh" || fail "resource decision helper is unavailable"
  forge_resource_load_plan && forge_resource_check_identity "$vmid" "$name" "$initial_state" ||
    fail "LXC $vmid changed identity or state after resource planning"
  preflight_app_slug="${FORGE_PLAN_APP_SLUG[$vmid]}"
  preflight_app_version="${FORGE_PLAN_APP_VERSION[$vmid]}"
  preflight_apt_index="${FORGE_PLAN_APT_INDEX[$vmid]}"
  if [[ "${FORGE_PLAN_DECISION[$vmid]}" == skip ]]; then
    skipped_version="-"
    if [[ "${FORGE_PLAN_REASON[$vmid]}" == no_updates_available ]]; then
      skipped_version="$preflight_app_version"
    fi
    detail="$(forge_result_encode "$(forge_resource_skip_detail "$vmid")")"
    forge_result_print lxc "$vmid" "$name" false false SKIPPED "${FORGE_PLAN_REASON[$vmid]}" \
      "" "-" "$skipped_version" "$skipped_version" "-" "$detail" || fail "cannot report skipped LXC $vmid"
    forge_result_render "$FORGE_RESULT_LAST_RECORD"
    exit 0
  fi
  if [[ "${FORGE_SCHEDULED_MODE:-}" == scheduled && "${FORGE_PLAN_DECISION[$vmid]}" == approved ]]; then
    fail "unattended resource increase refused"
  fi
  if [[ -n "${FORGE_PLAN_LIMITS[$vmid]:-}" ]]; then
    read -r -a permanent_limits <<< "${FORGE_PLAN_LIMITS[$vmid]}"
  fi
fi

# The CLI/bulk coordinator already checked backup-only recovery safety.
[[ "${FORGE_LXC_BACKUP_PREFLIGHT_OK:-}" == true ]] || fail "LXC backup-only recovery preflight was not completed"

log_file="$(
  bash "$log_init_script" \
    "${CONFIG[LOG_DIR]}" \
    "${CONFIG[LOG_KEEP]}" \
    lxc \
    "$vmid"
)" || fail "could not initialize update log for LXC $vmid"

bash "$log_write_script" "$log_file" INFO target_update_start \
  "vmid=$vmid" \
  "name=$name" \
  "state=$initial_state" \
  "selection_mode=$selection_mode" || fail "could not record update start for LXC $vmid"

# Identify explicit single-guest runs before their first stage. Bulk runs
# already identify the current VMID through update_all_target=start.
printf 'type=lxc vmid=%s name=%s state=%s template=false\n' "$vmid" "$name" "$initial_state"

started_at="$(date +%s)" || fail "could not create update start timestamp"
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

record_skipped_stage() {
  local stage_name="$1"
  local reason="$2"

  bash "$log_write_script" "$log_file" INFO stage_skipped \
    "stage=$stage_name" \
    "reason=$reason" || fail "could not record skipped $stage_name stage"
  printf 'stage=skipped name=%s reason=%s\n' "$stage_name" "$reason"
}

wait_for_guest_exec() {
  local timeout_seconds=30
  local probe_timeout_seconds=2
  local started_seconds="$SECONDS"
  local elapsed_seconds

  bash "$log_write_script" "$log_file" INFO lifecycle_readiness_wait \
    "vmid=$vmid" \
    "initial_state=$initial_state" \
    "timeout_seconds=$timeout_seconds" || return 1

  while (( SECONDS - started_seconds < timeout_seconds )); do
    if timeout "$probe_timeout_seconds" pct exec "$vmid" -- sh -c ':' </dev/null 200>&- >/dev/null 2>&1; then
      elapsed_seconds=$((SECONDS - started_seconds))
      bash "$log_write_script" "$log_file" INFO lifecycle_ready \
        "vmid=$vmid" \
        "transport=pct_exec" \
        "wait_seconds=$elapsed_seconds" || return 1
      return 0
    fi

    sleep 1
  done

  elapsed_seconds=$((SECONDS - started_seconds))
  bash "$log_write_script" "$log_file" ERROR lifecycle_readiness_timeout \
    "vmid=$vmid" \
    "transport=pct_exec" \
    "timeout_seconds=$timeout_seconds" \
    "wait_seconds=$elapsed_seconds" || true
  return 1
}

restore_initial_state() {
  local current_state
  local restore_result

  [[ "$initial_state" == stopped ]] || return 0

  current_state="$(bash "$state_script" "$vmid")"
  restore_result=$?
  if (( restore_result != 0 )); then
    bash "$log_write_script" "$log_file" ERROR lifecycle_restore_failed \
      "vmid=$vmid" \
      "target_state=stopped" \
      "step=read_state" \
      "exit_code=$restore_result" || true
    return "$restore_result"
  fi

  case "$current_state" in
    stopped)
      bash "$log_write_script" "$log_file" INFO stage_skipped \
        "stage=lifecycle_stop" \
        "reason=already_stopped" || true
      printf 'stage=skipped name=lifecycle_stop reason=already_stopped\n'
      return 0
      ;;
    running)
      bash "$log_capture_script" "$log_file" lifecycle_stop -- pct shutdown "$vmid"
      restore_result=$?
      if (( restore_result != 0 )); then
        bash "$log_write_script" "$log_file" ERROR lifecycle_restore_failed \
          "vmid=$vmid" \
          "target_state=stopped" \
          "step=shutdown" \
          "exit_code=$restore_result" || true
        return "$restore_result"
      fi
      ;;
    *)
      bash "$log_write_script" "$log_file" ERROR lifecycle_restore_failed \
        "vmid=$vmid" \
        "target_state=stopped" \
        "step=read_state" \
        "reason=unsupported_state" \
        "state=$current_state" || true
      return 1
      ;;
  esac

  bash "$log_write_script" "$log_file" INFO lifecycle_restored \
    "vmid=$vmid" \
    "state=stopped" || return 1
}

restore_temp_resources() {
  local restore_code
  [[ "$resource_cleanup_pending" == true ]] || return 0
  if [[ ! -s "$resource_state_file" ]]; then
    resource_cleanup_pending=false
    rm -f -- "$resource_state_file"
    resource_state_file=""
    return 0
  fi
  bash "$log_capture_script" "$log_file" resource_restore -- \
    bash "$resource_script" restore "$vmid" "$resource_state_file"
  restore_code=$?
  if (( restore_code == 0 )); then
    resource_cleanup_pending=false
    rm -f -- "$resource_state_file"
    resource_state_file=""
  fi
  return "$restore_code"
}

# Report the recovery attempt separately; never replace the primary failure
# code or retry the update just because recovery failed.
run_recovery() {
  local failed_stage="$1" primary_result="$2" recovery_code=0
  if ! restore_temp_resources; then
    if [[ -n "$result_warning" ]]; then result_warning+="; "; fi
    result_warning+="failed to restore temporary LXC resource limits before rollback"
    printf 'WARNING: LXC %s temporary resource restoration failed before recovery\n' "$vmid" >&2
  fi
  bash "$recovery_script" \
    "$vmid" "$backup_volume" "$log_file" "${CONFIG[ROLLBACK_ON_FAILURE]}" \
    "$failed_stage" "$primary_result" || recovery_code=$?
  if [[ "${CONFIG[ROLLBACK_ON_FAILURE]}" != true ]]; then
    result_recovery=disabled
  elif [[ -z "$backup_volume" ]]; then
    result_recovery=unavailable
  elif (( recovery_code != 0 )); then
    result_recovery="failed:$recovery_code"
  else
    result_recovery=success
    # The backup predates permanent increases. Reapply only the already
    # authorized limits after a successful restore, never the temporary floor.
    if [[ "$permanent_applied" == true ]]; then
      bash "$log_capture_script" "$log_file" permanent_resource_recovery -- \
        bash "$script_dir/permanent-resources.sh" "$vmid" "${permanent_limits[@]}" "${CONFIG[MIN_RAM_AVAILABLE_MB]:-128}"
      recovery_code=$?
      if (( recovery_code != 0 )); then
        result_recovery="failed:$recovery_code"
        result_warning+="; authorized permanent resources could not be restored after rollback"
      fi
    fi
  fi
}

finish_failed() {
  local failed_stage="$1"
  local primary_result="$2"
  local explicit_error="${3:-}"
  local failure_error
  local finished_at
  local duration_seconds
  local state_restore_result=0

  failure_error="$explicit_error"
  if [[ -z "$failure_error" ]]; then
    failure_error="$(forge_result_stage_error "$log_file" "$failed_stage")"
  fi

  # Measure after possible rollback but before restoring a stopped guest.
  forge_apt_finalize "$vmid"
  forge_app_finalize "$vmid"
  if [[ "$failed_stage" != lifecycle_restore ]]; then
    restore_initial_state || state_restore_result=$?
    if (( state_restore_result != 0 )); then
      if [[ -n "$result_warning" ]]; then result_warning+="; "; fi
      result_warning+="failed to restore original stopped state (exit $state_restore_result)"
    fi
  fi

  finished_at="$(date +%s)" || finished_at="$started_at"
  duration_seconds=$((finished_at - started_at))

  bash "$log_write_script" "$log_file" ERROR target_update_end \
    "vmid=$vmid" \
    "status=failed" \
    "stage=$failed_stage" \
    "exit_code=$primary_result" \
    "state_restore_exit_code=$state_restore_result" \
    "duration_seconds=$duration_seconds" || \
    printf 'ERROR: could not record failed update result in %s\n' "$log_file" >&2

  if (( state_restore_result != 0 )); then
    printf 'WARNING: failed to restore original stopped state for LXC %s (exit code: %s)\n' \
      "$vmid" "$state_restore_result" >&2
  fi

  printf 'update=failed vmid=%s stage=%s exit_code=%s log=%s\n' \
    "$vmid" "$failed_stage" "$primary_result" "$log_file"
  printf 'Forge update summary: LXC %s FAILED at %s (exit code %s).\n' \
    "$vmid" "$failed_stage" "$primary_result"
  forge_result_publish lxc "$vmid" "$name" true true ERROR update_failed "$primary_result" \
    "$FORGE_APT_COUNT" "$FORGE_APP_BEFORE" "$FORGE_APP_AFTER" "$FORGE_APP_REPOSITORY" \
    "$failed_stage" "$failure_error" "$result_recovery" "$result_warning"
  exit "$primary_result"
}

if [[ "$initial_state" == stopped ]]; then
  command -v timeout >/dev/null 2>&1 || finish_failed lifecycle_readiness 1
  command -v sleep >/dev/null 2>&1 || finish_failed lifecycle_readiness 1

  bash "$log_capture_script" "$log_file" lifecycle_start -- pct start "$vmid"
  stage_result=$?
  if (( stage_result != 0 )); then
    finish_failed lifecycle_start "$stage_result"
  fi

  state="$(bash "$state_script" "$vmid")"
  stage_result=$?
  if (( stage_result != 0 )); then
    finish_failed lifecycle_start "$stage_result"
  fi
  [[ "$state" == running ]] || finish_failed lifecycle_start 1

  wait_for_guest_exec || finish_failed lifecycle_readiness 1

  target_record="type=lxc vmid=$vmid name=$name state=running template=false"
else
  record_skipped_stage lifecycle_start already_running
fi

requirements_output_file="$(mktemp)" || finish_failed requirements 1

bash "$log_capture_script" "$log_file" requirements -- \
  bash -o pipefail -c 'bash "$1" "$2" "$3" | tee "$4"' \
    _ "$requirements_script" "$vmid" "$target_record" "$requirements_output_file"
stage_result=$?

if (( stage_result != 0 )); then
  rm -f "$requirements_output_file"
  finish_failed requirements "$stage_result"
fi

requirements_record="$(grep '^requirements=ok ' "$requirements_output_file" | tail -n 1)"
rm -f "$requirements_output_file"

parse_record "$requirements_record"
package_manager="${RECORD_FIELDS[package_manager]:-}"
application_updater="${RECORD_FIELDS[application_updater]:-}"
[[ -n "$package_manager" ]] || finish_failed requirements 1
[[ -n "$application_updater" ]] || finish_failed requirements 1

# Read current version only from a positively identified Community Scripts
# updater, with app-specific evidence from installed package/binary metadata.
forge_app_begin "$vmid" "$application_updater" "$preflight_app_slug" "$preflight_app_version"

# Freeze the hook phases before backup planning. Only pre-update and update
# hooks may independently justify a backup; post-update hooks are conditional.
if [[ "${CONFIG[RUN_HOOKS]}" == true ]]; then
  for phase in pre-update update post-update; do
    hook_dir="${CONFIG[HOOKS_DIR]}/$vmid/$phase"
    if [[ -d "$hook_dir" ]]; then
      hook_file="$(find "$hook_dir" -maxdepth 1 -type f -name '*.sh' -print -quit)" ||
        finish_failed requirements 1 "cannot inspect $phase hooks"
      [[ -z "$hook_file" ]] || hook_planned[$phase]=true
    fi
  done
fi

run_hook_phase() {
  local phase="$1" stage="$2" rc
  if [[ "${CONFIG[RUN_HOOKS]}" != true ]]; then
    record_skipped_stage "$stage" disabled
  elif [[ "${hook_planned[$phase]}" != true ]]; then
    record_skipped_stage "$stage" no_scripts
  else
    FORGE_APT_ACTIVE=true
    builtin_apt_after=""
    bash "$log_capture_script" "$log_file" "$stage" -- \
      bash "$hooks_script" "$vmid" "${CONFIG[HOOKS_DIR]}" "$phase"
    rc=$?
    if (( rc != 0 )); then
      run_recovery "$stage" "$rc"
      finish_failed "$stage" "$rc"
    fi
  fi
}

application_update_planned=false
if [[ "${CONFIG[UPDATE_LXC_APPLICATION]}" == true && "$application_updater" != none ]]; then
  application_update_planned=true
fi

builtin_planned=false
if [[ "${CONFIG[UPDATE_LXC_PACKAGES]}" == true || "$application_update_planned" == true ]]; then
  builtin_planned=true
fi
mutation_planned=false
if [[ "$builtin_planned" == true || "${hook_planned[pre-update]}" == true || "${hook_planned[update]}" == true ]]; then
  mutation_planned=true
fi

if [[ "$mutation_planned" == true ]]; then
  if [[ "${CONFIG[CREATE_BACKUP_BEFORE_LXC_UPDATE]}" == true ]]; then
    backup_output_file="$(mktemp)" || finish_failed backup 1

    bash "$log_capture_script" "$log_file" backup -- \
      bash -o pipefail -c 'bash "$1" "$2" | tee "$3"' \
        _ "$backup_create_script" "$vmid" "$backup_output_file"
    stage_result=$?

    if (( stage_result != 0 )); then
      rm -f "$backup_output_file"
      finish_failed backup "$stage_result"
    fi

    backup_record="$(grep '^backup=success ' "$backup_output_file" | tail -n 1)"
    rm -f "$backup_output_file"

    parse_record "$backup_record"
    backup_volume="${RECORD_FIELDS[volume]:-}"
    if [[ -z "$backup_volume" ]]; then
      bash "$log_write_script" "$log_file" ERROR backup_artifact_error \
        "vmid=$vmid" \
        "reason=missing_volume" || true
      finish_failed backup 1 "backup volume missing from completed backup"
    fi

    bash "$log_write_script" "$log_file" INFO recovery_artifact \
      "vmid=$vmid" \
      "backup=$backup_volume" || finish_failed backup 1
  else
    finish_failed backup 1 "backup-only updates require CREATE_BACKUP_BEFORE_LXC_UPDATE=true"
  fi
else
  record_skipped_stage backup no_mutating_stages
fi

if [[ "$mutation_planned" == true ]]; then
  [[ -n "$backup_volume" ]] || finish_failed backup 1
  record_skipped_stage snapshot backup_only
else
  record_skipped_stage snapshot no_mutating_stages
fi

# Permanent changes are protected by the same-run backup. A partial mutation
# failure needs recovery; a pure preflight refusal must not restore a guest.
# The temporary helper subsequently captures these new permanent limits.
if [[ "$mutation_planned" == true && ${#permanent_limits[@]} -gt 0 ]]; then
  bash "$log_capture_script" "$log_file" permanent_resources -- \
    bash "$script_dir/permanent-resources.sh" "$vmid" "${permanent_limits[@]}" "${CONFIG[MIN_RAM_AVAILABLE_MB]:-128}"
  stage_result=$?
  if (( stage_result != 0 )); then
    if (( stage_result == 3 )); then run_recovery permanent_resources "$stage_result"; fi
    finish_failed permanent_resources "$stage_result"
  fi
  if [[ "${FORGE_PLAN_DECISION[$vmid]}" == approved ]]; then
    permanent_applied=true
  fi
else
  record_skipped_stage permanent_resources no_permanent_resource_adjustments
fi

# F234: stage-specific resource limits are applied only after the validated
# same-run backup exists and before package/application/custom updates.
if [[ "$mutation_planned" == true && ( "$temp_cores" != 0 || "$temp_memory" != 0 ) ]]; then
  [[ -r "$resource_script" ]] || finish_failed resource_apply 1 "resource helper is missing"
  resource_state_file="$(mktemp)" || finish_failed resource_apply 1 "cannot create resource state file"
  resource_cleanup_pending=true
  bash "$log_capture_script" "$log_file" resource_apply -- \
    bash "$resource_script" apply "$vmid" "$resource_state_file" \
      "$temp_cores" "$temp_memory" "${CONFIG[MIN_RAM_AVAILABLE_MB]:-128}"
  stage_result=$?
  if (( stage_result != 0 )); then
    if ! restore_temp_resources; then
      result_warning="temporary resource restoration failed after apply error"
    fi
    finish_failed resource_apply "$stage_result"
  fi
  # Applying no change leaves an empty state file.
  if [[ ! -s "$resource_state_file" ]]; then
    resource_cleanup_pending=false
    rm -f -- "$resource_state_file"
    resource_state_file=""
  fi
else
  record_skipped_stage resource_apply no_resource_adjustments
fi

# Capture immediately before the first stage that can change packages.
# Backup and resource preparation have finished, so their external effects
# cannot be mistaken for changes made by the built-in update stages.
if [[ "$mutation_planned" == true ]]; then
  forge_apt_begin "$vmid" ||
    printf 'WARNING: cannot capture APT baseline for LXC %s; upgrade count will be unavailable\n' "$vmid" >&2
fi

run_hook_phase pre-update hooks_pre_update

# The run-wide baseline also describes the state before built-in updates
# unless a pre-update hook ran. Keep a separate measurement in that case.
if [[ "${hook_planned[post-update]}" == true && "$builtin_planned" == true ]]; then
  builtin_probe_dir="$(mktemp -d)" || {
    run_recovery hooks_post_update 1
    finish_failed hooks_post_update 1 "cannot create built-in update observation"
  }
  if [[ "${hook_planned[pre-update]}" != true && -n "$FORGE_APT_DIR" &&
        -s "$FORGE_APT_DIR/before" ]]; then
    builtin_apt_before="$FORGE_APT_DIR/before"
  elif forge_apt_snapshot_sorted "$vmid" "$builtin_probe_dir/before"; then
    builtin_apt_before="$builtin_probe_dir/before"
  else
    builtin_unknown=true
  fi
  if [[ "$application_update_planned" == true ]]; then
    if [[ "${hook_planned[pre-update]}" == true ]]; then
      builtin_app_before="$(forge_app_begin "$vmid" "$application_updater"; printf '%s\n' "$FORGE_APP_BEFORE")"
    else
      builtin_app_before="$FORGE_APP_BEFORE"
    fi
  fi
fi

if [[ "${CONFIG[UPDATE_LXC_PACKAGES]}" == true ]]; then
  FORGE_APT_ACTIVE=true
  os_args=("$vmid" "$package_manager")
  # An unconditional pre-update hook may have changed repositories, indexes
  # or package state. Never pass reuse evidence across that boundary.
  if [[ "${hook_planned[pre-update]}" != true && -n "$preflight_apt_index" ]]; then
    os_args+=("$preflight_apt_index")
  fi
  bash "$log_capture_script" "$log_file" os_update -- \
    bash "$os_update_script" "${os_args[@]}"
  stage_result=$?

  # Inspect only held APT packages with pending upgrades (current APT lists).
  # This is informational and cannot prove why a Community Script failed.
  bash "$log_capture_script" "$log_file" held_packages -- \
    bash "$held_packages_script" "$vmid"
  held_result=$?
  if (( held_result != 0 )); then
    if [[ -n "$result_warning" ]]; then result_warning+="; "; fi
    result_warning+="held-package inspection failed (exit $held_result)"
    printf 'WARNING: could not inspect held APT packages for LXC %s (exit code %s)\n' "$vmid" "$held_result" >&2
    bash "$log_write_script" "$log_file" WARN held_packages \
      "vmid=$vmid" "status=unknown" "exit_code=$held_result" || \
      printf 'ERROR: could not log LXC held-package warning\n' >&2
  fi
  if (( stage_result != 0 )); then
    run_recovery os_update "$stage_result"
    finish_failed os_update "$stage_result"
  fi
else
  record_skipped_stage os_update disabled
  if [[ "$application_update_planned" == true ]]; then
    # Inspect only held APT packages with pending upgrades (current APT lists).
    # This is informational and cannot prove why a Community Script failed.
    bash "$log_capture_script" "$log_file" held_packages -- \
      bash "$held_packages_script" "$vmid"
    held_result=$?
    if (( held_result != 0 )); then
      if [[ -n "$result_warning" ]]; then result_warning+="; "; fi
    result_warning+="held-package inspection failed (exit $held_result)"
    printf 'WARNING: could not inspect held APT packages for LXC %s (exit code %s)\n' "$vmid" "$held_result" >&2
      bash "$log_write_script" "$log_file" WARN held_packages \
        "vmid=$vmid" "status=unknown" "exit_code=$held_result" || \
        printf 'ERROR: could not log LXC held-package warning\n' >&2
    fi
  else
    record_skipped_stage held_packages no_applicable_apt_update
  fi
fi

if [[ "${CONFIG[UPDATE_LXC_APPLICATION]}" == true ]]; then
  if [[ "$application_update_planned" == true ]]; then FORGE_APT_ACTIVE=true; fi
  bash "$log_capture_script" "$log_file" application_update -- \
    bash "$application_update_script" "$vmid" "$application_updater"
  stage_result=$?

  if (( stage_result != 0 )); then
    run_recovery application_update "$stage_result"
    finish_failed application_update "$stage_result"
  fi
else
  record_skipped_stage application_update disabled
fi

if [[ "${hook_planned[post-update]}" == true && "$builtin_planned" == true ]]; then
  if [[ -n "$builtin_apt_before" ]]; then
    forge_apt_state_changed "$vmid" "$builtin_apt_before" "$builtin_probe_dir/after"
    case $? in
      0) builtin_changed=true; builtin_apt_after="$builtin_probe_dir/after" ;;
      1) builtin_apt_after="$builtin_probe_dir/after" ;;
      *) builtin_unknown=true ;;
    esac
  fi
  if [[ "$application_update_planned" == true ]]; then
    forge_app_builtin_changed "$vmid" "$builtin_app_before" "$log_file"
    case $? in
      0) builtin_changed=true ;;
      1) ;;
      *) builtin_unknown=true ;;
    esac
  fi
fi

run_hook_phase update hooks_update

if [[ "${CONFIG[RUN_HOOKS]}" != true ]]; then
  record_skipped_stage hooks_post_update disabled
elif [[ "${hook_planned[post-update]}" != true ]]; then
  record_skipped_stage hooks_post_update no_scripts
elif [[ "$builtin_changed" == true ]]; then
  run_hook_phase post-update hooks_post_update
elif [[ "$builtin_unknown" == true ]]; then
  # An ambiguous observation cannot safely authorize a post-update hook
  # or silently omit a potentially required post-update repair.
  printf 'ERROR: cannot determine whether built-in updates changed LXC %s; post-update hooks not executed\n' "$vmid" >&2
  run_recovery hooks_post_update 1
  finish_failed hooks_post_update 1 "built-in update changes could not be verified"
else
  record_skipped_stage hooks_post_update no_builtin_changes
fi

# Verify health at the ORIGINAL resource limits rather than at boosted limits.
if [[ "$resource_cleanup_pending" == true ]]; then
  restore_temp_resources
  stage_result=$?
else
  record_skipped_stage resource_restore no_resource_adjustments
  stage_result=0
fi
if (( stage_result != 0 )); then
  finish_failed resource_restore "$stage_result" "could not restore original LXC resources"
fi

if [[ "$mutation_planned" == true && "${CONFIG[HEALTH_CHECK]}" == true ]]; then
  # Generic health checks are read-only. A target-specific health directory
  # may contain arbitrary scripts; conservatively require a fresh observation
  # if it exists (even if empty) or the configured path is unavailable.
  health_dir="${CONFIG[HEALTH_SCRIPTS_DIR]:-}"
  if [[ "$health_dir" != /* || -e "$health_dir/$vmid" || -L "$health_dir/$vmid" ]]; then
    builtin_apt_after=""
  fi
  bash "$log_capture_script" "$log_file" health -- \
    bash "$health_script" "$vmid"
  stage_result=$?

  if (( stage_result != 0 )); then
    run_recovery health "$stage_result"
    finish_failed health "$stage_result"
  fi
  if [[ -e "$health_dir/$vmid" || -L "$health_dir/$vmid" ]]; then
    builtin_apt_after=""
  fi
elif [[ "${CONFIG[HEALTH_CHECK]}" != true ]]; then
  record_skipped_stage health disabled
else
  record_skipped_stage health no_mutating_stages
fi

if [[ "$mutation_planned" == true ]]; then
  bash "$log_capture_script" "$log_file" fstrim -- \
    bash "$fstrim_script" "$vmid"
  stage_result=$?

  if (( stage_result != 0 )); then
    bash "$log_write_script" "$log_file" WARN post_update_failed \
      "vmid=$vmid" \
      "stage=fstrim" \
      "exit_code=$stage_result" || \
      printf 'ERROR: could not record failed post-update fstrim in %s\n' "$log_file" >&2
    if [[ -n "$result_warning" ]]; then result_warning+="; "; fi
    result_warning+="fstrim failed (exit $stage_result)"
    printf 'WARNING: post-update fstrim failed for LXC %s (exit code: %s)\n' \
      "$vmid" "$stage_result" >&2
  fi
else
  record_skipped_stage fstrim no_mutating_stages
fi

# Inspect while still running, before restoring an originally stopped guest.
printf 'stage=start name=reboot_check\n'
reboot_required=unknown
reboot_record="$(bash "$reboot_script" "$vmid")"
reboot_check_result=$?
if (( reboot_check_result == 0 )) && [[ "$reboot_record" =~ ^reboot_required=(yes|no|unknown)[[:space:]]type=lxc[[:space:]]vmid=$vmid[[:space:]] ]]; then
  reboot_required="${BASH_REMATCH[1]}"
  printf '%s\n' "$reboot_record"
  bash "$log_write_script" "$log_file" INFO reboot_status \
    "vmid=$vmid" "reboot_required=$reboot_required" || fail "could not log LXC reboot status"
  printf 'stage=completed name=reboot_check\n'
else
  if [[ -n "$result_warning" ]]; then result_warning+="; "; fi
  result_warning+="reboot requirement unknown (check exit $reboot_check_result)"
  printf 'WARNING: could not determine reboot requirement for LXC %s (exit code %s)\n' "$vmid" "$reboot_check_result" >&2
  bash "$log_write_script" "$log_file" WARN reboot_status \
    "vmid=$vmid" "reboot_required=unknown" "check_exit_code=$reboot_check_result" || \
    printf 'ERROR: could not log LXC reboot check warning\n' >&2
  printf 'stage=completed name=reboot_check\n'
fi

# Finalize before stopping an initially stopped guest. Only a completed
# application update may contribute confirmed version output; failed
# mutations and rollbacks use the post-recovery installed state instead.
forge_apt_finalize "$vmid" "$builtin_apt_after"
forge_app_finalize "$vmid" "$log_file" true
if [[ "$initial_state" == running ]]; then
  record_skipped_stage lifecycle_stop already_running
fi
restore_initial_state
stage_result=$?
if (( stage_result != 0 )); then
  finish_failed lifecycle_restore "$stage_result"
fi

finished_at="$(date +%s)" || finished_at="$started_at"
duration_seconds=$((finished_at - started_at))

bash "$log_write_script" "$log_file" INFO target_update_end \
  "vmid=$vmid" \
  "status=success" \
  "reboot_required=$reboot_required" \
  "initial_state=$initial_state" \
  "final_state=$initial_state" \
  "duration_seconds=$duration_seconds" || fail "could not record successful update result"

printf 'update=success vmid=%s initial_state=%s final_state=%s reboot_required=%s log=%s\n' \
  "$vmid" "$initial_state" "$initial_state" "$reboot_required" "$log_file"
printf 'Forge update summary: LXC %s SUCCESS (final state: %s).\n' \
  "$vmid" "$initial_state"
if [[ "$reboot_required" == yes ]]; then
  printf 'NOTICE: LXC %s signals a restart is required; Forge will not restart it automatically.\n' "$vmid"
elif [[ "$reboot_required" == unknown ]]; then
  printf 'WARNING: reboot requirement for LXC %s could not be determined.\n' "$vmid" >&2
fi
forge_result_publish lxc "$vmid" "$name" true true OK completed "" \
  "$FORGE_APT_COUNT" "$FORGE_APP_BEFORE" "$FORGE_APP_AFTER" "$FORGE_APP_REPOSITORY" \
  "-" "" "-" "$result_warning"
