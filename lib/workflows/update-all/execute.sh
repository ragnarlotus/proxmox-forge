#!/bin/bash
# Execute the host and frozen LXC scope serially, retaining independent failure policy.
# Internal library sourced by the guarded bulk coordinator. Shared run state
# stays in the owning shell; sourcing this file performs no operations.

begin_bulk_update() {
  lxc_targets="${#vmids[@]}"
  host_failure_code=0
  lxc_started=false
  update_host=false
  if [[ "$mode" != lxc && "$mode" != selected && "$update_host_enabled" == true ]]; then
    update_host=true
  fi

  printf 'update_all=start mode=%s update_host=%s update_running_lxc=%s update_stopped_lxc=%s lxc_targets=%s\n' \
    "$mode" "$update_host" "$lxc_updates_enabled" "$update_stopped_lxc" "$lxc_targets"
}

execute_host_update() {
  if [[ "$update_host" == true ]]; then
    printf 'update_all_stage=start stage=host\n'
    host_attempted=true
    FORGE_RESULTS_AGGREGATE=bulk FORGE_APT_RESULT_FILE="${apt_result_dir:+$apt_result_dir/host}" \
      FORGE_RESULT_DETAIL_FILE="${apt_result_dir:+$apt_result_dir/result-host}" \
      bash "$host_update_script"
    host_result=$?
    collect_host_result


    if (( host_result != 0 )); then
      host_status=ERROR
      host_reason=update_failed
      host_exit="$host_result"
      host_failure_code="$host_result"
      # Host and LXC recovery points are independent. The already validated
      # guest scope must continue even when host backup/update fails.
      if [[ "$lxc_updates_enabled" == true && "$lxc_targets" -gt 0 ]]; then
        printf 'update_all_stage=failed stage=host exit_code=%s continuing_with_lxc=true\n' \
          "$host_result"
        printf 'WARNING: host update failed (exit code %s); continuing with selected LXCs\n' \
          "$host_result" >&2
      else
        printf 'update_all_stage=failed stage=host exit_code=%s continuing_with_lxc=false\n' \
          "$host_result"
      fi
    else
      host_status=OK
      host_reason=completed
      printf 'update_all_stage=success stage=host exit_code=0\n'
    fi
  elif [[ "$mode" != lxc && "$mode" != selected ]]; then
    printf 'update_all_stage=skipped stage=host reason=disabled\n'
  fi
}

execute_lxc_updates() {
  succeeded=0
  failed=0
  lxc_selection_mode=scope
  [[ "$mode" == selected ]] && lxc_selection_mode=explicit
  if [[ "$lxc_updates_enabled" == true ]]; then
    failed_targets=()

    printf 'update_all_stage=start stage=lxc targets=%s\n' "$lxc_targets"

    for vmid in "${vmids[@]}"; do
      printf 'update_all_target=start vmid=%s\n' "$vmid"

      lxc_started=true
      result_attempted[$vmid]=true
      FORGE_RESULTS_AGGREGATE=bulk FORGE_APT_RESULT_FILE="${apt_result_dir:+$apt_result_dir/lxc-$vmid}" \
        FORGE_APP_RESULT_FILE="${apt_result_dir:+$apt_result_dir/app-$vmid}" \
        FORGE_RESULT_DETAIL_FILE="${apt_result_dir:+$apt_result_dir/result-lxc-$vmid}" \
        bash "$lxc_update_script" "$vmid" "$lxc_selection_mode"
      target_result=$?
      collect_lxc_result "$vmid"


      if (( target_result == 0 )); then
        result_status[$vmid]=OK
        result_reason[$vmid]=completed
        succeeded=$((succeeded + 1))
        printf 'update_all_target=success vmid=%s exit_code=0\n' "$vmid"
      else
        result_status[$vmid]=ERROR
        result_reason[$vmid]=update_failed
        result_exit[$vmid]="$target_result"
        failed=$((failed + 1))
        failed_targets+=("$vmid (exit code $target_result)")
        printf 'update_all_target=failed vmid=%s exit_code=%s\n' "$vmid" "$target_result"
      fi
    done

    if (( failed != 0 )); then
      printf 'update_all_stage=failed stage=lxc total=%s succeeded=%s failed=%s exit_code=1\n' \
        "$lxc_targets" "$succeeded" "$failed"
      if (( host_failure_code != 0 )); then
        printf 'update_all=failed stage=host exit_code=%s lxc_started=%s lxc_succeeded=%s lxc_failed=%s\n' \
          "$host_failure_code" "$lxc_started" "$succeeded" "$failed"
        printf '\nForge update summary: host FAILED (exit code %s); ' "$host_failure_code"
        if (( succeeded > 0 )); then
          overall_status=PARTIAL
        else
          overall_status=FAILED
        fi
      else
        printf 'update_all=failed stage=lxc total=%s succeeded=%s failed=%s exit_code=1\n' \
          "$lxc_targets" "$succeeded" "$failed"
        printf '\nForge update summary: '
        if [[ "$mode" != lxc && "$mode" != selected ]]; then
          if [[ "$update_host" == true ]]; then
            printf 'host SUCCESS; '
          else
            printf 'host skipped; '
          fi
        fi
        overall_status=FAILED
      fi
      printf '%s LXCs selected, %s succeeded, %s failed; overall %s.\n' \
        "$lxc_targets" "$succeeded" "$failed" "$overall_status"
      for failed_target in "${failed_targets[@]}"; do
        printf '  Failed LXC: %s\n' "$failed_target"
      done
      if (( host_failure_code != 0 )); then
        exit "$host_failure_code"
      fi
      exit 1
    fi

    printf 'update_all_stage=success stage=lxc total=%s succeeded=%s failed=0 exit_code=0\n' \
      "$lxc_targets" "$succeeded"
  else
    printf 'update_all_stage=skipped stage=lxc reason=scheduled_not_authorized\n'
  fi
}
