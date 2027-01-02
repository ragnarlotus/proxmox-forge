#!/bin/bash
# Requirements, mutating stage selection, built-in updates and conditional hooks.
# Sourced only by the guarded LXC update coordinator; shared transaction state
# remains in its owning shell. No work is performed when this library is sourced.

check_update_requirements() {
  requirements_output_file="$(mktemp)" || finish_failed requirements 1

  bash "$log_capture_script" "$log_file" requirements -- \
    bash -o pipefail -c 'bash "$1" "$2" "$3" | tee "$4"' \
      _ "$requirements_script" "$vmid" "$target_record" "$requirements_output_file"
  stage_result=$?

  if (( stage_result != 0 )); then
    rm -f "$requirements_output_file"
    finish_failed requirements "$stage_result"
  fi

  requirements_record="$(grep '^requirements=ok ' "$requirements_output_file" | tail -n 1)"
  rm -f "$requirements_output_file"

  forge_parse_fields "$requirements_record" RECORD_FIELDS || finish_failed requirements 1 "invalid requirements record"
  package_manager="${RECORD_FIELDS[package_manager]:-}"
  application_updater="${RECORD_FIELDS[application_updater]:-}"
  [[ -n "$package_manager" ]] || finish_failed requirements 1
  [[ -n "$application_updater" ]] || finish_failed requirements 1

  # Capture the explicitly configured local app or verified Community Scripts
  # version before any protected mutation, reusing valid preflight evidence.
  forge_app_begin "$vmid" "$application_updater" "$preflight_app_slug" "$preflight_app_version" "${CONFIG[HOOKS_DIR]}"
}

run_hook_phase() {
  local phase="$1" stage="$2" rc
  if [[ "${CONFIG[RUN_UPDATE_HOOKS]}" != true ]]; then
    record_skipped_stage "$stage" disabled
  elif [[ "$phase" != post-update && "$preflight_hook_decision" == current ]]; then
    record_skipped_stage "$stage" application_current
  elif [[ "$phase" != post-update && "$preflight_hook_decision" == unknown_disabled ]]; then
    record_skipped_stage "$stage" version_undetermined
  elif [[ "${hook_planned[$phase]}" != true ]]; then
    record_skipped_stage "$stage" no_scripts
  else
    FORGE_APT_ACTIVE=true
    builtin_apt_after=""
    bash "$log_capture_script" "$log_file" "$stage" -- \
      bash "$hooks_script" "$vmid" "${CONFIG[HOOKS_DIR]}" "$phase"
    rc=$?
    if (( rc != 0 )); then
      run_recovery "$stage" "$rc"
      finish_failed "$stage" "$rc"
    fi
  fi
}

plan_update_stages() {
  # Consume the locked preflight decision, then inspect eligible phases before
  # backup planning. Post-update remains conditional on built-in changes.
  if [[ "${CONFIG[RUN_UPDATE_HOOKS]}" == true ]]; then
    source "$script_dir/scripts/script-files.sh" || finish_failed requirements 1 "cannot load script helpers"
    for phase in pre-update update post-update; do
      [[ "$phase" == post-update || "$preflight_hook_decision" == run ]] || continue
      forge_lxc_has_hooks "${CONFIG[HOOKS_DIR]}/$vmid/$phase"
      case $? in
        0) hook_planned[$phase]=true ;;
        1) ;;
        *) finish_failed requirements 1 "cannot inspect $phase hooks" ;;
      esac
    done
  fi

  application_update_planned=false
  if [[ "${CONFIG[UPDATE_LXC_APPLICATION]}" == true && "$application_updater" != none ]]; then
    application_update_planned=true
  fi

  builtin_planned=false
  if [[ "$os_migration_planned" == true || "${CONFIG[UPDATE_LXC_PACKAGES]}" == true || "$application_update_planned" == true ]]; then
    builtin_planned=true
  fi
  mutation_planned=false
  if [[ "$builtin_planned" == true || "${hook_planned[pre-update]}" == true || "${hook_planned[update]}" == true ]]; then
    mutation_planned=true
  fi
}

execute_update_stages() {
  local builtin_app_slug=""
  # Capture immediately before the first stage that can change packages.
  # Backup and resource preparation have finished, so their external effects
  # cannot be mistaken for changes made by the built-in update stages.
  if [[ "$mutation_planned" == true ]]; then
    forge_apt_begin "$vmid" ||
      printf 'WARNING: cannot capture APT baseline for LXC %s; upgrade count will be unavailable\n' "$vmid" >&2
  fi

  run_hook_phase pre-update hooks_pre_update

  # The run-wide baseline also describes the state before built-in updates
  # unless a pre-update hook ran. Keep a separate measurement in that case.
  if [[ "${hook_planned[post-update]}" == true && "$builtin_planned" == true ]]; then
    builtin_probe_dir="$(mktemp -d)" || {
      run_recovery hooks_post_update 1
      finish_failed hooks_post_update 1 "cannot create built-in update observation"
    }
    if [[ "${hook_planned[pre-update]}" != true && -n "$FORGE_APT_DIR" &&
          -s "$FORGE_APT_DIR/before" ]]; then
      builtin_apt_before="$FORGE_APT_DIR/before"
    elif forge_apt_snapshot_sorted "$vmid" "$builtin_probe_dir/before"; then
      builtin_apt_before="$builtin_probe_dir/before"
    else
      builtin_unknown=true
    fi
    if [[ "$application_update_planned" == true ]]; then
      if [[ -n "${FORGE_APP_LOCAL_DIR:-}" ]]; then
        # The reported custom app is not the built-in updater. Keep the
        # latter's verified identity and own before-state for post-update.
        read -r builtin_app_slug builtin_app_before <<< "$(forge_app_begin "$vmid" "$application_updater"; printf '%s %s\n' "${FORGE_APP_SLUG:--}" "$FORGE_APP_BEFORE")"
      elif [[ "${hook_planned[pre-update]}" == true ]]; then
        builtin_app_before="$(forge_app_begin "$vmid" "$application_updater"; printf '%s\n' "$FORGE_APP_BEFORE")"
      else
        builtin_app_before="$FORGE_APP_BEFORE"
      fi
    fi
  fi

  if [[ "$os_migration_planned" == true ]]; then
    FORGE_APT_ACTIVE=true
    [[ -n "$backup_volume" ]] || finish_failed os_release_upgrade 1 "migration recovery archive missing"
    bash "$log_capture_script" "$log_file" os_release_upgrade -- \
      bash "$script_dir/os/migrate.sh" "$vmid" "$backup_volume" "$target_record"
    stage_result=$?
    if (( stage_result != 0 )); then
      run_recovery os_release_upgrade "$stage_result"
      finish_failed os_release_upgrade "$stage_result"
    fi
    builtin_changed=true
    record_skipped_stage packages_update replaced_by_release_upgrade
    forge_apt_inspect_held "$vmid" "$log_file" "$log_capture_script" "$log_write_script" "$held_packages_script"
  elif [[ "${CONFIG[UPDATE_LXC_PACKAGES]}" == true ]]; then
    FORGE_APT_ACTIVE=true
    packages_args=("$vmid" "$package_manager")
    # An unconditional pre-update hook may have changed repositories, indexes
    # or package state. Never pass reuse evidence across that boundary.
    if [[ "${hook_planned[pre-update]}" != true && -n "$preflight_apt_index" ]]; then
      packages_args+=("$preflight_apt_index")
    fi
    bash "$log_capture_script" "$log_file" packages_update -- \
      bash "$packages_update_script" "${packages_args[@]}"
    stage_result=$?

    # Inspect only held APT packages with pending upgrades (current APT lists).
    # This is informational and cannot prove why a Community Script failed.
    forge_apt_inspect_held "$vmid" "$log_file" "$log_capture_script" "$log_write_script" "$held_packages_script"
    if (( stage_result != 0 )); then
      run_recovery packages_update "$stage_result"
      finish_failed packages_update "$stage_result"
    fi
  else
    record_skipped_stage packages_update disabled
    if [[ "$application_update_planned" == true ]]; then
      # Inspect only held APT packages with pending upgrades (current APT lists).
      # This is informational and cannot prove why a Community Script failed.
      forge_apt_inspect_held "$vmid" "$log_file" "$log_capture_script" "$log_write_script" "$held_packages_script"
    else
      record_skipped_stage held_packages no_applicable_apt_update
    fi
  fi

  if [[ "${CONFIG[UPDATE_LXC_APPLICATION]}" == true ]]; then
    if [[ "$application_update_planned" == true ]]; then FORGE_APT_ACTIVE=true; fi
    bash "$log_capture_script" "$log_file" application_update -- \
      bash "$application_update_script" "$vmid" "$application_updater"
    stage_result=$?

    if (( stage_result != 0 )); then
      run_recovery application_update "$stage_result"
      finish_failed application_update "$stage_result"
    fi
  else
    record_skipped_stage application_update disabled
  fi

  if [[ "${hook_planned[post-update]}" == true && "$builtin_planned" == true ]]; then
    if [[ -n "$builtin_apt_before" ]]; then
      forge_apt_state_changed "$vmid" "$builtin_apt_before" "$builtin_probe_dir/after"
      case $? in
        0) builtin_changed=true; builtin_apt_after="$builtin_probe_dir/after" ;;
        1) builtin_apt_after="$builtin_probe_dir/after" ;;
        *) builtin_unknown=true ;;
      esac
    fi
    if [[ "$application_update_planned" == true ]]; then
      forge_app_builtin_changed "$vmid" "$builtin_app_before" "$log_file" "${builtin_app_slug:-}"
      case $? in
        0) builtin_changed=true ;;
        1) ;;
        *) builtin_unknown=true ;;
      esac
    fi
  fi

  run_hook_phase update hooks_update

  if [[ "${CONFIG[RUN_UPDATE_HOOKS]}" != true ]]; then
    record_skipped_stage hooks_post_update disabled
  elif [[ "${hook_planned[post-update]}" != true ]]; then
    record_skipped_stage hooks_post_update no_scripts
  elif [[ "$builtin_changed" == true ]]; then
    run_hook_phase post-update hooks_post_update
  elif [[ "$builtin_unknown" == true ]]; then
    # An ambiguous observation cannot safely authorize a post-update hook
    # or silently omit a potentially required post-update repair.
    printf 'ERROR: cannot determine whether built-in updates changed LXC %s; post-update hooks not executed\n' "$vmid" >&2
    run_recovery hooks_post_update 1
    finish_failed hooks_post_update 1 "built-in update changes could not be verified"
  else
    record_skipped_stage hooks_post_update no_builtin_changes
  fi
}
