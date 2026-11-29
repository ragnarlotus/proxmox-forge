#!/bin/bash
# Read and validate the immutable resource decisions in the locked run state.
# Source from an already guarded CLI or update workflow. No sourcing of data.
forge_resource_load_plan() {
  local line row id name state decision reason cores rcpu memory rmem disk bytes rdisk acpu amem adisk
  local complete=0 short short_end full original_row app_slug app_version
  local app_pattern='^(resource_plan vmid=[1-9][0-9]* name=[A-Za-z0-9][A-Za-z0-9_.-]* initial_state=(running|stopped)) app_slug=([a-z0-9_-]+) app_version=(v?[0-9][A-Za-z0-9._+~:-]{0,127}) (decision=.*)
  declare -ga FORGE_PLAN_IDS=()
  declare -gA FORGE_PLAN_NAME=() FORGE_PLAN_STATE=() FORGE_PLAN_DECISION=() FORGE_PLAN_REASON=()
  declare -gA FORGE_PLAN_LIMITS=() FORGE_PLAN_DETAIL=() FORGE_PLAN_ROWS=()
  declare -gA FORGE_PLAN_APP_SLUG=() FORGE_PLAN_APP_VERSION=()
  short='^resource_plan vmid=([1-9][0-9]*) name=([A-Za-z0-9][A-Za-z0-9_.-]*) initial_state=(running|stopped) decision=(ready|approved|skip) reason=([a-z_]+)'
  short_end="$short"'$'
  full="$short"' current_cores=([1-9][0-9]{0,6}) required_cores=([1-9][0-9]{0,6}) current_memory_mb=([1-9][0-9]{0,6}) required_memory_mb=([1-9][0-9]{0,6}) current_disk=([0-9]{1,12}([.][0-9]{1,6})?[KMGT]?) current_disk_bytes=([1-9][0-9]{0,17}) required_disk_gib=([1-9][0-9]{0,6}) increase_cores=(0|[1-9][0-9]{0,6}) increase_memory_mb=(0|[1-9][0-9]{0,6}) increase_disk_gib=(0|[1-9][0-9]{0,6})$'
  while IFS= read -r line; do
    case "$line" in
      $'meta\tresource_plan_complete\ttrue') ((complete+=1)); continue ;;
      $'plan\t'*) row="${line#*$'\t'}" ;;
      *) continue ;;
    esac
    original_row="$row"
    app_slug="" app_version="-"
    if [[ "$row" =~ $app_pattern ]]; then
      app_slug="${BASH_REMATCH[3]}" app_version="${BASH_REMATCH[4]}"
      row="${BASH_REMATCH[1]} ${BASH_REMATCH[5]}"
    fi
    if [[ "$row" =~ $full ]]; then
      id="${BASH_REMATCH[1]}" name="${BASH_REMATCH[2]}" state="${BASH_REMATCH[3]}"
      decision="${BASH_REMATCH[4]}" reason="${BASH_REMATCH[5]}"
      cores="${BASH_REMATCH[6]}" rcpu="${BASH_REMATCH[7]}" memory="${BASH_REMATCH[8]}" rmem="${BASH_REMATCH[9]}"
      disk="${BASH_REMATCH[10]}" bytes="${BASH_REMATCH[12]}" rdisk="${BASH_REMATCH[13]}"
      acpu="${BASH_REMATCH[14]}" amem="${BASH_REMATCH[15]}" adisk="${BASH_REMATCH[16]}"
      local ecpu=0 emem=0 edisk=0
      (( cores >= rcpu )) || ecpu="$rcpu"
      (( memory >= rmem )) || emem="$rmem"
      (( bytes >= rdisk * 1073741824 )) || edisk="$rdisk"
      case "$decision:$reason" in
        ready:resources_sufficient)
          (( ecpu == 0 && emem == 0 && edisk == 0 && acpu == 0 && amem == 0 && adisk == 0 )) || return 1 ;;
        approved:permanent_increase_authorized)
          (( ecpu + emem + edisk > 0 && acpu == ecpu && amem == emem && adisk == edisk )) || return 1 ;;
        skip:insufficient_resources)
          (( ecpu + emem + edisk > 0 && acpu == 0 && amem == 0 && adisk == 0 )) || return 1 ;;
        *) return 1 ;;
      esac
      FORGE_PLAN_LIMITS[$id]="$rcpu $rmem $rdisk $acpu $amem $adisk"
      FORGE_PLAN_DETAIL[$id]="CPU $cores/$rcpu cores; RAM $memory/$rmem MiB; rootfs $disk / ${rdisk}G (current/required)"
    elif [[ "$row" =~ $short_end ]]; then
      id="${BASH_REMATCH[1]}" name="${BASH_REMATCH[2]}" state="${BASH_REMATCH[3]}"
      decision="${BASH_REMATCH[4]}" reason="${BASH_REMATCH[5]}"
      case "$decision:$reason" in
        ready:not_community_scripts) ;;
        skip:resource_inspection_failed|skip:no_updates_available) ;;
        *) return 1 ;;
      esac
    else
      return 1
    fi
    [[ -z "${FORGE_PLAN_DECISION[$id]+x}" ]] || return 1
    FORGE_PLAN_IDS+=("$id")
    FORGE_PLAN_NAME[$id]="$name"
    FORGE_PLAN_STATE[$id]="$state"
    FORGE_PLAN_DECISION[$id]="$decision"
    FORGE_PLAN_REASON[$id]="$reason"
    FORGE_PLAN_ROWS[$id]="$original_row"
    FORGE_PLAN_APP_SLUG[$id]="$app_slug"
    FORGE_PLAN_APP_VERSION[$id]="$app_version"
  done < "$FORGE_LOCK_FILE"
  (( complete == 1 ))
}

forge_resource_check_scope() {
  local -a ids=("$@")
  local i
  [[ "${#ids[@]}" == "${#FORGE_PLAN_IDS[@]}" ]] || return 1
  for ((i=0;i<${#ids[@]};i++)); do
    [[ "${ids[i]}" == "${FORGE_PLAN_IDS[i]}" ]] || return 1
  done
}

forge_resource_check_identity() {
  local id="$1" name="$2" state="$3"
  [[ -n "${FORGE_PLAN_DECISION[$id]+x}" &&
     "${FORGE_PLAN_NAME[$id]}" == "$name" && "${FORGE_PLAN_STATE[$id]}" == "$state" ]]
}

forge_resource_skip_detail() {
  local id="$1"
  case "${FORGE_PLAN_REASON[$id]}" in
    insufficient_resources) printf 'SKIPPED: insufficient resources; %s' "${FORGE_PLAN_DETAIL[$id]}" ;;
    resource_inspection_failed) printf 'SKIPPED: could not determine Community Scripts resource requirements' ;;
    no_updates_available) printf 'SKIPPED: no updates available' ;;
    *) return 1 ;;
  esac
}

  declare -ga FORGE_PLAN_IDS=()
  declare -gA FORGE_PLAN_NAME=() FORGE_PLAN_STATE=() FORGE_PLAN_DECISION=() FORGE_PLAN_REASON=()
  declare -gA FORGE_PLAN_LIMITS=() FORGE_PLAN_DETAIL=() FORGE_PLAN_ROWS=()
  short='^resource_plan vmid=([1-9][0-9]*) name=([A-Za-z0-9][A-Za-z0-9_.-]*) initial_state=(running|stopped) decision=(ready|approved|skip) reason=([a-z_]+)'
  short_end="$short"'$'
  full="$short"' current_cores=([1-9][0-9]{0,6}) required_cores=([1-9][0-9]{0,6}) current_memory_mb=([1-9][0-9]{0,6}) required_memory_mb=([1-9][0-9]{0,6}) current_disk=([0-9]{1,12}([.][0-9]{1,6})?[KMGT]?) current_disk_bytes=([1-9][0-9]{0,17}) required_disk_gib=([1-9][0-9]{0,6}) increase_cores=(0|[1-9][0-9]{0,6}) increase_memory_mb=(0|[1-9][0-9]{0,6}) increase_disk_gib=(0|[1-9][0-9]{0,6})$'
  while IFS= read -r line; do
    case "$line" in
      $'meta\tresource_plan_complete\ttrue') ((complete+=1)); continue ;;
      $'plan\t'*) row="${line#*$'\t'}" ;;
      *) continue ;;
    esac
    if [[ "$row" =~ $full ]]; then
      id="${BASH_REMATCH[1]}" name="${BASH_REMATCH[2]}" state="${BASH_REMATCH[3]}"
      decision="${BASH_REMATCH[4]}" reason="${BASH_REMATCH[5]}"
      cores="${BASH_REMATCH[6]}" rcpu="${BASH_REMATCH[7]}" memory="${BASH_REMATCH[8]}" rmem="${BASH_REMATCH[9]}"
      disk="${BASH_REMATCH[10]}" bytes="${BASH_REMATCH[12]}" rdisk="${BASH_REMATCH[13]}"
      acpu="${BASH_REMATCH[14]}" amem="${BASH_REMATCH[15]}" adisk="${BASH_REMATCH[16]}"
      local ecpu=0 emem=0 edisk=0
      (( cores >= rcpu )) || ecpu="$rcpu"
      (( memory >= rmem )) || emem="$rmem"
      (( bytes >= rdisk * 1073741824 )) || edisk="$rdisk"
      case "$decision:$reason" in
        ready:resources_sufficient)
          (( ecpu == 0 && emem == 0 && edisk == 0 && acpu == 0 && amem == 0 && adisk == 0 )) || return 1 ;;
        approved:permanent_increase_authorized)
          (( ecpu + emem + edisk > 0 && acpu == ecpu && amem == emem && adisk == edisk )) || return 1 ;;
        skip:insufficient_resources)
          (( ecpu + emem + edisk > 0 && acpu == 0 && amem == 0 && adisk == 0 )) || return 1 ;;
        *) return 1 ;;
      esac
      FORGE_PLAN_LIMITS[$id]="$rcpu $rmem $rdisk $acpu $amem $adisk"
      FORGE_PLAN_DETAIL[$id]="CPU $cores/$rcpu cores; RAM $memory/$rmem MiB; rootfs $disk / ${rdisk}G (current/required)"
    elif [[ "$row" =~ $short_end ]]; then
      id="${BASH_REMATCH[1]}" name="${BASH_REMATCH[2]}" state="${BASH_REMATCH[3]}"
      decision="${BASH_REMATCH[4]}" reason="${BASH_REMATCH[5]}"
      case "$decision:$reason" in
        ready:not_community_scripts) ;;
        skip:resource_inspection_failed|skip:no_updates_available) ;;
        *) return 1 ;;
      esac
    else
      return 1
    fi
    [[ -z "${FORGE_PLAN_DECISION[$id]+x}" ]] || return 1
    FORGE_PLAN_IDS+=("$id")
    FORGE_PLAN_NAME[$id]="$name"
    FORGE_PLAN_STATE[$id]="$state"
    FORGE_PLAN_DECISION[$id]="$decision"
    FORGE_PLAN_REASON[$id]="$reason"
    FORGE_PLAN_ROWS[$id]="$row"
  done < "$FORGE_LOCK_FILE"
  (( complete == 1 ))
}

forge_resource_check_scope() {
  local -a ids=("$@")
  local i
  [[ "${#ids[@]}" == "${#FORGE_PLAN_IDS[@]}" ]] || return 1
  for ((i=0;i<${#ids[@]};i++)); do
    [[ "${ids[i]}" == "${FORGE_PLAN_IDS[i]}" ]] || return 1
  done
}

forge_resource_check_identity() {
  local id="$1" name="$2" state="$3"
  [[ -n "${FORGE_PLAN_DECISION[$id]+x}" &&
     "${FORGE_PLAN_NAME[$id]}" == "$name" && "${FORGE_PLAN_STATE[$id]}" == "$state" ]]
}

forge_resource_skip_detail() {
  local id="$1"
  case "${FORGE_PLAN_REASON[$id]}" in
    insufficient_resources) printf 'SKIPPED: insufficient resources; %s' "${FORGE_PLAN_DETAIL[$id]}" ;;
    resource_inspection_failed) printf 'SKIPPED: could not determine Community Scripts resource requirements' ;;
    no_updates_available) printf 'SKIPPED: no updates available' ;;
    *) return 1 ;;
  esac
}
