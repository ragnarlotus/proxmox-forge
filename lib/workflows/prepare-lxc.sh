#!/bin/bash
# Resolve and freeze the LXC scope, validate protection and obtain resource authorization.
# Internal sourced library; functions run in the owning Forge shell.

ensure_lxc_environment() {
  [[ "${FORGE_LXC_ENVIRONMENT_READY:-}" == "$run_id" ]] && return 0
  [[ -r "$LXC_ENVIRONMENT_SCRIPT" ]] || fail "LXC environment helper is not readable: $LXC_ENVIRONMENT_SCRIPT"
  bash "$LXC_ENVIRONMENT_SCRIPT" >/dev/null || fail "LXC environment check failed"
  export FORGE_LXC_ENVIRONMENT_READY="$run_id"
}

# Check the exact LXC scope before any mutation; config values were already validated.
check_lxc_conflicts() {
  [[ -r "$LXC_CONFLICTS_SCRIPT" ]] || fail "LXC conflict checker is not readable"
  bash "$LXC_CONFLICTS_SCRIPT" "$@" || \
    fail "LXC protection conflicts detected; no updates started"
  export FORGE_LXC_BACKUP_PREFLIGHT_OK=true
}

# Obtain authorization for the complete LXC scope before any update or
# persistent worker is launched. The guarded lock file is also the single
# use handoff; a changed configuration/scope or lost handoff fails closed.
# Resolve manual and scheduled identifiers against the shared initial inventory.
declare -a resolved_ids=() prepared_ids=()
lxc_snapshot="" snapshot_loaded=false
scheduled_allowlist=""
resolve_lxc_ids() {
  local policy="$1" target record vmid action=updates verb=updated
  [[ "$policy" != check ]] || { action=checks; verb=checked; }
  shift
  local -A resolved_seen=()
  resolved_ids=()
  for target in "$@"; do
    if [[ "$policy" != scheduled && "$target" == all ]]; then
      fail "'all' cannot be combined with explicit LXC targets"
    fi
    if [[ "$snapshot_loaded" == true ]]; then
      record="$(forge_lxc_resolve_snapshot "$target")"
    else
      record="$(bash "$LXC_GET_TARGET_SCRIPT" "$target")"
    fi
    if (( $? != 0 )); then
      if [[ "$policy" == scheduled ]]; then
        fail "could not resolve authorized scheduled LXC '$target'; no updates started"
      fi
      fail "could not resolve LXC target '$target'; no $action started"
    fi
    forge_lxc_parse_record "$record" || fail "invalid LXC target record"
    vmid="$LXC_ID"
    if [[ "$policy" != scheduled ]]; then
      [[ "$LXC_TEMPLATE" == false ]] ||
        fail "LXC $vmid is a template and cannot be $verb"
    fi
    [[ -z "${resolved_seen[$vmid]+x}" ]] ||
      fail "LXC $vmid was selected more than once; no $action started"
    resolved_seen[$vmid]=true
    resolved_ids+=("$vmid")
    if [[ "$snapshot_loaded" != true ]]; then
      lxc_snapshot+="$record"$'\n'
    fi
  done
}

collect_lxc_snapshot() {
  lxc_snapshot="$(bash "$LXC_GET_TARGET_SCRIPT" --inventory all)" ||
    fail "could not read complete LXC inventory; no updates started"
  forge_lxc_load_snapshot "$lxc_snapshot" ||
    fail "invalid LXC inventory; no updates started"
  snapshot_loaded=true
}

prepare_lxc_resource_plan() {
  case "${1:-}:${2:-}" in
    lxc:update|update:all|update:scheduled) ;;
    *) return 0 ;;
  esac
  # Consent still belongs to the foreground CLI. Compact mode owns the
  # entire display, including the preflight transcript and questions.
  if [[ "${FORGE_PERSISTENT_INNER:-}" != 1 ]]; then
    if [[ "${FORGE_UI_UNIFIED:-}" != true ]]; then
      forge_tr progress.title >&2 || fail "cannot present preflight"
      forge_tr progress.preflight >&2 || fail "cannot present preflight"
      printf '\n' >&2
    fi
    forge_tr resource.plan.selecting >&2 || fail "cannot present preflight"
  elif [[ "${FORGE_UI_UNIFIED:-}" == true ]]; then
    printf 'preflight=check name=revalidate_scope\n'
  fi
  source "$FORGE_DIR/lib/lxc/targets/target-records.sh" || fail "cannot load LXC inventory helper"
  source "$FORGE_DIR/lib/lxc/targets/exclusions.sh" || fail "cannot load LXC exclusion helper"
  local target record vmid line plan="" mode=manual policy
  local -a selection_args=("${CONFIG[UPDATE_STOPPED_LXC]}" "${CONFIG[EXCLUDE]}")
  case "${1:-}:${2:-}" in
    lxc:update)
      [[ $# -ge 3 ]] || fail "usage: forge lxc update TARGET [TARGET...]|all"
      ensure_lxc_environment
      if [[ "$3" == all ]]; then
        [[ $# -eq 3 ]] || fail "'all' cannot be combined with explicit LXC targets"
        collect_lxc_snapshot
      else
        if (( $# > 3 )); then collect_lxc_snapshot; fi
        resolve_lxc_ids explicit "${@:3}"
        prepared_ids=("${resolved_ids[@]}")
      fi
      ;;
    update:all)
      [[ $# -eq 2 ]] || fail "usage: forge update all|scheduled"
      ensure_lxc_environment
      collect_lxc_snapshot
      ;;
    update:scheduled)
      [[ $# -eq 2 ]] || fail "usage: forge update all|scheduled"
      [[ "${CONFIG[SCHEDULED_UPDATE_HOST]}" == true || -n "${CONFIG[SCHEDULED_UPDATE_LXC]}" ]] ||
        fail "scheduled updates have no authorized targets"
      mode=unattended
      if [[ -n "${CONFIG[SCHEDULED_UPDATE_LXC]}" ]]; then
        ensure_lxc_environment
        collect_lxc_snapshot
        local -a authorized=()
        IFS=',' read -r -a authorized <<< "${CONFIG[SCHEDULED_UPDATE_LXC]}"
        for vmid in "${!authorized[@]}"; do
          target="${authorized[$vmid]}"
          target="${target#"${target%%[![:space:]]*}"}"
          authorized[$vmid]="${target%"${target##*[![:space:]]}"}"
        done
        resolve_lxc_ids scheduled "${authorized[@]}"
        scheduled_allowlist="$(IFS=,; printf '%s' "${resolved_ids[*]}")"
      fi
      selection_args+=("$scheduled_allowlist")
      ;;
    *) return 0 ;;
  esac
  if (( ${#prepared_ids[@]} == 0 )) && [[ "$mode" != unattended || -n "$scheduled_allowlist" ]]; then
    for vmid in "${FORGE_INVENTORY_IDS[@]}"; do
      forge_lxc_parse_record "${FORGE_INVENTORY_RECORDS[$vmid]}" || fail "invalid LXC target record"
      policy="$(forge_lxc_policy "${selection_args[@]}")" || fail "invalid LXC selection policy"
      [[ "$policy" != eligible ]] || prepared_ids+=("$vmid")
    done
  fi

  # Keep the observed records under the existing global lock. The planner
  # uses the initial snapshot, while the persistent worker collects a fresh
  # one and passes that revalidation to the bulk coordinator.
  forge_lxc_load_snapshot "$lxc_snapshot" || fail "invalid initial LXC inventory"
  for vmid in "${FORGE_INVENTORY_IDS[@]}"; do
    printf 'inventory\t%s\n' "${FORGE_INVENTORY_RECORDS[$vmid]}" >> "$LOCK_FILE" ||
      fail "cannot record LXC inventory"
  done
  printf 'meta\tlxc_inventory_complete\ttrue\n' >> "$LOCK_FILE" || fail "cannot complete LXC inventory"
  export FORGE_LXC_SNAPSHOT_READY=initial
  if [[ "${FORGE_PERSISTENT_INNER:-}" == 1 ]]; then
    export FORGE_LXC_SNAPSHOT_READY=revalidated
  fi

  # Never silently drop a host's existing local scripts. The administrator
  # must classify each legacy script explicitly before running the new hooks.
  if [[ "${CONFIG[RUN_UPDATE_HOOKS]}" == true ]]; then
    for vmid in "${prepared_ids[@]}"; do
      if [[ -d "$FORGE_DIR/scripts.d/$vmid" ]]; then
        local legacy_script
        legacy_script="$(find "$FORGE_DIR/scripts.d/$vmid" -maxdepth 1 -type f -name '*.sh' -print -quit)" ||
          fail "cannot inspect legacy scripts for LXC $vmid"
        [[ -z "$legacy_script" ]] ||
          fail "migrate legacy scripts.d/$vmid/*.sh to hooks.d/$vmid/<phase>/ before updating"
      fi
    done
  fi
  source "$FORGE_DIR/lib/lxc/resources/decisions.sh" || fail "resource decision helper is unavailable"
  if [[ "${FORGE_PERSISTENT_INNER:-}" == 1 ]]; then
    [[ "$handoff_valid" == true && "$handoff_config" == "$(grep '^config' "$LOCK_FILE")" ]] ||
      fail "missing or stale persistent resource authorization; no updates started"
    printf '%s\n' "$handoff_plan" >> "$LOCK_FILE" || fail "cannot restore resource authorization"
  else
    forge_tr resource.plan.recovery >&2 || fail "cannot present preflight"
    check_lxc_conflicts "${prepared_ids[@]}"
    if (( ${#prepared_ids[@]} )); then
      printf '\n' >&2
      plan="$(bash "$FORGE_DIR/lib/lxc/resources/plan.sh" "$mode" "${prepared_ids[@]}")" ||
        fail "resource authorization planning failed; no updates started"
      while IFS= read -r line; do
        [[ -n "$line" ]] || fail "empty resource plan record"
        printf 'plan\t%s\n' "$line" >> "$LOCK_FILE" || fail "cannot record resource authorization"
      done <<< "$plan"
    fi
    printf 'meta\tresource_plan_complete\ttrue\n' >> "$LOCK_FILE" || fail "cannot complete resource authorization"
  fi
  forge_resource_load_plan && forge_resource_check_scope "${prepared_ids[@]}" ||
    fail "resource authorization does not match selected targets; no updates started"
  if [[ "$mode" == unattended ]]; then
    for vmid in "${prepared_ids[@]}"; do
      [[ "${FORGE_PLAN_DECISION[$vmid]}" != approved ]] || fail "unattended resource increase refused"
      [[ "${FORGE_PLAN_OS_DECISION[$vmid]:-}" != approved ]] || fail "unattended OS migration authorization refused"
    done
  fi
  # Revalidate identity/state against the fresh worker inventory and recovery
  # after the persistent lock handoff.
  if [[ "${FORGE_PERSISTENT_INNER:-}" == 1 ]]; then
    if [[ "${FORGE_UI_UNIFIED:-}" == true ]]; then
      printf 'preflight=check name=revalidate_recovery\n'
    fi
    for vmid in "${prepared_ids[@]}"; do
      forge_lxc_parse_record "${FORGE_INVENTORY_RECORDS[$vmid]}" &&
        forge_resource_check_identity "$vmid" "$LXC_NAME" "$LXC_STATE" ||
        fail "LXC $vmid changed identity or state after resource planning"
    done
    check_lxc_conflicts "${prepared_ids[@]}"
  fi
  export FORGE_RESOURCE_PLAN_READY=true
}

# validate-config reports conflicts for the automatic LXC scope.
check_automatic_lxc_conflicts() {
  local records line
  local -a selected=()

  ensure_lxc_environment
  records="$(bash "$LXC_LIST_TARGETS_SCRIPT" "${CONFIG[UPDATE_STOPPED_LXC]}" "${CONFIG[EXCLUDE]}")" || fail "could not select automatic LXCs"
  while IFS= read -r line; do
    [[ -n "$line" ]] || continue
    [[ "$line" =~ (^|[[:space:]])vmid=([0-9]+) ]] || fail "invalid target record: $line"
    selected+=("${BASH_REMATCH[2]}")
  done <<<"$records"
  check_lxc_conflicts "${selected[@]}"
}
