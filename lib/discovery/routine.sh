#!/bin/bash
# Shared routine-update observations for guarded callers. No policy, consent,
# guest lifecycle or mutation beyond the domain probes' metadata refreshes.

forge_discovery_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || return 2
forge_discovery_lib="${forge_discovery_dir%/*}"
source "$forge_discovery_lib/lxc/scripts/script-files.sh" || return 2
source "$forge_discovery_lib/applications/detectors.sh" || return 2

# Presence of pre-update/update hooks; post-update hooks are not standalone triggers.
forge_discover_hooks() {
  local vmid="$1" directory="$2" phase
  for phase in pre-update update; do
    forge_lxc_has_hooks "$directory/$vmid/$phase"
    case $? in
      0) return 0 ;;
      1) ;;
      *) return 2 ;;
    esac
  done
  return 1
}

# Classify custom hook availability from the same local application observation
# used in the report and preflight. Generic launcher evidence cannot establish
# the availability of unrelated administrator-defined hooks.
forge_discover_hook_status() {
  local presence="$1" local_dir="$2"
  case "$presence" in
    1) printf 'none'; return ;;
    2) printf 'unknown'; return ;;
    0) ;;
    *) return 2 ;;
  esac
  if [[ -n "$local_dir" && "$forge_application_version" =~ ^app_slug=@local\ app_version=v?[0-9][A-Za-z0-9._+~:-]{0,127}$ ]]; then
    case "$forge_application_status" in
      0) if [[ -n "$forge_application_candidate" ]]; then printf 'pending'; return; fi ;;
      1) printf 'current'; return ;;
    esac
  fi
  printf 'undetermined'
}

# These observations are intentionally separate: a pending package upgrade
# must not conceal application availability in a report. Callers decide
# whether they need further evidence after the first positive observation.
forge_discover_packages() {
  local target="$1" output rc
  forge_package_status=2
  forge_package_actions=-
  forge_apt_index=""
  forge_package_counts=""
  output="$(bash "$forge_discovery_lib/package-managers/apt/availability.sh" "$target")"
  rc=$?
  case "$rc" in 0|1|2) forge_package_status="$rc" ;; esac
  local index_pattern='apt_index=([0-9a-f]{64}:[0-9a-f]{64})'
  local count_pattern='(apt_upgraded=[0-9]+ apt_installed=[0-9]+ apt_removed=[0-9]+ apt_kept=[0-9]+) apt_actions=([01])'
  if [[ "$output" =~ ^$index_pattern$ ]]; then
    forge_apt_index="${BASH_REMATCH[1]}"
    output=""
  elif [[ "$output" =~ ^$index_pattern$'\n' ]]; then
    forge_apt_index="${BASH_REMATCH[1]}"
    output="${output#*$'\n'}"
  fi
  if [[ "$forge_package_status" != 2 ]]; then
    if [[ "$output" =~ ^$count_pattern$ ]]; then
      forge_package_counts="${BASH_REMATCH[1]}"
      forge_package_actions="${BASH_REMATCH[2]}"
    else
      forge_package_status=2
    fi
  fi
}

# Independent package maintenance observation. No index refresh or upgrade
# comparison is repeated; callers request this only when applicable.
forge_discover_package_maintenance() {
  bash "$forge_discovery_lib/package-managers/apt/availability.sh" "$1" maintenance
}

forge_discover_application() {
  local vmid="$1" mode="$2" launcher="$3" local_dir="${4:-}" output rc
  local -a arguments=("$vmid" "$forge_package_status" "$mode" "$launcher")
  [[ -z "$local_dir" ]] || arguments+=("$local_dir")
  forge_application_status=2
  forge_application_version=""
  forge_application_candidate=""
  output="$(bash "$forge_discovery_lib/applications/availability.sh" \
    "${arguments[@]}")"
  rc=$?
  case "$rc" in 0|1|2) forge_application_status="$rc" ;; esac
  # Application-only package checks may have refreshed APT themselves.
  if [[ "$output" =~ ^(.*\ )?(apt_index=[0-9a-f]{64}:[0-9a-f]{64})$ ]]; then
    [[ "$forge_package_status" != unchecked ]] || forge_apt_index="${BASH_REMATCH[2]#apt_index=}"
    output="${BASH_REMATCH[1]% }"
  fi
  if [[ "$output" =~ ^(.*\ )?app_candidate=(v?[0-9][A-Za-z0-9._+~:-]{0,127})$ ]]; then
    forge_application_candidate="${BASH_REMATCH[2]}"
    output="${BASH_REMATCH[1]% }"
  fi
  if [[ -n "$local_dir" ]]; then
    if [[ "$output" =~ ^app_slug=@local\ app_version=(-|v?[0-9][A-Za-z0-9._+~:-]{0,127})$ ]]; then
      forge_application_version="$output"
    else
      forge_application_status=2
      forge_application_candidate=""
    fi
  elif [[ "$output" =~ ^app_slug=[a-z0-9_-]+\ app_version=(-|v?[0-9][A-Za-z0-9._+~:-]{0,127})$ ]]; then
    forge_application_version="$output"
  else
    forge_application_candidate=""
  fi
  [[ "$forge_application_status" == 0 ]] || forge_application_candidate=""
}

# Complete routine evidence for one already-selected running target. Unlike
# preflight, this never short-circuits on packages or unknown evidence.
# The owner handles selection/lifecycle and OS release discovery separately.
forge_discover_routine_report() {
  local target="$1" packages="$2" application="$3" hooks="$4" hooks_dir="$5" launcher="${6:-}"
  local flag hook_status=disabled package_status=disabled application_status=disabled local_dir="" presence=1
  [[ "$target" == host || "$target" =~ ^[1-9][0-9]*$ ]] || return 2
  for flag in "$packages" "$application" "$hooks"; do
    [[ "$flag" == true || "$flag" == false ]] || return 2
  done
  [[ "$hooks_dir" == /* ]] || return 2
  [[ "$target" != host || ( "$application" == false && "$hooks" == false ) ]] || return 2

  forge_package_status=unchecked
  forge_package_counts="" forge_apt_index=""
  forge_application_version="" forge_application_candidate="" forge_application_status=unchecked
  if [[ "$target" != host ]]; then
    local_dir="$(forge_app_local_dir "$target" "$hooks_dir")" || local_dir=""
    if [[ "$hooks" == true ]]; then
      forge_discover_hooks "$target" "$hooks_dir"
      presence=$?
    fi
  fi
  if [[ "$packages" == true ]]; then
    forge_discover_packages "$target"
    case "$forge_package_status" in
      0) package_status=pending ;;
      1) package_status=current ;;
      *) package_status=unknown ;;
    esac
  fi
  if [[ "$application" == true || -n "$local_dir" ]]; then
    forge_discover_application "$target" availability "$launcher" "$local_dir"
    case "$forge_application_status" in
      0) application_status=pending ;;
      1) application_status=current ;;
      *) application_status=unknown ;;
    esac
  fi
  if [[ "$hooks" == true ]]; then
    hook_status="$(forge_discover_hook_status "$presence" "$local_dir")" || return 2
  fi
  printf 'package_status=%s application_status=%s hook_status=%s' \
    "$package_status" "$application_status" "$hook_status"
  [[ -z "$forge_package_counts" ]] || printf ' %s' "$forge_package_counts"
  [[ -z "$forge_application_version" ]] || printf ' %s' "$forge_application_version"
  [[ -z "$forge_application_candidate" ]] || printf ' app_candidate=%s' "$forge_application_candidate"
  printf '\n'
}
