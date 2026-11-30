#!/bin/bash
# Health verification, nonfatal trim and reboot observations.
# Sourced only by the guarded LXC update coordinator; shared transaction state
# remains in its owning shell. No work is performed when this library is sourced.

verify_update_health() {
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
}

check_update_reboot() {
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
}
