#!/bin/bash
# Run-wide log initialization, completion and elapsed-time presentation.
# Internal sourced library; functions run in the owning Forge shell.

# F141: open the run log in the same shell that owns execution and final status.
# Utility commands do not create execution logs.
initialize_run_log() {
case "${1:-}:${2:-}" in
  host:update|lxc:update|update:all|update:scheduled)
    # Only the actual update owner needs the FQDN. For persistent updates
    # this runs inside the worker, after the launcher has handed off the lock.
    FORGE_HOST_FQDN="$(hostname -f 2>/dev/null)" || fail "could not determine Proxmox host FQDN"
    [[ "$FORGE_HOST_FQDN" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || fail "invalid Proxmox host FQDN"
    export FORGE_HOST_FQDN
    run_log_init="$FORGE_DIR/lib/logging/init.sh"
    run_log_write="$FORGE_DIR/lib/logging/write.sh"
    [[ -r "$run_log_init" && -r "$run_log_write" ]] || fail "run logging helpers are unavailable"
    run_log="$(bash "$run_log_init" "${CONFIG[LOG_DIR]}" "${CONFIG[LOG_KEEP]}" run "$run_id")" || \
      fail "could not initialize general log for Forge run"
    export FORGE_RUN_LOG="$run_log"
    if [[ "${FORGE_UI_UNIFIED:-}" == true ]]; then
      printf 'preflight=log_ready\n'
    fi
    run_started_epoch="$(date +%s)" || fail "could not measure Forge run start"
    bash "$run_log_write" "$run_log" INFO run_start \
      "run_id=$run_id" "command=$command_name" || fail "could not record Forge run start"
    if [[ "${FORGE_RESOURCE_PLAN_READY:-}" == true ]]; then
      for vmid in "${prepared_ids[@]}"; do
        printf '%s\n' "${FORGE_PLAN_ROWS[$vmid]}" >> "$run_log" ||
          fail "could not record LXC resource decision"
      done
    fi
    ;;
esac

}

finish_run_log() {
  local exit_code="$1" finished_epoch="" duration_seconds=""
  local -a fields=("run_id=$run_id" "exit_code=$exit_code")
  if [[ -n "${FORGE_RUN_LOG:-}" ]]; then
    # Do not invent an elapsed time when a clock read fails.
    finished_epoch="$(date +%s)" || finished_epoch=""
    if [[ "${run_started_epoch:-}" =~ ^[0-9]+$ && "$finished_epoch" =~ ^[0-9]+$ ]] &&
       (( finished_epoch >= run_started_epoch )); then
      duration_seconds=$((finished_epoch - run_started_epoch))
      fields+=("duration_seconds=$duration_seconds")
    fi
    bash "$FORGE_DIR/lib/logging/write.sh" "$FORGE_RUN_LOG" INFO run_end \
      "${fields[@]}" || \
      printf 'WARNING: could not record Forge run completion: %s\n' "$FORGE_RUN_LOG" >&2
    if [[ -n "$duration_seconds" ]]; then
      local duration=""
      if (( duration_seconds >= 3600 )); then
        printf -v duration '%d h %d m %d s' \
          "$((duration_seconds / 3600))" "$(((duration_seconds % 3600) / 60))" "$((duration_seconds % 60))"
      elif (( duration_seconds >= 60 )); then
        printf -v duration '%d m %d s' \
          "$((duration_seconds / 60))" "$((duration_seconds % 60))"
      else
        printf -v duration '%d s' "$duration_seconds"
      fi
      if [[ "${FORGE_UI_UNIFIED:-}" == true ]]; then
        printf 'forge_run_duration=%s\n' "$duration"
      else
        forge_tr cli.run_duration "duration=$duration"
      fi
    fi
  fi
}
