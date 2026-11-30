#!/bin/bash
# Live target identity, guest startup/readiness and original-state restoration.
# Sourced only by the guarded LXC update coordinator; shared transaction state
# remains in its owning shell. No work is performed when this library is sourced.

resolve_update_target() {
  target_record="$(bash "$target_script" "$target")" || fail "could not resolve LXC target '$target'"
  forge_parse_fields "$target_record" RECORD_FIELDS || fail "invalid LXC target record"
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
}

wait_for_guest_exec() {
  local timeout_seconds="$FORGE_LXC_READINESS_TIMEOUT"
  local started_seconds="$SECONDS"
  local elapsed_seconds

  bash "$log_write_script" "$log_file" INFO lifecycle_readiness_wait \
    "vmid=$vmid" \
    "initial_state=$initial_state" \
    "timeout_seconds=$timeout_seconds" || return 1

  if forge_lxc_wait_ready "$vmid" "$started_seconds" sh -c ':'; then
    elapsed_seconds=$((SECONDS - started_seconds))
    bash "$log_write_script" "$log_file" INFO lifecycle_ready \
      "vmid=$vmid" \
      "transport=pct_exec" \
      "wait_seconds=$elapsed_seconds" || return 1
    return 0
  fi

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

start_update_guest() {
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
}
