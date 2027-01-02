#!/bin/bash
# Enter the guarded distribution migration stage with the same-run archive.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 1
[[ $# == 3 && "$1" =~ ^[1-9][0-9]*$ && "$2" == *:* ]] || exit 2
vmid="$1" backup="$2" target_record="$3"
[[ "${FORGE_RESOURCE_PLAN_READY:-}" == true && "${FORGE_SCHEDULED_MODE:-}" != scheduled ]] || exit 2
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 1
source "$script_dir/../resources/decisions.sh" || exit 1
forge_resource_load_plan || exit 1
[[ "${FORGE_PLAN_OS_DECISION[$vmid]:-}" == approved &&
   "${FORGE_PLAN_DECISION[$vmid]:-}" != skip ]] || exit 2
source "$script_dir/../../config/get.sh" || exit 1
config_get || exit 1
[[ "${CONFIG[CREATE_BACKUP_BEFORE_LXC_UPDATE]}" == true &&
   "${CONFIG[ROLLBACK_ON_FAILURE]}" == true &&
   "${CONFIG[HEALTH_CHECK]}" == true ]] || exit 2
info="$(bash "$script_dir/../checks/get-info.sh" "$vmid" all "$target_record")" || exit $?
exec python3 "$script_dir/debian/migrate.py" "$vmid" "$backup" \
  "${FORGE_PLAN_OS_FROM[$vmid]}" "${FORGE_PLAN_OS_TARGET[$vmid]}" "${FORGE_PLAN_OS_CODENAME[$vmid]}" \
  "$info" "${CONFIG[MIN_ROOT_DISK_FREE_MB]}" "${CONFIG[MIN_RAM_AVAILABLE_MB]}"
