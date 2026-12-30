#!/bin/bash
# Track application version observations for one update and transfer final results.
# Read-only library sourced by guarded Forge components.

# Load domain libraries relative to this result observer, not the caller.
source "$(dirname -- "${BASH_SOURCE[0]}")/../applications/launcher.sh" || return 1
source "$(dirname -- "${BASH_SOURCE[0]}")/../applications/definitions.sh" || return 1
source "$(dirname -- "${BASH_SOURCE[0]}")/../applications/versions.sh" || return 1
source "$(dirname -- "${BASH_SOURCE[0]}")/../applications/detectors.sh" || return 1

FORGE_APP_SLUG=""
FORGE_APP_LOCAL_DIR=""
FORGE_APP_REPOSITORY="-"
FORGE_APP_BEFORE="-"
FORGE_APP_AFTER="-"
FORGE_APP_FINISHED=false

# For updaters without a marker, require the successful application stage to
# confirm an old/new version AND the exact deployed version. Neither progress
# text nor a failed stage is evidence of the final installed application.
forge_app_log_versions() {
  local log_file="$1" slug="$2" parser
  [[ -f "$log_file" && "$slug" =~ ^[a-z0-9_-]+$ ]] || return 1
  parser="$(dirname -- "${BASH_SOURCE[0]}")/log-analysis.py"
  [[ -r "$parser" ]] || return 1
  python3 "$parser" versions "$log_file" "$slug" 200>&-
}

forge_app_begin() {
  local vmid="$1" updater="$2" planned_slug="${3:-}" planned_version="${4:--}" hooks_dir="${5:-}" slug version
  local local_dir=""
  FORGE_APP_SLUG=""
  FORGE_APP_LOCAL_DIR=""
  FORGE_APP_REPOSITORY="-"
  FORGE_APP_BEFORE="-"
  FORGE_APP_AFTER="-"
  FORGE_APP_FINISHED=false
  # Explicit local identity is independent of the installed updater. Never
  # mix the base distribution's version or changelog with a custom app.
  if [[ "$hooks_dir" == /* ]]; then
    if [[ "$planned_slug" == @local ]]; then
      local_dir="$hooks_dir/$vmid/detection"
    else
      local_dir="$(forge_app_local_dir "$vmid" "$hooks_dir")" || local_dir=""
    fi
  fi
  if [[ -n "$local_dir" ]]; then
    FORGE_APP_LOCAL_DIR="$local_dir"
    if [[ "$planned_slug" == @local ]] && forge_app_detector_version "$planned_version"; then
      FORGE_APP_BEFORE="$planned_version"
    else
      version="$(forge_app_detector_installed "$vmid" "$local_dir")" || version=-
      FORGE_APP_BEFORE="$version"
    fi
    return 0
  fi
  # A local observation cannot be interpreted as a Community Scripts slug.
  [[ "$planned_slug" != @local ]] || return 0
  # The guarded run plan already checked the guest identity and state. Reuse
  # its observation only for the supported updater, never an unrelated path.
  if [[ "$updater" == /usr/bin/update && "$planned_slug" == "-" && "$planned_version" == "-" ]]; then
    return 0
  fi
  if [[ "$updater" == /usr/bin/update && "$planned_slug" =~ ^[a-z0-9_-]+$ ]]; then
    slug="$planned_slug"
    FORGE_APP_SLUG="$slug"
    if [[ "$planned_version" =~ ^v?[0-9][A-Za-z0-9._+~:-]{0,127}$ ]]; then
      FORGE_APP_BEFORE="$planned_version"
      return 0
    fi
  else
    slug="$(forge_app_detect_slug "$vmid" "$updater")" || return 0
    FORGE_APP_SLUG="$slug"
  fi
  version="$(forge_app_read_version "$vmid" "$slug")" || return 0
  FORGE_APP_BEFORE="$version"
}

# Observe a version pair without finalizing the run or transferring results.
forge_app_observe() {
  local vmid="$1" log_file="${2:-}" allow_log_fallback="${3:-false}" version observed old new
  FORGE_APP_AFTER="-"
  if [[ -n "$FORGE_APP_LOCAL_DIR" ]]; then
    version="$(forge_app_detector_installed "$vmid" "$FORGE_APP_LOCAL_DIR")" || version=-
    FORGE_APP_AFTER="$version"
  elif [[ -n "$FORGE_APP_SLUG" ]]; then
    version="$(forge_app_read_version "$vmid" "$FORGE_APP_SLUG")" || version=""
    if [[ -n "$version" ]]; then
      FORGE_APP_AFTER="$version"
    fi
  fi
  # Success-only fallback from the updater's explicit deployed-version text.
  # A failed update or rollback must be measured from the restored guest.
  if [[ "$allow_log_fallback" == true && -n "$FORGE_APP_SLUG" && -n "$log_file" ]]; then
    observed="$(forge_app_log_versions "$log_file" "$FORGE_APP_SLUG")" || observed=""
    if [[ -n "$observed" ]]; then
      old="${observed%%|*}"
      new="${observed#*|}"
      if [[ "$FORGE_APP_BEFORE" == "-" || "$FORGE_APP_BEFORE" == "$old" ]]; then
        if [[ "$FORGE_APP_AFTER" == "-" || "$FORGE_APP_AFTER" == "$new" ]]; then
          FORGE_APP_BEFORE="$old"
          FORGE_APP_AFTER="$new"
        fi
      fi
    fi
  fi
  # Only compare versions when both observations are verified.
  if [[ "$FORGE_APP_BEFORE" == "-" || "$FORGE_APP_AFTER" == "-" ]]; then
    FORGE_APP_BEFORE="-"
    FORGE_APP_AFTER="-"
  fi
}

# 0 changed, 1 unchanged, 2 unobservable. Do not consume or publish the final
# result: later hooks may fail and roll the guest back.
forge_app_builtin_changed() (
  # The post-update policy observes the built-in updater, not the custom
  # application reported in the final table. A custom version never proves
  # (or disproves) a separate built-in application change.
  if [[ -n "$FORGE_APP_LOCAL_DIR" ]]; then
    FORGE_APP_LOCAL_DIR=""
    FORGE_APP_SLUG="${4:-}"
    [[ "$FORGE_APP_SLUG" =~ ^[a-z0-9_-]+$ && "$FORGE_APP_SLUG" != - ]] || return 2
  fi
  FORGE_APP_BEFORE="$2"
  forge_app_observe "$1" "$3" true
  [[ "$FORGE_APP_BEFORE" != "-" && "$FORGE_APP_AFTER" != "-" ]] || return 2
  [[ "$FORGE_APP_BEFORE" != "$FORGE_APP_AFTER" ]]
)

forge_app_finalize() {
  local vmid="$1" log_file="${2:-}" allow_log_fallback="${3:-false}"
  [[ "$FORGE_APP_FINISHED" != true ]] || return 0
  FORGE_APP_FINISHED=true
  forge_app_observe "$vmid" "$log_file" "$allow_log_fallback"
  # No network request for no-op/unknown/failed or recovered updates.
  if [[ "$allow_log_fallback" == true && -n "$FORGE_APP_SLUG" &&
        "$FORGE_APP_BEFORE" != "-" && "$FORGE_APP_AFTER" != "-" &&
        "$FORGE_APP_BEFORE" != "$FORGE_APP_AFTER" ]]; then
    FORGE_APP_REPOSITORY="$(forge_app_repository "$FORGE_APP_SLUG")"
  fi
  if [[ "${FORGE_RESULTS_AGGREGATE:-}" == bulk && -n "${FORGE_APP_RESULT_FILE:-}" ]]; then
    printf '%s\t%s\t%s\n' "$FORGE_APP_BEFORE" "$FORGE_APP_AFTER" "$FORGE_APP_REPOSITORY" > "$FORGE_APP_RESULT_FILE" ||
      printf 'WARNING: could not transfer application versions to bulk summary\n' >&2
  fi
}
