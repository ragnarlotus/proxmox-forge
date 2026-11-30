#!/bin/bash
# Manual self-update prompt, persistent launch and foreground/compact execution.
# Internal sourced library; functions run in the owning Forge shell.

# This opt-in prompt runs only before manual updates, never inside a
# mutating stage or scheduled execution. The global lock is already held.
offer_self_update() {
  local check_result answer
  [[ "${CONFIG[CHECK_FORGE_UPDATES_BEFORE_UPDATE]:-false}" == true ]] || return 0
  [[ "${FORGE_SELF_UPDATE_SKIP_PROMPT:-}" != 1 ]] || return 0
  if [[ ! -t 0 || ! -t 1 || ! -r /dev/tty ]]; then
    printf 'NOTICE: Forge version prompt skipped (no interactive terminal)\n' >&2
    return 0
  fi
  if [[ ! -r "$SELF_UPDATE_SCRIPT" ]]; then
    printf 'WARNING: cannot check Forge updates: self-update helper is missing\n' >&2
    return 0
  fi
  check_result="$(bash "$SELF_UPDATE_SCRIPT" check "$FORGE_DIR" main)" || {
    printf 'WARNING: Forge version check failed; continuing with installed version\n' >&2
    return 0
  }
  [[ "$check_result" == self_update=available\ * ]] || return 0
  forge_tr cli.prompt.available
  printf '%s\n' "$check_result"
  while :; do
    printf '%s ' "$(forge_tr cli.prompt.question)"
    if ! IFS= read -r answer </dev/tty; then
      printf '\n%s\n' "$(forge_tr cli.prompt.interrupted)" >&2
      return 1
    fi
    case "$answer" in
      y|Y|yes|YES|s|S|si|SI|sí|SÍ)
        bash "$SELF_UPDATE_SCRIPT" update "$FORGE_DIR" main || {
          forge_tr cli.prompt.failed >&2
          return 1
        }
        forge_tr cli.prompt.restarting
        # The new CLI must acquire the global lock before any new mutation.
        # The old shell is replaced; its exit trap is not run.
        export FORGE_SELF_UPDATE_SKIP_PROMPT=1 FORGE_SELF_UPDATE_REEXEC=1
        exec "$FORGE_ENTRYPOINT" "$@"
        ;;
      n|N|no|NO|'') return 0 ;;
      c|C|cancel|CANCEL|cancelar|CANCELAR) forge_tr cli.prompt.cancelled; return 1 ;;
      *) forge_tr cli.prompt.invalid ;;
    esac
  done
}

check_cli_self_update() {
  case "${1:-}:${2:-}" in
    host:update|lxc:update|update:all)
      offer_self_update "$@" || exit 1
      ;;
  esac
}

# F131: the foreground authorization remains outside tmux. The persistent
# worker consumes the existing plan and revalidates safety, without prompting.
launch_persistent_if_enabled() {
if [[ "${FORGE_PERSISTENT_INNER:-}" != 1 ]]; then
  case "${1:-}:${2:-}" in
    host:update|lxc:update|update:all)
      if [[ "${CONFIG[PERSISTENT_UPDATE_SESSION]}" == true ]]; then
        forge_persistent_prepare || exit 1
      if [[ "${FORGE_RESOURCE_PLAN_READY:-}" == true ]]; then
        FORGE_RESOURCE_HANDOFF="$run_id"
      fi
      if ! forge_persistent_spawn "$FORGE_ENTRYPOINT" "$@"; then
        exit 1
      fi
      # The outer CLI must not retain flock while attached, or the tmux
      # worker would be blocked. The real worker takes a fresh flock itself.
      # Keep the completed resource plan until its worker consumes it.
      if [[ "${FORGE_RESOURCE_PLAN_READY:-}" != true ]]; then
        : > "$LOCK_FILE" || fail "could not release Forge launcher state"
      fi
      trap - EXIT
      flock -u "$LOCK_FD" || {
        printf 'ERROR: could not hand off the Forge update lock\n' >&2
        exit 1
      }
      exec 200>&-
      unset FORGE_CONTEXT FORGE_RUN_ID FORGE_LOCK_FILE FORGE_LOCK_FD
      unset FORGE_RUNTIME_GUARD FORGE_RUNTIME_CONFIG_READY
        forge_persistent_attach
        exit $?
      fi
      ;;
  esac
fi

}

# Compact presentation is a single read-only consumer for the entire manual
# update. The left side keeps its original stdin (including a terminal).
# Raw and scheduled runs still execute directly in the CLI shell.
run_with_progress() {
  local view="$1" target="$2"
  shift 2
  local presenter="$FORGE_DIR/lib/ui/progress.py"
  local -a statuses=()

  if [[ -t 1 && "${FORGE_OUTPUT_MODE:-compact}" != full ]]; then
    [[ -r "$presenter" ]] || fail "compact presenter is not readable: $presenter"
    command -v python3 >/dev/null 2>&1 || fail "Python 3 is required for compact output"
    "$@" 2>&1 | python3 -u "$presenter" "$view" "$target" --unified-preflight 200>&-
    statuses=("${PIPESTATUS[@]}")
    if (( statuses[1] != 0 )); then
      printf 'ERROR: Forge compact output failed (exit %s); inspect the run log\n' "${statuses[1]}" >&2
      # Preserve the original updater failure code whenever there was one.
      (( statuses[0] != 0 )) && return "${statuses[0]}"
      return "${statuses[1]}"
    fi
    return "${statuses[0]}"
  fi
  "$@"
}

run_update_session() {
  prepare_lxc_resource_plan "$@"
  launch_persistent_if_enabled "$@"
  initialize_run_log "$@"
  main "$@"
}

run_compact_session() {
  # The pipeline function executes in a subshell. Explicitly own run logging
  # there; the parent retains the lock until both pipeline processes exit.
  export FORGE_UI_UNIFIED=true
  trap cleanup_run_state EXIT
  run_update_session "$@"
}

run_cli_session() {
  case "${1:-}:${2:-}" in
    host:update|lxc:update|update:all)
      if [[ -t 1 && "${FORGE_OUTPUT_MODE:-compact}" != full &&
            ( "${FORGE_PERSISTENT_INNER:-}" == 1 || "${CONFIG[PERSISTENT_UPDATE_SESSION]}" != true ) ]]; then
        view=bulk presentation_target=all
        case "$1" in
          host) view=host; presentation_target=HOST ;;
          lxc)
            if [[ $# -eq 3 && "$3" != all ]]; then
              view=lxc; presentation_target="$3"
            elif [[ "${3:-}" == all ]]; then
              presentation_target=lxc
            else
              presentation_target=selected
            fi
            ;;
        esac
        run_with_progress "$view" "$presentation_target" run_compact_session "$@"
        exit $?
      fi
      ;;
  esac
  run_update_session "$@"
}
