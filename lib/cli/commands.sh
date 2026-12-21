#!/bin/bash
# Dispatch public commands to their guarded workflows.
# Internal sourced library; functions run in the owning Forge shell.

run_update_all() {
  local mode="$1"

  [[ -r "$UPDATE_ALL_SCRIPT" ]] || fail "update coordinator is not readable: $UPDATE_ALL_SCRIPT"
  if [[ "$mode" == scheduled ]]; then
    [[ "${CONFIG[SCHEDULED_UPDATE_HOST]}" == true || -n "${CONFIG[SCHEDULED_UPDATE_LXC]}" ]] ||
      fail "scheduled updates have no authorized targets"
    export FORGE_SCHEDULED_MODE=scheduled
    [[ -z "$scheduled_allowlist" ]] || ensure_lxc_environment
    bash "$UPDATE_ALL_SCRIPT" "$mode" "$scheduled_allowlist"
  else
    ensure_lxc_environment
    bash "$UPDATE_ALL_SCRIPT" "$mode"
  fi
}

# F228: read the retained logs only; neither query creates a log nor invokes a target.
# Global CLI locking is preserved until F131 introduces independent jobs.
run_history() {
  local mode="$1" fqdn
  shift
  [[ -r "$HISTORY_SCRIPT" ]] || fail "history renderer is not readable: $HISTORY_SCRIPT"
  command -v python3 >/dev/null 2>&1 || fail "Python 3 is required for history queries"
  fqdn="$(hostname -f)" || fail "could not determine Proxmox host FQDN"
  python3 "$HISTORY_SCRIPT" "$mode" "${CONFIG[LOG_DIR]}" "$fqdn" "$@"
}

# Only check commands accept the optional trailing notification flag.
run_check() {
  local scope="$1" notify=none mode arg
  shift
  if (( $# > 0 )) && [[ "${!#}" == --notify ]]; then
    notify=disabled
    [[ "${CONFIG[EMAIL_NOTIFICATIONS]}" != true ]] || notify=enabled
    set -- "${@:1:$#-1}"
  fi
  for arg in "$@"; do
    [[ "$arg" != --* ]] || fail "invalid check option '$arg'; --notify must appear once at the end"
  done
  case "$scope" in
    host)
      [[ $# -eq 0 ]] || fail "usage: forge host check [--notify]"
      mode=host
      ;;
    all)
      [[ $# -eq 1 && "$1" == all ]] || fail "usage: forge check all [--notify]"
      mode=all
      shift
      ;;
    lxc)
      [[ $# -ge 1 ]] || fail "usage: forge lxc check TARGET [TARGET...]|all [--notify]"
      if [[ "$1" == all ]]; then
        [[ $# -eq 1 ]] || fail "'all' cannot be combined with explicit LXC targets"
        mode=lxc
        shift
      else
        mode=selected
      fi
      ;;
    *) fail "invalid check scope" ;;
  esac
  source "$FORGE_DIR/lib/workflows/check.sh" || fail "could not load check workflow"
  forge_check_run "$mode" "$notify" "$@"
}

main() {
  local command="${1:-}" target_record

  case "$command" in
    validate-config)
      [[ $# -eq 1 ]] || fail "validate-config does not accept additional arguments"
      check_automatic_lxc_conflicts
      if [[ -f "$LOCAL_CONFIG_FILE" ]]; then
        forge_tr cli.config_ok "defaults=$CONFIG_FILE" "overrides=$LOCAL_CONFIG_FILE"
      else
        forge_tr cli.config_ok "defaults=$CONFIG_FILE" "overrides=$(forge_tr cli.no_overrides)"
      fi
      ;;
    show-config)
      [[ $# -eq 1 ]] || fail "show-config does not accept additional arguments"
      [[ -r "$CONFIG_SHOW_SCRIPT" ]] || fail "config show helper is not readable: $CONFIG_SHOW_SCRIPT"
      # shellcheck source=/dev/null
      source "$CONFIG_SHOW_SCRIPT" || fail "could not load config show helper"
      config_show || fail "could not show effective Forge configuration"
      ;;
    status)
      [[ $# -eq 1 || ( $# -eq 2 && "$2" == --json ) ]] || fail "usage: forge status [--json]"
      run_history status "${@:2}"
      ;;
    history)
      [[ $# -ge 1 && $# -le 3 ]] || fail "usage: forge history [RUN_ID] [--json]"
      run_history history "${@:2}"
      ;;
    host)
      if [[ "${2:-}" == check ]]; then
        run_check host "${@:3}"
        return $?
      fi
      [[ $# -eq 2 && "$2" == update ]] || fail "usage: forge host update | forge host check [--notify]"
      [[ -r "$HOST_UPDATE_SCRIPT" ]] || fail "host update workflow is not readable: $HOST_UPDATE_SCRIPT"
      if [[ "${FORGE_UI_UNIFIED:-}" == true ]]; then
        printf 'preflight=complete\n'
      fi
      bash "$HOST_UPDATE_SCRIPT"
      ;;
    lxc)
      case "${2:-}" in
        list-targets)
          [[ $# -eq 2 ]] || fail "usage: forge lxc list-targets"
          [[ -r "$LXC_LIST_TARGETS_SCRIPT" ]] || fail "LXC target-list helper is not readable: $LXC_LIST_TARGETS_SCRIPT"
          ensure_lxc_environment
          bash "$LXC_LIST_TARGETS_SCRIPT" "${CONFIG[UPDATE_STOPPED_LXC]}" "${CONFIG[EXCLUDE]}"
          ;;
        check)
          run_check lxc "${@:3}"
          ;;
        update)
          [[ $# -ge 3 ]] || fail "usage: forge lxc update TARGET [TARGET...]|all"
          if [[ "$3" == all ]]; then
            [[ $# -eq 3 ]] || fail "'all' cannot be combined with explicit LXC targets"
            run_update_all lxc
          elif [[ $# -eq 3 ]]; then
            [[ -r "$LXC_UPDATE_SCRIPT" ]] || fail "LXC update workflow is not readable: $LXC_UPDATE_SCRIPT"
            if [[ "${FORGE_UI_UNIFIED:-}" == true ]]; then
              printf 'preflight=complete\n'
            fi
            bash "$LXC_UPDATE_SCRIPT" "${prepared_ids[0]}"
          else
            [[ -r "$UPDATE_ALL_SCRIPT" ]] || fail "update coordinator is not readable: $UPDATE_ALL_SCRIPT"
            bash "$UPDATE_ALL_SCRIPT" selected "${prepared_ids[@]}"
          fi
          ;;
        *)
          fail "usage: forge lxc list-targets | forge lxc update|check TARGET [TARGET...]|all"
          ;;
      esac
      ;;
    self-update)
      [[ $# -eq 1 || $# -eq 2 ]] || fail "usage: forge self-update [BRANCH|VERSION|COMMIT]"
      [[ -r "$SELF_UPDATE_SCRIPT" ]] || fail "self-update helper is not readable"
      [[ $# -eq 1 || -n "$2" ]] || fail "empty Forge revision"
      bash "$SELF_UPDATE_SCRIPT" update "$FORGE_DIR" "${2-main}"
      ;;
    --version)
      [[ $# -eq 1 ]] || fail "usage: forge --version"
      source "$FORGE_DIR/lib/version.sh" || fail "version helper is unavailable"
      target_record="$(forge_git_version "$FORGE_DIR" HEAD)" || fail "cannot describe installed Forge revision"
      printf 'Forge %s\n' "$target_record"
      ;;
    check)
      run_check all "${@:2}"
      ;;
    update)
      [[ $# -eq 2 && ( "$2" == all || "$2" == scheduled ) ]] ||
        fail "usage: forge update all|scheduled"
      run_update_all "$2"
      ;;
    help|-h|--help)
      [[ -r "$HELP_SCRIPT" ]] || fail "CLI help script is not readable: $HELP_SCRIPT"
      bash "$HELP_SCRIPT"
      ;;
    '')
      [[ -r "$HELP_SCRIPT" ]] || fail "CLI help script is not readable: $HELP_SCRIPT"
      bash "$HELP_SCRIPT"
      exit 1
      ;;
    *)
      fail "unknown command '$command'"
      ;;
  esac
}
