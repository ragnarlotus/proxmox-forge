#!/bin/bash
# Check frozen guest capacity and backup-only recovery before any update.
# Internal library sourced by the guarded bulk coordinator. Shared run state
# stays in the owning shell; sourcing this file performs no operations.

preflight_check() {
  if [[ "${FORGE_UI_UNIFIED:-}" == true ]]; then
    printf 'preflight=check name=%s\n' "$1"
  fi
}

check_update_preflight() {
  # Verify all selected running LXCs before updating the host or any guest.
  # Collect both measurements together, retaining the original validation order.
  local -A preflight_memory_kb=()
  if (( ${#vmids[@]} )); then preflight_check root_space; fi
  for vmid in "${vmids[@]}"; do
    # A stopped LXC cannot answer pct exec until update.sh starts it.
    # The per-target requirements phase checks its space after startup.
    if [[ "${result_state[$vmid]}" == stopped ]]; then
      continue
    fi
    capacity="$(bash "$capacity_script" "$vmid")" || {
      result_not_run_detail="LXC $vmid resource inspection failed"
      fail "could not inspect root space and memory of LXC $vmid; no updates started"
    }
    if [[ ! "$capacity" =~ ^root_free_kb=([0-9]+|unknown)\ mem_available_kb=([0-9]+|unknown)$ ]]; then
      result_not_run_detail="LXC $vmid resource inspection failed"
      fail "invalid resource inspection for LXC $vmid; no updates started"
    fi
    root_free_kb="${BASH_REMATCH[1]}"
    preflight_memory_kb[$vmid]="${BASH_REMATCH[2]}"
    bash "$root_space_script" "$vmid" "${CONFIG[MIN_ROOT_DISK_FREE_MB]}" "$root_free_kb" || {
      result_not_run_detail="LXC $vmid root space preflight failed"
      fail "LXC $vmid root space preflight failed; no updates started"
    }
  done

  # Memory preflight for the frozen running LXC scope, before any mutations.
  if (( ${#vmids[@]} )); then preflight_check memory; fi
  for vmid in "${vmids[@]}"; do
    if [[ "${result_state[$vmid]}" == stopped ]]; then
      continue
    fi
    bash "$memory_script" "$vmid" "${CONFIG[MIN_RAM_AVAILABLE_MB]}" "${preflight_memory_kb[$vmid]}" || {
      result_not_run_detail="LXC $vmid memory preflight failed"
      fail "LXC $vmid memory preflight failed; no updates started"
    }
  done

  unset preflight_memory_kb

  # Validate backup-only recovery for every selected LXC before mutations.
  if [[ "${FORGE_RESOURCE_PLAN_READY:-}" != true || "${FORGE_LXC_BACKUP_PREFLIGHT_OK:-}" != true ]]; then
    preflight_check revalidate_recovery
    bash "$conflicts_script" "${vmids[@]}" || {
      result_not_run_detail="LXC backup-only recovery protection conflicts detected"
      fail "LXC protection conflicts detected; no updates started"
    }
    export FORGE_LXC_BACKUP_PREFLIGHT_OK=true
  fi
}
