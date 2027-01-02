#!/bin/bash
# Advisory check coordinator: resolve the scope, inspect each target once,
# restore initially stopped guests, and render the complete discovery snapshot.
# Sourced by the guarded CLI; never invokes protected update workflows.

forge_check_cleanup() {
  local rc=$?
  trap - EXIT HUP INT TERM
  if ! forge_inspection_restore; then
    forge_tr check.restore_failed "vmid=$forge_inspection_vmid" >&2
    (( rc != 0 )) || rc=1
  fi
  cleanup_run_state "$rc"
  exit "$rc"
}

# Explicit selection shares the existing exact resolver; automatic selection
# uses the same inventory and policy as list-targets. All identities are
# established before even the host refresh or the first temporary startup.
forge_check_select() {
  local mode="$1" records
  shift
  check_ids=()
  [[ "$mode" != host ]] || return 0
  ensure_lxc_environment
  source "$FORGE_DIR/lib/lxc/targets/target-records.sh" || fail "cannot load LXC target records"
  case "$mode" in
    selected)
      if (( $# > 1 )); then collect_lxc_snapshot; fi
      resolve_lxc_ids check "$@"
      forge_lxc_load_snapshot "$lxc_snapshot" || fail "invalid selected LXC inventory"
      check_ids=("${resolved_ids[@]}")
      ;;
    all|lxc)
      records="$(bash "$LXC_LIST_TARGETS_SCRIPT" "${CONFIG[UPDATE_STOPPED_LXC]}" "${CONFIG[EXCLUDE]}")" ||
        fail "could not select automatic LXCs; no checks started"
      forge_lxc_load_snapshot "$records" || fail "invalid selected LXC inventory"
      check_ids=("${FORGE_INVENTORY_IDS[@]}")
      ;;
    *) fail "invalid check scope" ;;
  esac
}

forge_check_run() {
  local mode="$1" notify="$2" host_selected=false hostname="" vmid name record initial_state prefix
  local index=0 total row routine aborted=false
  local -a check_ids=() rows=()
  shift 2
  [[ "$notify" =~ ^(none|disabled|enabled)$ ]] || fail "invalid check notification mode"
  [[ "$mode" =~ ^(host|all|lxc|selected)$ ]] || fail "invalid check scope"
  [[ "$mode" != selected || $# -gt 0 ]] || fail "missing explicit targets"
  [[ "$mode" == selected || $# -eq 0 ]] || fail "invalid check arguments"
  if [[ "$mode" == host && "${CONFIG[UPDATE_HOST]}" != true ]]; then
    forge_tr check.host_disabled >&2
    exit 1
  fi
  if [[ ( "$mode" == host || "$mode" == all ) && "${CONFIG[UPDATE_HOST]}" == true ]]; then
    host_selected=true
    command -v pveversion >/dev/null 2>&1 || fail "pveversion is not available; Forge checks require a Proxmox VE host"
    hostname="$(hostname -f)" || fail "could not determine Proxmox host FQDN"
    [[ "$hostname" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || fail "invalid Proxmox host FQDN"
  fi
  forge_check_select "$mode" "$@"

  source "$FORGE_DIR/lib/discovery/routine.sh" || fail "cannot load routine discovery"
  source "$FORGE_DIR/lib/lxc/os/discovery.sh" || fail "cannot load OS discovery"
  source "$FORGE_DIR/lib/lxc/checks/inspection.sh" || fail "cannot load LXC inspection helper"
  [[ -r "$FORGE_DIR/lib/workflows/check-output.py" ]] || fail "check report workflow is unavailable"
  trap forge_check_cleanup EXIT
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM
  total="${#check_ids[@]}"
  [[ "$host_selected" != true ]] || ((total+=1))

  if [[ "$host_selected" == true ]]; then
    ((index+=1))
    forge_tr check.inspect "index=$index" "total=$total" >&2 || exit 1
    prefix="check_target type=host vmid=HOST name=$hostname"
    if routine="$(forge_discover_routine_report host true false false "${CONFIG[HOOKS_DIR]}")"; then
      rows+=("$prefix inspection=ok $routine os_status=disabled")
    else
      rows+=("$prefix inspection=discovery_failed")
    fi
  fi

  for vmid in "${check_ids[@]}"; do
    record="${FORGE_INVENTORY_RECORDS[$vmid]}"
    forge_lxc_parse_record "$record" || fail "invalid selected LXC record"
    [[ "$LXC_ID" == "$vmid" && "$LXC_TEMPLATE" == false ]] || fail "invalid selected LXC identity"
    name="$LXC_NAME" initial_state="$LXC_STATE"
    prefix="check_target type=lxc vmid=$vmid name=$name"
    if [[ "$aborted" == true ]]; then
      rows+=("$prefix inspection=not_inspected")
      continue
    fi
    ((index+=1))
    forge_tr check.inspect "index=$index" "total=$total" >&2 || exit 1
    # Deliberately revalidate the canonical identity, template flag and state
    # immediately before inspecting or starting the selected guest.
    if ! row="$(bash "$LXC_GET_TARGET_SCRIPT" "$vmid")" || [[ "$row" != "$record" ]]; then
      rows+=("$prefix inspection=changed")
      continue
    fi
    if [[ "$initial_state" == stopped ]]; then
      forge_tr check.inspect_stopped "vmid=$vmid" "name=$name" >&2 || exit 1
      if ! forge_inspection_start "$vmid"; then
        if forge_inspection_restore; then
          rows+=("$prefix inspection=startup_failed")
        else
          rows+=("$prefix inspection=restore_failed")
          aborted=true
        fi
        continue
      fi
    fi

    # OS discovery remains advisory. Do not review compatibility or
    # authorize a migration here; retain the shared stable reference.
    if forge_os_discover "$vmid" "$name" &&
       routine="$(forge_discover_routine_report "$vmid" "${CONFIG[UPDATE_LXC_PACKAGES]}" \
         "${CONFIG[UPDATE_LXC_APPLICATION]}" "${CONFIG[RUN_UPDATE_HOOKS]}" "${CONFIG[HOOKS_DIR]}")"; then
      row="inspection=ok $routine os_status=$forge_os_status os_id=$forge_os_id os_from=$forge_os_from os_stable=$forge_os_stable os_target=$forge_os_target os_codename=$forge_os_codename os_reason=$forge_os_reason"
    else
      row="inspection=discovery_failed"
    fi
    if ! forge_inspection_restore; then
      row="inspection=restore_failed"
      aborted=true
    fi
    rows+=("$prefix $row")
  done

  # Consume the single immutable advisory snapshot for console and optional
  # email. No persistent files, update history, or repeated inspection.
  python3 "$FORGE_DIR/lib/workflows/check-output.py" "$notify" 200>&- <<< "$(printf '%s\n' "${rows[@]}")"
}
