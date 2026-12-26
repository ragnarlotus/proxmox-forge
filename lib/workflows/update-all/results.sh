#!/bin/bash
# Own result handoff, aggregate validated observations and publish the final inventory and outcome.
# Internal library sourced by the guarded bulk coordinator. Shared run state
# stays in the owning shell; sourcing this file performs no operations.

initialize_bulk_results() {
  host_name=""
  host_status=SKIPPED
  host_reason=host_disabled
  host_selected=false
  host_attempted=false
  host_exit=""
  host_apt="-"
  host_platform="-"
  host_detail=""
  host_failed_stage="-"
  host_recovery="-"
  if [[ "$mode" != lxc && "$mode" != selected ]]; then
    if [[ -v FORGE_HOST_FQDN ]]; then
      host_name="$FORGE_HOST_FQDN"
    else
      host_name="$(hostname -f)" || fail "could not read host FQDN for inventory"
    fi
    [[ "$host_name" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || fail "invalid host FQDN"
    if [[ "$update_host_enabled" == true ]]; then
      host_selected=true
      host_status=NOT_RUN
      host_reason=not_started
    fi
  fi

  # Private, disposable handoff for measured APT counts from nested updates.
  # Missing reporting storage never changes which guests update or their exit code.
  apt_result_dir="$(mktemp -d)" || {
    apt_result_dir=""
    printf 'WARNING: cannot create APT result handoff directory\n' >&2
  }
  result_not_run_reason=preflight_blocked
  result_not_run_detail=""
  inventory_ready=true
}

emit_final_inventory() {
  trap - EXIT
  local -a final_records=()
  [[ "$inventory_ready" == true ]] || return 0
  # Scheduled results describe the authorized scope, not the entire
  # validation inventory. Keep authorized skips and blockers, regardless
  # of the eventual eligibility decision. Manual inventories are unchanged.
  if [[ "$mode" != lxc && "$mode" != selected &&
        ( "$mode" != scheduled || "$host_selected" == true ) ]]; then
    if [[ "$host_status" == NOT_RUN ]]; then host_reason="$result_not_run_reason"; fi
    if forge_result_print host HOST "$host_name" "$host_selected" "$host_attempted" \
      "$host_status" "$host_reason" "$host_exit" "$host_apt" "-" "-" "-" \
      "$host_detail" "$host_failed_stage" "$host_recovery" "$host_platform"; then
      final_records+=("$FORGE_RESULT_LAST_RECORD")
    else
      printf 'ERROR: could not print host result record\n' >&2
    fi
  fi
  local id reason selected
  for id in "${result_ids[@]}"; do
    if [[ "$mode" == scheduled && -z "${requested_set[$id]+x}" ]]; then
      continue
    fi
    reason="${result_reason[$id]}"
    if [[ "${result_status[$id]}" == NOT_RUN ]]; then reason="$result_not_run_reason"; fi
    selected=false
    [[ "${result_policy[$id]}" == eligible ]] && selected=true
    local detail="${result_detail[$id]}"
    if [[ "${result_status[$id]}" == NOT_RUN && -n "$result_not_run_detail" ]]; then
      detail="$(forge_result_encode "NOT RUN: $result_not_run_detail")"
    fi
    if forge_result_print lxc "$id" "${result_name[$id]}" "$selected" \
      "${result_attempted[$id]}" "${result_status[$id]}" "$reason" "${result_exit[$id]}" "${result_apt[$id]}" \
      "${result_app_before[$id]}" "${result_app_after[$id]}" "${result_app_repository[$id]}" \
      "$detail" "${result_failed_stage[$id]}" "${result_recovery[$id]}" "-" \
      "${result_os_before[$id]}" "${result_os_after[$id]}" "${result_os_target[$id]}"; then
      final_records+=("$FORGE_RESULT_LAST_RECORD")
    else
      printf 'ERROR: could not print result for LXC %s\n' "$id" >&2
    fi
  done
  forge_result_render "${final_records[@]}"
  if [[ -n "$apt_result_dir" ]]; then
    rm -rf -- "$apt_result_dir" ||
      printf 'WARNING: could not remove APT result handoff directory\n' >&2
  fi
  return 0
}

collect_host_result() {
  if [[ -n "$apt_result_dir" && -f "$apt_result_dir/host" ]]; then
    apt_value="$(< "$apt_result_dir/host")"
    [[ "$apt_value" =~ ^[0-9]+$ ]] && host_apt="$apt_value"
  fi

  if [[ -n "$apt_result_dir" && -f "$apt_result_dir/result-host" ]]; then
    IFS=$'\t' read -r detail stage recovery platform < "$apt_result_dir/result-host"
    if [[ "$detail" =~ ^([A-Za-z0-9_.~-]|%[0-9A-F]{2})+$ && \
          ( "$stage" == "-" || "$stage" =~ ^[a-z][a-z0-9_-]*$ ) && \
          ( "$recovery" == "-" || "$recovery" == success || "$recovery" == disabled || "$recovery" == unavailable || "$recovery" =~ ^failed:[0-9]+$ ) ]]; then
      host_detail="$detail"
      host_failed_stage="$stage"
      host_recovery="$recovery"
      if [[ "$platform" =~ ^([A-Za-z0-9_.~-]|%[0-9A-F]{2})+$ ]]; then
        host_platform="$platform"
      fi
    fi
  fi
}

collect_lxc_result() {
  local vmid="$1" os_before os_after os_target
  if [[ -n "$apt_result_dir" && -f "$apt_result_dir/lxc-$vmid" ]]; then
    apt_value="$(< "$apt_result_dir/lxc-$vmid")"
    [[ "$apt_value" =~ ^[0-9]+$ ]] && result_apt[$vmid]="$apt_value"
  fi

  if [[ -n "$apt_result_dir" && -f "$apt_result_dir/app-$vmid" ]]; then
    IFS=$'\t' read -r app_before app_after app_repository < "$apt_result_dir/app-$vmid"
    if [[ "$app_before" == "-" || "$app_before" =~ ^v?[0-9][A-Za-z0-9._+~:-]*$ ]]; then
      if [[ "$app_after" == "-" || "$app_after" =~ ^v?[0-9][A-Za-z0-9._+~:-]*$ ]]; then
        result_app_before[$vmid]="$app_before"
        result_app_after[$vmid]="$app_after"
      fi
    fi
    if forge_result_app_url_valid "$app_repository"; then
      result_app_repository[$vmid]="$app_repository"
    fi
  fi

  if [[ -n "$apt_result_dir" && -f "$apt_result_dir/result-lxc-$vmid" ]]; then
    # Four legacy fields, optionally followed by the attempted OS migration triple.
    # LXC records have no host platform, so the fourth field must be "-".
    IFS=$'\t' read -r detail stage recovery platform os_before os_after os_target < "$apt_result_dir/result-lxc-$vmid"
    if [[ "$detail" =~ ^([A-Za-z0-9_.~-]|%[0-9A-F]{2})+$ && \
          ( "$stage" == "-" || "$stage" =~ ^[a-z][a-z0-9_-]*$ ) && \
          ( "$recovery" == "-" || "$recovery" == success || "$recovery" == disabled || "$recovery" == unavailable || "$recovery" =~ ^failed:[0-9]+$ ) && \
          "$platform" == "-" ]]; then
      result_detail[$vmid]="$detail"
      result_failed_stage[$vmid]="$stage"
      result_recovery[$vmid]="$recovery"
      if [[ -n "$os_before" && -n "$os_after" && "$os_target" == debian:* ]] &&
         forge_result_os_valid "$os_before" && forge_result_os_valid "$os_after" &&
         forge_result_os_valid "$os_target"; then
        result_os_before[$vmid]="$os_before"
        result_os_after[$vmid]="$os_after"
        result_os_target[$vmid]="$os_target"
      fi
    fi
  fi
}

finish_bulk_update() {
  # A failed host always makes the combined CLI run fail, even if every
  # selected guest updated successfully. Preserve the original host exit code.
  if (( host_failure_code != 0 )); then
    printf 'update_all=failed stage=host exit_code=%s lxc_started=%s lxc_succeeded=%s lxc_failed=0\n' \
      "$host_failure_code" "$lxc_started" "$succeeded"
    if (( succeeded > 0 )); then
      overall_status=PARTIAL
    else
      overall_status=FAILED
    fi
    printf '\nForge update summary: host FAILED (exit code %s); ' "$host_failure_code"
    if [[ "$lxc_updates_enabled" == true ]]; then
      printf '%s LXCs selected, %s succeeded, 0 failed; overall %s.\n' \
        "$lxc_targets" "$succeeded" "$overall_status"
    else
      printf 'LXC updates skipped (disabled); overall FAILED.\n'
    fi
    exit "$host_failure_code"
  fi

  printf 'update_all=success mode=%s update_host=%s update_running_lxc=%s update_stopped_lxc=%s lxc_targets=%s\n' \
    "$mode" "$update_host" "$lxc_updates_enabled" "$update_stopped_lxc" "$lxc_targets"

  printf '\nForge update summary: '
  if [[ "$mode" != lxc && "$mode" != selected ]]; then
    if [[ "$update_host" == true ]]; then
      printf 'host SUCCESS; '
    else
      printf 'host skipped; '
    fi
  fi
  if [[ "$lxc_updates_enabled" == true ]]; then
    printf '%s LXCs selected, %s succeeded, 0 failed; overall SUCCESS.\n' \
      "$lxc_targets" "$succeeded"
  else
    printf 'LXC updates skipped (disabled); overall SUCCESS.\n'
  fi
}
