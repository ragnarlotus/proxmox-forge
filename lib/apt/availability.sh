#!/bin/bash
# Read-only package availability, except refreshing APT indexes.
# Gate: 0 pending maintenance, 1 no changes, 2 unknown.
# Report: inspect the upgrade operation only and emit its simulated counts.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 2
[[ ( $# -eq 1 || $# -eq 2 ) && ( "$1" == host || "$1" =~ ^[1-9][0-9]*$ ) ]] || exit 2
target="$1" mode="${2:-gate}"
[[ "$mode" == gate || "$mode" == report ]] || exit 2
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 2
source "$script_dir/commands.sh" || exit 2
run() {
  if [[ "$target" == host ]]; then
    timeout 120 env LC_ALL=C DEBIAN_FRONTEND=noninteractive "$@" </dev/null 200>&-
  else
    timeout 120 pct exec "$target" -- env LC_ALL=C DEBIAN_FRONTEND=noninteractive "$@" </dev/null 200>&-
  fi
}
# An incomplete dpkg transaction must not be interpreted as a confirmed no-op.
audit="$(run dpkg --audit 2>&1)" || exit 2
[[ -z "$audit" ]] || exit 2
# A partially failed refresh can leave old candidate lists behind. Never use
# those to conclude that there is nothing to install.
config_before=""
if [[ "$target" != host ]]; then
  config_before="$(bash "$script_dir/index-fingerprint.sh" "$target" config 2>/dev/null)" ||
    config_before=""
fi
run apt-get -o APT::Update::Error-Mode=any update >/dev/null 2>&1 || exit 2
# The availability decision remains independent of this optional evidence.
# Capture only when the configuration was unchanged across the refresh.
if [[ "$config_before" =~ ^[0-9a-f]{64}$ ]]; then
  fingerprint="$(bash "$script_dir/index-fingerprint.sh" "$target" full 2>/dev/null)" ||
    fingerprint=""
  if [[ "$fingerprint" =~ ^[0-9a-f]{64}:[0-9a-f]{64}$ && "${fingerprint%%:*}" == "$config_before" ]]; then
    printf 'apt_index=%s\n' "$fingerprint"
  fi
fi
# A dry-run returns success even if actions are planned. Require the complete
# English summary and distinguish held/not-upgraded packages from changes.
upgrade="$(forge_apt_upgrade_operation "$target")" || exit 2
operations=("$upgrade")
[[ "$mode" == report ]] || operations+=(autoremove)
for operation in "${operations[@]}"; do
  output="$(run apt-get -s "$operation" 2>&1)" || exit 2
  summary="$(printf '%s\n' "$output" | awk '
    /^[0-9]+ upgraded, [0-9]+ newly installed, [0-9]+ to remove and [0-9]+ not upgraded\.$/ {
      count++; upgraded=$1; installed=$3; removed=$6; kept=$10
    }
    END { if (count!=1) exit 1; print upgraded, installed, removed, kept }
  ')" || exit 2
  read -r upgraded installed removed kept <<< "$summary"
  if [[ "$mode" == report ]]; then
    printf 'apt_upgraded=%s apt_installed=%s apt_removed=%s apt_kept=%s\n' \
      "$upgraded" "$installed" "$removed" "$kept"
    # Report actual upgrade candidates, not unrelated maintenance actions.
    [[ "$upgraded" == 0 ]] && exit 1
    exit 0
  fi
  [[ "$upgraded" == 0 && "$installed" == 0 && "$removed" == 0 ]] || exit 0
  if grep -Eq '^(Inst|Remv|Conf) ' <<< "$output"; then exit 0; fi
done
exit 1
