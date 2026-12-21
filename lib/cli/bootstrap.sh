#!/bin/bash
# CLI startup checks and command-specific configuration policy.
# Internal sourced library; functions run in the owning Forge shell.

# F246: user-facing presentation only; the validated configuration owns the
# language, never untrusted environment values or external updater output.
forge_tr() {
  python3 "$FORGE_DIR/lib/i18n/translate.py" "$@"
}

# Refuse local edits before loading configuration or dispatching any command.
# Compare the actual bytes and staged blob to the installed commit, not the
# remote branch or Git status (which can hide assume-unchanged files).
check_default_config_integrity() {
  local top expected actual staged
  command -v git >/dev/null 2>&1 || fail "Git is required to verify forge.conf.default"
  top="$(git -C "$FORGE_DIR" rev-parse --show-toplevel)" ||
    fail "cannot verify forge.conf.default against the installed Git commit"
  [[ "$(cd "$top" && pwd -P)" == "$(cd "$FORGE_DIR" && pwd -P)" ]] ||
    fail "cannot verify forge.conf.default outside the Forge Git checkout"
  expected="$(git -C "$FORGE_DIR" rev-parse --verify HEAD:forge.conf.default)" ||
    fail "cannot read forge.conf.default from the installed Git commit"
  if [[ ! -f "$CONFIG_FILE" || -L "$CONFIG_FILE" || ! -r "$CONFIG_FILE" ]] ||
     ! actual="$(git -C "$FORGE_DIR" hash-object --no-filters -- "$CONFIG_FILE")" ||
     ! staged="$(git -C "$FORGE_DIR" rev-parse --verify :forge.conf.default)" ||
     [[ "$actual" != "$expected" || "$staged" != "$expected" ]]; then
    fail "forge.conf.default differs from the installed commit or is unavailable. Move local overrides to forge.conf and restore forge.conf.default from HEAD after reviewing your changes. No files were restored automatically."
  fi
}

check_persistent_frontend() {
  [[ -r "$PERSISTENT_SCRIPT" ]] || {
    printf 'ERROR: Forge persistent session helper is not readable: %s\n' "$PERSISTENT_SCRIPT" >&2
    exit 1
  }
  # shellcheck source=/dev/null
  source "$PERSISTENT_SCRIPT" || exit 1
  forge_persistent_init || exit 1

  # Reattachment is a CLI frontend action, not a new Forge run; the updater
  # already owns the lock, and attempting to take it here would block access.
  if [[ "${1:-}" == back ]]; then
    [[ $# -eq 1 ]] || { printf 'ERROR: usage: forge back\n' >&2; exit 1; }
    forge_persistent_back
    exit $?
  fi

  # An active persistent job is checked BEFORE the existing flock rejection, so
  # the operator gets an actionable instruction even after reconnecting via SSH.
  if [[ "${FORGE_PERSISTENT_INNER:-}" != 1 ]]; then
    case "${1:-}:${2:-}" in
      host:update|lxc:update|update:all)
        if forge_persistent_active; then
          printf 'ERROR: a persistent Forge update is already running. Execute: forge back\n' >&2
          exit 1
        fi
        ;;
    esac
  fi
}

load_cli_config() {
  case "${1:-}" in
    validate-config|show-config|status|history|host|lxc|check)
      config_get_files "$CONFIG_FILE" "$LOCAL_CONFIG_FILE" || exit 1
      export FORGE_LANGUAGE="${CONFIG[LANGUAGE]}"
      write_runtime_state
      export FORGE_RUNTIME_CONFIG_READY=true
      ;;
    help|-h|--help|self-update|--version|'')
      # Read presentation language if possible, without requiring valid overrides.
      if config_get_files "$CONFIG_FILE" "$LOCAL_CONFIG_FILE" >/dev/null 2>&1; then
        export FORGE_LANGUAGE="${CONFIG[LANGUAGE]}"
      fi
      ;;
  esac

  # F238: load normal update configuration, but do not require it for an
  # explicit self-update: a self-update may need to repair invalid defaults.
  if [[ "${1:-}" == update ]]; then
    config_get_files "$CONFIG_FILE" "$LOCAL_CONFIG_FILE" || exit 1
    export FORGE_LANGUAGE="${CONFIG[LANGUAGE]}"
    write_runtime_state
    export FORGE_RUNTIME_CONFIG_READY=true
  fi
}
