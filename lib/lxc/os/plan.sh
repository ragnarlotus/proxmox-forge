#!/bin/bash
# OS migration review within the existing protected foreground planner.
# The same guest inspection and stable reference are reused; no guest changes.

declare -a forge_os_reference=()
FORGE_OS_PLAN_FIELDS=""
forge_os_eligible=false
forge_os_evidence=""
forge_os_candidate=""

# Inspect the same official definition/cache used by resources and versions.
# A default for another release is not a prohibition. Only an unambiguous
# fixed selector that excludes the target is treated as an explicit conflict.
forge_os_installer_evidence() {
  local target="$1" definition selectors os_id version fixed_os fixed_version
  forge_os_evidence=application_compatibility_unverified
  [[ "$FORGE_LAUNCHER_KIND" == official && "$FORGE_LAUNCHER_ADDONS" == false ]] || return 0
  local app_dir="$script_dir/../../applications"
  source "$app_dir/definitions.sh" || return 0
  definition="$(forge_app_definition "$FORGE_LAUNCHER_SLUG" </dev/null 200>&-)" || return 0
  selectors="$(forge_app_parse_metadata installer-os "$definition")" || return 0
  [[ "$selectors" =~ ^[a-z0-9][a-z0-9._-]*\ [a-z0-9][a-z0-9._-]*\ (true|false)\ (true|false)$ ]] || return 0
  read -r os_id version fixed_os fixed_version <<< "$selectors"
  if [[ "$os_id" == debian && "$version" == "$target" ]]; then
    forge_os_evidence=installer_target_declared
  elif [[ ( "$fixed_os" == true && "$os_id" != debian ) ||
          ( "$fixed_version" == true && "$version" != "$target" ) ]]; then
    forge_os_evidence=installer_target_excluded
  fi
}

# Render human-readable reasons without changing the locked plan fields.
forge_os_plan_notice() {
  local status="$1" vmid="$2" name="$3" from="$4" target="$5" codename="$6" reasons="$7" holds="$8"
  local reason key message
  local -a codes=()
  tr "os.plan.$status" "vmid=$vmid" "name=$name" "from=$from" \
    "target=$target" "codename=$codename" >&2 || return 1
  IFS=, read -r -a codes <<< "$reasons"
  for reason in "${codes[@]}"; do
    if [[ "$reason" == held_packages && "$holds" != - ]]; then
      tr os.plan.holds "packages=${holds//,/, }" >&2 || return 1
      continue
    fi
    key="os.plan.reason.$reason"
    message="$(tr "$key")" || return 1
    if [[ "$message" == "$key" ]]; then
      message="$(tr os.plan.reason.fallback)" || return 1
    fi
    printf '  - %s\n' "$message" >&2
  done
  tr os.plan.routine_unaffected >&2
}

forge_os_plan_review() {
  local vmid="$1" name="$2" info candidate compatibility from target codename reasons holds
  local -A fields=()
  local candidate_pattern status
  FORGE_OS_PLAN_FIELDS=""
  forge_os_eligible=false
  forge_os_evidence=""
  forge_os_candidate=""
  [[ "$mode" == manual ]] || return 0
  local os_dir="$script_dir/../os"
  local target_record="type=lxc vmid=$vmid name=$name state=running template=false"
  if ! info="$(bash "$script_dir/../checks/get-info.sh" "$vmid" all "$target_record" 2>/dev/null)" ||
     ! forge_parse_fields "$info" fields ||
     [[ "${fields[type]:-}" != lxc || "${fields[vmid]:-}" != "$vmid" ||
        "${fields[name]:-}" != "$name" || "${fields[state]:-}" != running ||
        "${fields[template]:-}" != false ]]; then
    forge_os_plan_notice unknown "$vmid" "$name" - - - inspection_unavailable - || return 1
    return 0
  fi
  [[ "${fields[os_id]:-}" == debian ]] || return 0
  from="${fields[os_version]:-}"
  if [[ ! "$from" =~ ^[1-9][0-9]{0,2}(\.[0-9]{1,6})*$ || ${#from} -gt 64 ]]; then
    forge_os_plan_notice unknown "$vmid" "$name" - - - installed_version_unknown - || return 1
    return 0
  fi
  if ! candidate="$(python3 "$os_dir/releases.py" "${forge_os_reference[@]}" "$vmid" debian "$from" </dev/null 200>&-)" ||
     ! forge_parse_fields "$candidate" fields ||
     [[ "${fields[vmid]:-}" != "$vmid" || "${fields[os_id]:-}" != debian ||
        "${fields[os_version]:-}" != "$from" ]]; then
    forge_os_plan_notice unknown "$vmid" "$name" - - - metadata_unavailable - || return 1
    return 0
  fi
  # Cache even a failed lookup for this planning invocation.
  if (( ${#forge_os_reference[@]} == 0 )); then
    if [[ "${fields[stable_version]:-}" =~ ^[1-9][0-9]{0,2}$ &&
          "${fields[stable_codename]:-}" =~ ^[a-z][a-z0-9-]{0,63}$ ]]; then
      forge_os_reference=(--reference "${fields[stable_version]}" "${fields[stable_codename]}" metadata_available)
    elif [[ "${fields[stable_version]:-}" == - && "${fields[stable_codename]:-}" == - &&
          "${fields[reason]:-}" =~ ^(metadata_unavailable|metadata_invalid)$ ]]; then
      forge_os_reference=(--reference - - "${fields[reason]}")
    fi
  fi
  case "${fields[os_release_status]:-}" in
    current|ahead|unsupported) return 0 ;;
    intermediate_required)
      if [[ "${fields[stable_version]:-}" =~ ^[1-9][0-9]{0,2}$ ]]; then
        tr os.plan.intermediate "vmid=$vmid" "name=$name" "from=$from" \
          "stable=${fields[stable_version]}" >&2
      fi
      return 0 ;;
    available) ;;
    *)
      reasons="${fields[reason]:-metadata_unavailable}"
      [[ "$reasons" =~ ^[a-z_]+$ ]] || reasons=metadata_unavailable
      forge_os_plan_notice unknown "$vmid" "$name" - - - "$reasons" - || return 1
      return 0 ;;
  esac
  target="${fields[target_version]:-}"
  codename="${fields[target_codename]:-}"
  [[ "$target" =~ ^[1-9][0-9]{0,2}$ && "$codename" =~ ^[a-z][a-z0-9-]{0,63}$ ]] &&
    (( 10#${from%%.*} + 1 == 10#$target )) || {
      forge_os_plan_notice unknown "$vmid" "$name" - - - invalid_candidate - || return 1
      return 0
    }

  candidate_pattern="^os_compatibility=(blocked|unknown|review_required) vmid=$vmid reasons=(-|[a-z_]+(,[a-z_]+)*) held_packages=(-|[a-z0-9][a-z0-9+.:,-]*) application_compatibility=unknown$"
  if compatibility="$(bash "$os_dir/compatibility.sh" "$candidate" "$info" \
      "${CONFIG[MIN_ROOT_DISK_FREE_MB]}" "${CONFIG[MIN_RAM_AVAILABLE_MB]}" </dev/null)" &&
     [[ "$compatibility" =~ $candidate_pattern ]]; then
    status="${BASH_REMATCH[1]}"
    reasons="${BASH_REMATCH[2]}"
    holds="${BASH_REMATCH[4]}"
  else
    status=unknown reasons=inspection_unavailable holds=-
  fi
  forge_os_candidate="os_from=$from os_target=$target os_codename=$codename"
  case "$status" in
    review_required)
      if [[ "${CONFIG[CREATE_BACKUP_BEFORE_LXC_UPDATE]}" != true ||
            "${CONFIG[ROLLBACK_ON_FAILURE]}" != true || "${CONFIG[HEALTH_CHECK]}" != true ]]; then
        status=blocked
        reasons=migration_protection_disabled
      else
        if ! bash "$script_dir/../../backup/lxc/migration-coverage.sh" "$vmid" >/dev/null; then
          status=blocked
          reasons=migration_recovery_coverage_unverified
        else
          forge_os_installer_evidence "$target"
          reasons="$forge_os_evidence"
          if [[ "$reasons" == installer_target_excluded ]]; then
            status=blocked
          else
            forge_os_eligible=true
            status=deferred
          fi
        fi
      fi
      ;;
    blocked|unknown)
      [[ "$reasons" != - ]] || reasons=compatibility_unverified
      ;;
  esac
  FORGE_OS_PLAN_FIELDS="os_decision=$status $forge_os_candidate os_reasons=$reasons"
  if [[ "$forge_os_eligible" == true ]]; then
    tr "os.plan.$reasons" "vmid=$vmid" "name=$name" "from=$from" \
      "target=$target" "codename=$codename" >&2 || return 1
  else
    forge_os_plan_notice "$status" "$vmid" "$name" "$from" "$target" \
      "$codename" "$reasons" "$holds" || return 1
  fi
  return 0
}

# Called only after the owning planner restores the original stopped state.
# Consent is per-target and per-run, consumed only by the protected
# transaction after its live eligibility and recovery checks.
forge_os_plan_authorize() {
  local answer question decision=deferred
  local -A candidate_fields=()
  [[ "$forge_os_eligible" == true && "$mode" == manual && -t 0 ]] || return 0
  forge_parse_fields "$forge_os_candidate" candidate_fields || return 1
  [[ -n "${candidate_fields[os_from]:-}" && -n "${candidate_fields[os_target]:-}" ]] || return 1
  question="$(tr os.plan.question "vmid=$vmid" "name=$name" \
    "from=${candidate_fields[os_from]}" "target=${candidate_fields[os_target]}")" || return 1
  while :; do
    if [[ "${FORGE_UI_UNIFIED:-}" == true ]]; then
      printf '%s\n' "$question" >&2
    else
      printf '%s ' "$question" >&2
    fi
    if ! IFS= read -r answer; then
      printf '\n' >&2
      decision=declined
      break
    fi
    case "${answer,,}" in
      y|yes|s|si|sí) decision=approved; break ;;
      n|no|'') decision=declined; break ;;
      *) tr resource.plan.invalid >&2 || return 1 ;;
    esac
  done
  FORGE_OS_PLAN_FIELDS="os_decision=$decision $forge_os_candidate os_reasons=$forge_os_evidence"
  tr "os.plan.$decision" >&2 || return 1
}
