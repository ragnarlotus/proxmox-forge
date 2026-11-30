#!/bin/bash
# Description: Validates backup-only LXC recovery safety for the selected VMIDs without modifying Proxmox.

set -u

[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] || {
  printf 'ERROR: this Forge component is internal; run it through the forge CLI\n' >&2
  exit 1
}
bash "$FORGE_RUNTIME_GUARD" || exit 1

(( $# > 0 )) || exit 0

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)" || exit 1
# shellcheck source=/dev/null
source "$script_dir/../../config/get.sh" || exit 1
config_get || exit 1

node="$(hostname -s)" || exit 1
jobs_json="$(pvesh get /cluster/backup --output-format json)" || {
  printf 'ERROR: cannot read Proxmox backup jobs\n' >&2
  exit 1
}

python3 "$script_dir/../backup-jobs.py" conflicts "$node" \
  "${CONFIG[CREATE_BACKUP_BEFORE_LXC_UPDATE]}" \
  "${CONFIG[ROLLBACK_ON_FAILURE]}" "$@" <<< "$jobs_json"
