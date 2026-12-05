#!/bin/bash
# OS migration review within the existing protected foreground planner.
# The same guest inspection and stable reference are reused; no guest changes.

declare -a forge_os_reference=()
FORGE_OS_PLAN_FIELDS=""

forge_os_plan_review() {
  local vmid="$1" name="$2" info candidate compatibility from target codename reasons holds
  local -A fields=()
  local candidate_pattern status
  FORGE_OS_PLAN_FIELDS=""
  [[ "$mode" == manual ]] || return 0
  local os_dir="$script_dir/../os"
  local target_record="type=lxc vmid=$vmid name=$name state=running template=false"
  if ! info="$(bash "$script_dir/../checks/get-info.sh" "$vmid" all "$target_record" 2>/dev/null)" ||
     ! forge_parse_fields "$info" fields ||
     [[ "${{fields[type]:-}" != lxc || "${{fields[vmid]:-}" != "$vmid" ||
        "${{fields[name]:-}" != "$name" || "${{fields[state]:-}" != running ||
        "${{fields[template]:-}" != false ]]; then
    tr os.plan.unknown "vmid=$vmid" "name=$name" "reason=inspection_unavailable" >&2
    return 0
  fi
  [[ "${{fields[os_id]:-}" == debian ]] || return 0
  from="${{fields[os_version]:-}"
  if [[ ! "$from" =~ ^[1-9][0-9]{0,2}(\.[0-9]{1,6})*$ || ${{#from} -gt 64 ]]; then
    tr os.plan.unknown "vmid=$vmid" "name=$name" "reason=installed_version_unknown" >&2
    return 0
  fi
  if ! candidate="$(python3 "$os_dir/releases.py" "${{forge_os_reference[@]}" "$vmid" debian "$from" </dev/null 200>&-)" ||
     ! forge_parse_fields "$candidate" fields ||
     [[ "${{fields[vmid]:-}" != "$vmid" || "${{fields[os_id]:-}" != debian ||
        "${{fields[os_version]:-}" != "$from" ]]; then
    tr os.plan.unknown "vmid=$vmid" "name=$name" "reason=metadata_unavailable" >&2
    return 0
  fi
  # Cache even a failed lookup for this planning invocation.
  if (( ${{#forge_os_reference[@]} == 0 )); then
    if [[ "${{fields[stable_version]:-}" =~ ^[1-9][0-9]{0,2}$ &&
          "${{fields[stable_codename]:-}" =~ ^[a-z][a-z0-9-]{0,63}$ ]]; then
      forge_os_reference=(--reference "${{fields[stable_version]}" "${{fields[stable_codename]}" metadata_available)
    elif [[ "${{fields[stable_version]:-}" == - && "${{fields[stable_codename]:-}" == - &&
          "${{fields[reason]:-}" =~ ^(metadata_unavailable|metadata_invalid)$ ]]; then
      forge_os_reference=(--reference - - "${{fields[reason]}")
    fi
  fi
  case "${{fields[os_release_status]:-}" in
    current|ahead|unsupported) return 0 ;;
    intermediate_required)
      if [[ "${{fields[stable_version]:-}" =~ ^[1-9][0-9]{0,2}$ ]]; then
        tr os.plan.intermediate "vmid=$vmid" "name=$name" "from=$from" \
          "stable=${{fields[stable_version]}" >&2
      fi
      return 0 ;;
    available) ;;
    *)
      reasons="${{fields[reason]:-metadata_unavailable}"
      [[ "$reasons" =~ ^[a-z_]+$ ]] || reasons=metadata_unavailable
      tr os.plan.unknown "vmid=$vmid" "name=$name" "reason=$reasons" >&2
      return 0 ;;
  esac
  target="${{fields[target_version]:-}"
  codename="${{fields[target_codename]:-}"
  [[ "$target" =~ ^[1-9][0-9]{0,2}$ && "$codename" =~ ^[a-z][a-z0-9-]{0,63}$ ]] &&
    (( 10#${{from%%.*} + 1 == 10#$target )) || {
      tr os.plan.unknown "vmid=$vmid" "name=$name" "reason=invalid_candidate" >&2
      return 0
    }

  candidate_pattern="^os_compatibility=(blocked|unknown|review_required) vmid=$vmid reasons=(-|[a-z_]+(,[a-z_]+)*) held_packages=(-|[a-z0-9][a-z0-9+.:,-]*) application_compatibility=unknown$"
  if compatibility="$(bash "$os_dir/compatibility.sh" "$candidate" "$info" \
      "${{CONFIG[MIN_ROOT_DISK_FREE_MB]}" "${{CONFIG[MIN_RAM_AVAILABLE_MB]}" </dev/null)" &&
     [[ "$compatibility" =~ $candidate_pattern ]]; then
    status="${{BASH_REMATCH[1]}"
    reasons="${{BASH_REMATCH[2]}"
    holds="${{BASH_REMATCH[4]}"
  else
    status=unknown reasons=inspection_unavailable holds=-
  fi
  # OS02 cannot establish application compatibility. Do not equate passing
  # package prerequisites with eligibility, and never ask for unusable consent.
  case "$status" in
    review_required)
      status=deferred
      reasons=application_compatibility_unverified
      ;;
    blocked|unknown)
      [[ "$reasons" != - ]] || reasons=compatibility_unverified
      ;;
  esac
  FORGE_OS_PLAN_FIELDS="os_decision=$status os_from=$from os_target=$target os_codename=$codename os_reasons=$reasons"
  tr "os.plan.$status" "vmid=$vmid" "name=$name" "from=$from" \
    "target=$target" "codename=$codename" "reason=$reasons" >&2 || return 1
  if [[ "$holds" != - ]]; then
    tr os.plan.holds "packages=$holds" >&2 || return 1
  fi
  return 0
}
