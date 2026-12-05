#!/bin/bash
# Target logging, skipped-stage events and authoritative success/failure publication.
# Sourced only by the guarded LXC update coordinator; shared transaction state
# remains in its owning shell. No work is performed when this library is sourced.

initialize_target_log() {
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
}

record_skipped_stage() {
  local stage_name="$1"
  local reason="$2"

  bash "$log_write_script" "$log_file" INFO stage_skipped \
    "stage=$stage_name" \
    "reason=$reason" || fail "could not record skipped $stage_name stage"
  printf 'stage=skipped name=%s reason=%s\n' "$stage_name" "$reason"
}

# Re-observe the installed release after the application, hooks and health
# checks. A successful migration stage is not proof of the final state.
verify_final_os() {
  [[ "$os_migration_planned" == true ]] || return 0
  printf 'stage=start name=os_release_verify\n'
  bash "$log_write_script" "$log_file" INFO stage_start stage=os_release_verify ||
    finish_failed os_release_verify 1 "cannot log final OS verification"
  local verification_started="$SECONDS"
  if ! forge_os_result_collect || [[ "$os_result_after" != "$os_result_target" ]]; then
    bash "$log_write_script" "$log_file" ERROR stage_end stage=os_release_verify status=failed \
      exit_code=1 "duration_seconds=$((SECONDS - verification_started))" ||
      printf 'WARNING: cannot log failed final OS verification\n' >&2
    printf 'stage=failed name=os_release_verify exit_code=1\n'
    run_recovery os_release_verify 1
    finish_failed os_release_verify 1 "final installed OS does not match the authorized destination"
  fi
  os_result_finalized=true
  bash "$log_write_script" "$log_file" INFO stage_end stage=os_release_verify status=success \
    exit_code=0 "duration_seconds=$((SECONDS - verification_started))" ||
    finish_failed os_release_verify 1 "cannot log verified final OS"
  printf 'stage=completed name=os_release_verify\n'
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
  # Never infer the restored OS from the backup or start a guest for reporting.
  if [[ "$os_result_started" == true && "$os_result_finalized" != true ]]; then
    if ! forge_os_result_collect; then
      printf 'WARNING: final installed OS could not be observed for LXC %s\n' "$vmid" >&2
    fi
    os_result_finalized=true
  fi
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
    "$failed_stage" "$failure_error" "$result_recovery" "$result_warning" "-" \
    "$os_result_before" "$os_result_after" "$os_result_target"
  exit "$primary_result"
}

finish_success() {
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
    "-" "" "-" "$result_warning" "-" \
    "$os_result_before" "$os_result_after" "$os_result_target"
}
