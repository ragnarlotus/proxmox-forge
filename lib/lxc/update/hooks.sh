#!/bin/bash
# Description: Executes one phase of an LXC's local Forge hooks inside that container in lexical order; it does not perform logging or orchestration.

set -u

[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] || {
  printf 'ERROR: this Forge component is internal; run it through the forge CLI\n' >&2
  exit 1
}
bash "$FORGE_RUNTIME_GUARD" || exit 1

fail() {
  printf 'ERROR: %s\n' "$*" >&2
  exit 1
}

[[ $# -eq 3 ]] || fail "usage: hooks.sh VMID HOOKS_DIR PHASE"
vmid="$1"
hooks_dir="$2"
phase="$3"
case "$phase" in pre-update|update|post-update) ;; *) fail "unsupported hook phase '$phase'" ;; esac

[[ "$vmid" =~ ^[0-9]+$ ]] || fail "VMID must be numeric"
[[ "$hooks_dir" == /* ]] || fail "HOOKS_DIR must be an absolute path"
command -v pct >/dev/null 2>&1 || fail "pct is not available"

target_dir="$hooks_dir/$vmid/$phase"

if [[ ! -d "$target_dir" ]]; then
  printf 'hooks=skipped vmid=%s phase=%s reason=no_target_directory\n' "$vmid" "$phase"
  exit 0
fi

# Preserve errors from discovery instead of treating them as an empty phase.
list_file="$(mktemp)" || fail "cannot create hook list"
trap 'rm -f -- "$list_file"' EXIT
set -o pipefail
find "$target_dir" -maxdepth 1 -type f -name '*.sh' -print0 | LC_ALL=C sort -z > "$list_file" ||
  fail "cannot enumerate $phase hooks"
mapfile -d '' -t scripts < "$list_file"

if (( ${#scripts[@]} == 0 )); then
  printf 'hooks=skipped vmid=%s phase=%s reason=no_scripts\n' "$vmid" "$phase"
  exit 0
fi

for script in "${scripts[@]}"; do
  script_name="${script##*/}"

  printf 'hook=start vmid=%s phase=%s script=%s\n' "$vmid" "$phase" "$script_name"

  pct exec "$vmid" -- bash -s -- < "$script" 200>&-
  script_result=$?

  if (( script_result != 0 )); then
    printf 'ERROR: hook failed for LXC %s: %s (exit code: %s)\n' \
      "$vmid" "$script_name" "$script_result" >&2
    exit "$script_result"
  fi

  printf 'hook=success vmid=%s phase=%s script=%s\n' "$vmid" "$phase" "$script_name"
done

printf 'hooks=success vmid=%s phase=%s count=%s\n' "$vmid" "$phase" "${#scripts[@]}"
