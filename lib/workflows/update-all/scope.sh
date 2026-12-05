#!/bin/bash
# Classify inventory, freeze the effective scope and revalidate authorization.
# Internal library sourced by the guarded bulk coordinator. Shared run state
# stays in the owning shell; sourcing this file performs no operations.

configure_update_scope() {
  # F121: Scheduled runs have independent positive authorization.
  # Manual UPDATE_HOST cannot widen the scheduled scope. The stopped-LXC
  # policy applies to both automatic modes; explicit CLI targets override it.
  update_stopped_lxc="${CONFIG[UPDATE_STOPPED_LXC]}"
  lxc_updates_enabled=true
  update_host_enabled="${CONFIG[UPDATE_HOST]}"
  selection_args=("$update_stopped_lxc" "${CONFIG[EXCLUDE]}")
  if [[ "$mode" == scheduled ]]; then
    # Mark this run for the shared F237 notification policy, including when
    # the coordinator is invoked without the public CLI in isolated tests.
    export FORGE_SCHEDULED_MODE=scheduled
    update_host_enabled="${CONFIG[SCHEDULED_UPDATE_HOST]}"
    lxc_updates_enabled=false
    scheduled_allowlist="$1"
    [[ -z "$scheduled_allowlist" || "$scheduled_allowlist" =~ ^[1-9][0-9]*(,[1-9][0-9]*)*$ ]] ||
      fail "invalid resolved scheduled VMID allowlist"
    [[ -z "$scheduled_allowlist" ]] || lxc_updates_enabled=true
    [[ -z "${CONFIG[SCHEDULED_UPDATE_LXC]}" && -z "$scheduled_allowlist" ||
       -n "${CONFIG[SCHEDULED_UPDATE_LXC]}" && -n "$scheduled_allowlist" ]] ||
      fail "resolved scheduled scope does not match configuration"
    IFS=',' read -r -a authorized_ids <<< "$scheduled_allowlist"
    for id in "${authorized_ids[@]}"; do
      [[ -z "${requested_set[$id]+x}" ]] || fail "duplicate scheduled LXC VMID $id"
      requested_set[$id]=true
    done
    if [[ "$update_host_enabled" != true && "$lxc_updates_enabled" != true ]]; then
      fail "scheduled updates have no authorized targets; configure SCHEDULED_UPDATE_HOST or SCHEDULED_UPDATE_LXC"
    fi
    selection_args=("$update_stopped_lxc" "${CONFIG[EXCLUDE]}" "$scheduled_allowlist")
  elif [[ "$mode" == selected ]]; then
    # Explicit selections ignore automatic scope/exclusions, like one TARGET.
    # Include stopped guests in the explicit inventory, regardless of config.
    selection_args=(true "")
  fi
}

load_update_inventory() {
  declare -ga result_ids=()
  declare -gA result_name=() result_state=() result_policy=() result_status=()
  declare -gA result_reason=() result_attempted=() result_exit=() result_apt=()
  declare -gA result_app_before=() result_app_after=() result_app_repository=()
  declare -gA result_detail=() result_failed_stage=() result_recovery=()
  declare -gA result_os_before=() result_os_after=() result_os_target=()
  inventory_ready=false
  inventory_output="$(bash "$inventory_script" "${selection_args[@]}")" ||
    fail "could not read complete LXC inventory"

  while IFS=$'\t' read -r id name state policy; do
    [[ -n "$id" ]] || continue
    [[ "$id" =~ ^[0-9]+$ && "$name" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] ||
      fail "invalid LXC inventory record"
    [[ -z "${result_name[$id]+x}" ]] || fail "duplicate LXC inventory VMID $id"
    [[ "$state" == running || "$state" == stopped ]] || fail "invalid state for LXC $id"
    case "$policy" in eligible|template|stopped|excluded|scheduled_not_authorized) ;; *)
      fail "invalid LXC inventory policy for $id"
    esac
    result_ids+=("$id")
    result_name[$id]="$name"
    result_state[$id]="$state"
    result_policy[$id]="$policy"
    result_attempted[$id]=false
    result_exit[$id]=""
    result_apt[$id]="-"
    result_app_before[$id]="-"
    result_app_after[$id]="-"
    result_app_repository[$id]="-"
    result_detail[$id]=""
    result_failed_stage[$id]="-"
    result_recovery[$id]="-"
    result_os_before[$id]="-"
    result_os_after[$id]="-"
    result_os_target[$id]="-"
    if [[ "$policy" == eligible ]]; then
      result_status[$id]=NOT_RUN
      result_reason[$id]=not_started
    else
      result_status[$id]=SKIPPED
      result_reason[$id]="$policy"
    fi
  done <<< "$inventory_output"

  if [[ "$mode" == selected ]]; then
    # Resolve against the same frozen inventory used for final results.
    for id in "${requested_ids[@]}"; do
      [[ -n "${result_name[$id]+x}" ]] ||
        fail "explicitly selected LXC $id does not exist; no updates started"
      [[ "${result_policy[$id]}" != template ]] ||
        fail "LXC $id is a template and cannot be updated"
    done
    for id in "${result_ids[@]}"; do
      if [[ -n "${requested_set[$id]+x}" ]]; then
        # An explicitly selected stopped guest is eligible: update.sh handles
        # temporary start and restoration of its initial stopped state.
        result_policy[$id]=eligible
        result_status[$id]=NOT_RUN
        result_reason[$id]=not_started
      elif [[ "${result_policy[$id]}" == eligible ]]; then
        result_policy[$id]=not_selected
        result_status[$id]=SKIPPED
        result_reason[$id]=not_selected
      fi
    done
  fi

  # Reject stale authorized VMIDs before host or guest mutation.
  # Excluded and template guests are skipped; stopped guests follow the configured policy.
  if [[ "$mode" == scheduled ]]; then
    for scheduled_id in "${authorized_ids[@]}"; do
      [[ -n "${result_name[$scheduled_id]+x}" ]] ||
        fail "authorized scheduled LXC $scheduled_id does not exist; no updates started"
    done
  fi
}

freeze_update_scope() {
  # The same freshly classified inventory determines both reporting and
  # effective selection. Preserve the previous automatic glob/lexical order,
  # independently of the numeric display order. Explicit requests keep order.
  vmids=()
  if [[ "$mode" == selected ]]; then
    vmids=("${requested_ids[@]}")
  else
    eligible=()
    for vmid in "${result_ids[@]}"; do
      [[ "${result_policy[$vmid]}" != eligible ]] || eligible+=("$vmid")
    done
    if (( ${#eligible[@]} )); then
      ordered="$(printf '%s\n' "${eligible[@]}" | sort)" || fail "cannot order effective LXC scope"
      mapfile -t vmids <<< "$ordered"
    fi
  fi
}

revalidate_update_authorization() {
  # Resource authorization is obtained by the CLI before the persistent
  # session. Check the original scope against its completed plan, then discard
  # only the specifically declined/unknown targets, retaining them in results.
  # Direct isolated workflow invocations use their own fixture configuration;
  # a public CLI run always has a validated runtime config and must have a plan.
  if [[ "${FORGE_RUNTIME_CONFIG_READY:-}" == true || "${FORGE_RESOURCE_PLAN_READY:-}" == true ]]; then
    [[ "${FORGE_RESOURCE_PLAN_READY:-}" == true ]] || fail "resource authorization missing"
    source "$lib_dir/lxc/resources/decisions.sh" || fail "resource decision helper is unavailable"
    forge_resource_load_plan && forge_resource_check_scope "${vmids[@]}" ||
      fail "resource authorization no longer matches selected targets"
    local -a approved_vmids=()
    for vmid in "${vmids[@]}"; do
      forge_resource_check_identity "$vmid" "${result_name[$vmid]}" "${result_state[$vmid]}" ||
        fail "LXC $vmid changed identity or state after resource planning"
      if [[ "${FORGE_PLAN_DECISION[$vmid]}" == skip ]]; then
        result_policy[$vmid]="${FORGE_PLAN_REASON[$vmid]}"
        result_status[$vmid]=SKIPPED
        result_reason[$vmid]="${FORGE_PLAN_REASON[$vmid]}"
        result_detail[$vmid]="$(forge_result_encode "$(forge_resource_skip_detail "$vmid")")"
        if [[ "${FORGE_PLAN_REASON[$vmid]}" == no_updates_available ]]; then
          result_app_before[$vmid]="${FORGE_PLAN_APP_VERSION[$vmid]}"
          result_app_after[$vmid]="${FORGE_PLAN_APP_VERSION[$vmid]}"
        fi
      else
        [[ "$mode" != scheduled || "${FORGE_PLAN_DECISION[$vmid]}" != approved ]] ||
          fail "unattended resource increase refused"
        approved_vmids+=("$vmid")
      fi
    done
    vmids=("${approved_vmids[@]}")
  fi
}
