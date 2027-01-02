#!/bin/bash
# Plan resource decisions for a previously selected, recovery-checked VMID set.
# No permanent or temporary resource limits are changed by this component.
# stdout: one machine-readable decision per target; stderr: prompts/diagnostics.
set -u

[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] || {
  printf 'ERROR: this Forge component is internal; run it through the forge CLI\n' >&2
  exit 1
}
bash "$FORGE_RUNTIME_GUARD" || exit 1

fail() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
(( $# >= 2 )) || fail "usage: plan.sh manual|unattended VMID [VMID...]"
mode="$1"
shift
[[ "$mode" == manual || "$mode" == unattended ]] || fail "invalid resource planning mode"
[[ "${FORGE_LXC_BACKUP_PREFLIGHT_OK:-}" == true ]] ||
  fail "LXC recovery conflicts must be checked before resource planning"

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
source "$script_dir/../checks/inspection.sh" || fail "cannot load LXC inspection helper"
source "$script_dir/../../config/get.sh" || fail "cannot load update availability configuration"
source "$script_dir/../../applications/launcher.sh" || fail "cannot load application inspection helper"
source "$script_dir/../../runtime/record-fields.sh" || fail "cannot load record parser"
source "$script_dir/../os/plan.sh" || fail "cannot load OS preflight gate"
config_get "$script_dir/../../../forge.conf.default" || fail "cannot read update availability configuration"
check_packages="${CONFIG[UPDATE_LXC_IF_PACKAGES_UPDATE]}"
check_application="${CONFIG[UPDATE_LXC_IF_APPLICATION_UPDATE]}"
declare -A names=() initial_states=()
declare -a ids=("$@")
if [[ "${FORGE_LXC_SNAPSHOT_READY:-}" == initial ]]; then
  source "$script_dir/../targets/target-records.sh" || fail "cannot load target records"
  forge_lxc_load_run_snapshot || fail "invalid initial LXC inventory"
fi
for vmid in "${ids[@]}"; do
  [[ "$vmid" =~ ^[1-9][0-9]*$ ]] || fail "invalid LXC VMID '$vmid'"
  [[ -z "${names[$vmid]+x}" ]] || fail "duplicate LXC VMID $vmid"
  if [[ "${FORGE_LXC_SNAPSHOT_READY:-}" == initial ]]; then
    record="${FORGE_INVENTORY_RECORDS[$vmid]:-}"
  else
    record="$(bash "$script_dir/../targets/get-target.sh" "$vmid")" ||
      fail "cannot resolve LXC $vmid before resource planning"
  fi
  pattern="^type=lxc vmid=$vmid name=([A-Za-z0-9][A-Za-z0-9_.-]*) state=(running|stopped) template=false$"
  [[ "$record" =~ $pattern ]] || fail "invalid or template LXC $vmid"
  names[$vmid]="${BASH_REMATCH[1]}"
  initial_states[$vmid]="${BASH_REMATCH[2]}"
done

tr() { python3 "$script_dir/../../i18n/translate.py" "$@"; }

# Presentation only: pass the deficient columns selected by the planner.
show_deficit() {
  local -a columns=()
  if (( increase_cores > 0 )); then
    columns+=(cpu "$cores" "$required_cores")
  fi
  if (( increase_memory > 0 )); then
    columns+=(ram "$memory" "$required_memory")
  fi
  if (( increase_disk > 0 )); then
    columns+=(storage "$disk" "$required_disk")
  fi
  python3 "$script_dir/../../ui/resource-table.py" "$vmid" "$name" "${columns[@]}" </dev/null 200>&-
}

# Keep at most one temporarily started guest running. Restore its state even
# on an interrupted inspection or a partially successful pct start.
cleanup() {
  local rc=$?
  trap - EXIT HUP INT TERM
  if ! forge_inspection_restore; then
    printf 'ERROR: could not restore initially stopped LXC %s; resource planning aborted\n' "$forge_inspection_vmid" >&2
    rc=1
  fi
  exit "$rc"
}
trap cleanup EXIT
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

index=0
for vmid in "${ids[@]}"; do
  name="${names[$vmid]}"
  initial_state="${initial_states[$vmid]}"
  ((index+=1))
  if [[ "$check_packages" == true || "$check_application" == true ]]; then
    tr update.plan.checking "index=$index" "total=${#ids[@]}" "vmid=$vmid" "name=$name" >&2 || exit 1
  else
    tr resource.plan.checking "index=$index" "total=${#ids[@]}" "vmid=$vmid" "name=$name" >&2 || exit 1
  fi
  state="$(bash "$script_dir/../checks/get-state.sh" "$vmid")" ||
    fail "cannot revalidate state of LXC $vmid"
  [[ "$state" == "$initial_state" ]] ||
    fail "LXC $vmid changed state before inspection; no update plan created"

  prefix="resource_plan vmid=$vmid name=$name initial_state=$initial_state"
  os_only=false
  if [[ "$initial_state" == stopped ]]; then
    tr resource.plan.inspect_stopped "vmid=$vmid" "name=$name" >&2 || exit 1
    if ! forge_inspection_start "$vmid"; then
      forge_inspection_restore || fail "cannot restore stopped LXC $vmid after startup failure"
      printf '%s hook_decision=none decision=skip reason=resource_inspection_failed\n' "$prefix"
      continue
    fi
  fi

  launcher="$(forge_app_inspect_launcher "$vmid")" || launcher="error false false -"
  forge_app_load_launcher "$launcher" || fail "invalid launcher record for LXC $vmid"
  forge_os_plan_review "$vmid" "$name" || fail "OS preflight presentation failed"
  app_slug="" app_version="-"
  if [[ "$FORGE_LAUNCHER_EXECUTABLE" == true ]]; then
    case "$FORGE_LAUNCHER_KIND" in
      official) app_slug="$FORGE_LAUNCHER_SLUG" ;;
      unrelated) app_slug="-" ;;
    esac
  fi

  # Always obtain the hook decision, even with both routine gates disabled.
  availability="$(bash "$script_dir/../../preflight/update-availability.sh" \
    "$vmid" "$check_packages" "$check_application" "${CONFIG[RUN_UPDATE_HOOKS]}" \
    "${CONFIG[HOOKS_DIR]}" "${CONFIG[RUN_UPDATE_HOOKS_IF_VERSION_UNDETERMINED]}" "$launcher")" ||
    fail "cannot determine update plan for LXC $vmid"
  if [[ ! "$availability" =~ ^([a-z]+)\ hook_decision=(run|current|unknown_disabled|none|disabled)(\ .*|)$ ]]; then
    fail "invalid availability record for LXC $vmid"
  fi
  hook_decision="${BASH_REMATCH[2]}"
  availability="${BASH_REMATCH[1]}${BASH_REMATCH[3]}"
  prefix+=" hook_decision=$hook_decision"
  if [[ "$hook_decision" == unknown_disabled ]]; then
    tr update.plan.hooks_unknown_disabled >&2 || exit 1
  fi
  apt_index=""
  if [[ "$availability" =~ ^(.*)\ apt_index=([0-9a-f]{64}:[0-9a-f]{64})$ ]]; then
    availability="${BASH_REMATCH[1]}" apt_index="${BASH_REMATCH[2]}"
  fi
  # The installed observation is retained independently of the hook decision.
  if [[ "$availability" =~ ^(current|pending|unknown|hooks|disabled)\ app_slug=@local\ app_version=(-|v?[0-9][A-Za-z0-9._+~:-]{0,127})$ ]]; then
    availability="${BASH_REMATCH[1]}" app_slug=@local app_version="${BASH_REMATCH[2]}"
  elif [[ "$availability" =~ ^(current|pending|unknown|disabled)\ app_slug=([a-z0-9_-]+)\ app_version=(-|v?[0-9][A-Za-z0-9._+~:-]{0,127})$ ]]; then
    availability="${BASH_REMATCH[1]}"
    if [[ "$app_slug" == "${BASH_REMATCH[2]}" ]]; then
      app_version="${BASH_REMATCH[3]}"
    fi
  fi
  # An invalid optional observation cannot prove a no-op. Retain the
  # validated execution decision, but do not reuse invalid evidence.
  [[ "$availability" =~ ^(current|pending|unknown|hooks|disabled)$ ]] || availability=unknown
  [[ -z "$app_slug" ]] || prefix+=" app_slug=$app_slug app_version=$app_version"
  if [[ -n "$apt_index" && "$availability" =~ ^(pending|current|unknown)$ ]]; then
    prefix+=" apt_index=$apt_index"
  fi
  case "$availability" in
    current)
      if [[ "$forge_os_eligible" == true && "$mode" == manual && -t 0 ]]; then
        os_only=true
      else
        forge_inspection_restore || fail "cannot restore stopped LXC $vmid after update inspection"
        [[ -z "$FORGE_OS_PLAN_FIELDS" ]] || prefix+=" $FORGE_OS_PLAN_FIELDS"
        tr update.plan.current >&2 || exit 1
        printf '%s decision=skip reason=no_updates_available\n' "$prefix"
        continue
      fi
      ;;
    pending|hooks) tr "update.plan.$availability" >&2 || exit 1 ;;
    unknown) tr update.plan.unknown >&2 || exit 1 ;;
  esac
  if [[ "$check_packages" == true || "$check_application" == true ]]; then
    tr resource.plan.checking "index=$index" "total=${#ids[@]}" "vmid=$vmid" "name=$name" >&2 || exit 1
  fi

  record="$(bash "$script_dir/requirements.sh" "$vmid" "$launcher")"
  rc=$?
  # Stop before asking for consent; refusal or a slow answer must not leave
  # an originally stopped guest running.
  forge_inspection_restore || fail "cannot restore stopped LXC $vmid after inspection"
  # A resource discovery failure cannot grant OS consent. A declined
  # release-only run retains the ordinary no-update skip.
  if (( rc == 2 )); then
    forge_os_plan_authorize || fail "OS authorization presentation failed"
    [[ -z "$FORGE_OS_PLAN_FIELDS" ]] || prefix+=" $FORGE_OS_PLAN_FIELDS"
    if [[ "$os_only" == true && "$FORGE_OS_PLAN_FIELDS" != os_decision=approved\ * ]]; then
      tr update.plan.current >&2 || exit 1
      printf '%s decision=skip reason=no_updates_available\n' "$prefix"
    else
      printf '%s decision=ready reason=not_community_scripts\n' "$prefix"
    fi
    continue
  elif (( rc != 0 )); then
    [[ -z "$FORGE_OS_PLAN_FIELDS" ]] || prefix+=" $FORGE_OS_PLAN_FIELDS"
    printf '%s decision=skip reason=resource_inspection_failed\n' "$prefix"
    continue
  fi

  # Validate the complete structured response. No eval, no guest-supplied
  # shell or free-form fields may become part of the approval record.
  pattern="^resources=(sufficient|insufficient) vmid=$vmid current_cores=([1-9][0-9]{0,6}) required_cores=([1-9][0-9]{0,6}) current_memory_mb=([1-9][0-9]{0,6}) required_memory_mb=([1-9][0-9]{0,6}) current_disk=([0-9]{1,12}([.][0-9]{1,6})?[KMGT]?) current_disk_bytes=([1-9][0-9]{0,17}) required_disk_gib=([1-9][0-9]{0,6})$"
  if [[ ! "$record" =~ $pattern ]]; then
    printf 'ERROR: invalid resource requirement record for LXC %s\n' "$vmid" >&2
    [[ -z "$FORGE_OS_PLAN_FIELDS" ]] || prefix+=" $FORGE_OS_PLAN_FIELDS"
    printf '%s decision=skip reason=resource_inspection_failed\n' "$prefix"
    continue
  fi
  status="${BASH_REMATCH[1]}"
  cores="${BASH_REMATCH[2]}"
  required_cores="${BASH_REMATCH[3]}"
  memory="${BASH_REMATCH[4]}"
  required_memory="${BASH_REMATCH[5]}"
  disk="${BASH_REMATCH[6]}"
  disk_bytes="${BASH_REMATCH[8]}"
  required_disk="${BASH_REMATCH[9]}"

  # Approved values are minimums, never reductions. Zero means unchanged.
  increase_cores=0 increase_memory=0 increase_disk=0
  (( cores >= required_cores )) || increase_cores="$required_cores"
  (( memory >= required_memory )) || increase_memory="$required_memory"
  (( disk_bytes >= required_disk * 1073741824 )) || increase_disk="$required_disk"
  computed=sufficient
  (( increase_cores == 0 && increase_memory == 0 && increase_disk == 0 )) || computed=insufficient
  if [[ "$computed" != "$status" ]]; then
    printf 'ERROR: inconsistent resource requirement record for LXC %s\n' "$vmid" >&2
    [[ -z "$FORGE_OS_PLAN_FIELDS" ]] || prefix+=" $FORGE_OS_PLAN_FIELDS"
    printf '%s decision=skip reason=resource_inspection_failed\n' "$prefix"
    continue
  fi

  forge_os_plan_authorize || fail "OS authorization presentation failed"
  if [[ "$os_only" == true && "$FORGE_OS_PLAN_FIELDS" != os_decision=approved\ * ]]; then
    [[ -z "$FORGE_OS_PLAN_FIELDS" ]] || prefix+=" $FORGE_OS_PLAN_FIELDS"
    tr update.plan.current >&2 || exit 1
    printf '%s decision=skip reason=no_updates_available\n' "$prefix"
    continue
  fi
  decision=ready reason=resources_sufficient
  if [[ "$status" == insufficient ]]; then
    decision=skip reason=insufficient_resources
    show_deficit >&2 || exit 1
    if [[ "$mode" == manual && -t 0 ]]; then
      while :; do
        if [[ "${FORGE_UI_UNIFIED:-}" == true ]]; then
          # The presenter consumes newline-delimited records. The answer is
          # still read directly by the foreground planner from the terminal.
          tr resource.plan.question >&2 || exit 1
        else
          printf '%s ' "$(tr resource.plan.question)" >&2
        fi
        if ! IFS= read -r answer; then
          printf '\n' >&2
          break
        fi
        case "${answer,,}" in
          y|yes|s|si|sí) decision=approved; reason=permanent_increase_authorized; break ;;
          n|no|'') break ;;
          *) tr resource.plan.invalid >&2 || exit 1 ;;
        esac
      done
    fi
    printf '\n' >&2
  fi
  # Only express consent can authorize resource mutation downstream.
  if [[ "$decision" != approved ]]; then
    increase_cores=0 increase_memory=0 increase_disk=0
  fi
  # Never retain executable migration approval when resource policy skips it.
  if [[ "$decision" == skip && "$FORGE_OS_PLAN_FIELDS" == os_decision=approved\ * ]]; then
    FORGE_OS_PLAN_FIELDS="${FORGE_OS_PLAN_FIELDS/os_decision=approved/os_decision=deferred}"
  fi
  [[ -z "$FORGE_OS_PLAN_FIELDS" ]] || prefix+=" $FORGE_OS_PLAN_FIELDS"
  printf '%s decision=%s reason=%s current_cores=%s required_cores=%s current_memory_mb=%s required_memory_mb=%s current_disk=%s current_disk_bytes=%s required_disk_gib=%s increase_cores=%s increase_memory_mb=%s increase_disk_gib=%s\n' \
    "$prefix" "$decision" "$reason" "$cores" "$required_cores" "$memory" "$required_memory" "$disk" "$disk_bytes" "$required_disk" \
    "$increase_cores" "$increase_memory" "$increase_disk"
done
