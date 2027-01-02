#!/bin/bash
# Resource authorization, same-run backup, resource adjustments and failure recovery.
# Sourced only by the guarded LXC update coordinator; shared transaction state
# remains in its owning shell. No work is performed when this library is sourced.

load_update_authorization() {
  permanent_limits=()
  permanent_applied=false
  preflight_app_slug="" preflight_app_version="-" preflight_apt_index=""
  preflight_hook_decision=none
  os_migration_planned=false
  os_result_before="-" os_result_after="-" os_result_target="-"
  os_result_started=false os_result_finalized=false
  if [[ "${FORGE_RUNTIME_CONFIG_READY:-}" == true || "${FORGE_RESOURCE_PLAN_READY:-}" == true ]]; then
    [[ "${FORGE_RESOURCE_PLAN_READY:-}" == true ]] || fail "resource authorization missing"
    source "$script_dir/resources/decisions.sh" || fail "resource decision helper is unavailable"
    forge_resource_load_plan && forge_resource_check_identity "$vmid" "$name" "$initial_state" ||
      fail "LXC $vmid changed identity or state after resource planning"
    preflight_hook_decision="${FORGE_PLAN_HOOK_DECISION[$vmid]}"
    preflight_app_slug="${FORGE_PLAN_APP_SLUG[$vmid]}"
    preflight_app_version="${FORGE_PLAN_APP_VERSION[$vmid]}"
    preflight_apt_index="${FORGE_PLAN_APT_INDEX[$vmid]}"
    if [[ "${FORGE_PLAN_OS_DECISION[$vmid]:-}" == approved ]]; then
      [[ "${FORGE_SCHEDULED_MODE:-}" != scheduled &&
         "${CONFIG[CREATE_BACKUP_BEFORE_LXC_UPDATE]}" == true &&
         "${CONFIG[ROLLBACK_ON_FAILURE]}" == true && "${CONFIG[HEALTH_CHECK]}" == true ]] ||
        fail "OS migration requires manual authorization, backup, rollback and health checks"
      os_migration_planned=true
      os_result_target="debian:${FORGE_PLAN_OS_TARGET[$vmid]}:${FORGE_PLAN_OS_CODENAME[$vmid]}"
      source "$lib_dir/results/os.sh" || fail "OS result observer unavailable"
    fi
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
}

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
        bash "$script_dir/resources/permanent.sh" "$vmid" "${permanent_limits[@]}" "${CONFIG[MIN_RAM_AVAILABLE_MB]:-128}"
      recovery_code=$?
      if (( recovery_code != 0 )); then
        result_recovery="failed:$recovery_code"
        result_warning+="; authorized permanent resources could not be restored after rollback"
      fi
    fi
  fi
}

create_update_backup() {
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

      forge_parse_fields "$backup_record" RECORD_FIELDS || finish_failed backup 1 "invalid backup record"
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
      if [[ "$os_migration_planned" == true ]]; then
        printf 'migration_backup\t%s\t%s\n' "$vmid" "$backup_volume" >> "$FORGE_LOCK_FILE" ||
          finish_failed backup 1 "cannot bind migration to the same-run archive"
        bash "$lib_dir/backup/lxc/migration-coverage.sh" "$vmid" "$backup_volume" ||
          finish_failed backup 1 "migration recovery coverage could not be verified"
      fi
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
}

apply_update_resources() {
  # Permanent changes are protected by the same-run backup. A partial mutation
  # failure needs recovery; a pure preflight refusal must not restore a guest.
  # The temporary helper subsequently captures these new permanent limits.
  if [[ "$mutation_planned" == true && ${#permanent_limits[@]} -gt 0 ]]; then
    bash "$log_capture_script" "$log_file" permanent_resources -- \
      bash "$script_dir/resources/permanent.sh" "$vmid" "${permanent_limits[@]}" "${CONFIG[MIN_RAM_AVAILABLE_MB]:-128}"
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
}

restore_update_resources() {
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
}
