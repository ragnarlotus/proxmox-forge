#!/bin/bash
# Resolve current Community Scripts application defaults without running update.
# Based on community-scripts/core (MIT), misc/update.sh, core/build.func and
# ui/build-ui.func. The official application header runs only inside its LXC.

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

[[ ( $# -eq 1 || $# -eq 2 ) && "$1" =~ ^[1-9][0-9]*$ ]] ||
  fail "usage: community-resources.sh VMID [LAUNCHER_RECORD]"
vmid="$1"
script_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)" || exit 1
source "$script_dir/../results/application.sh" || exit 1

# Exit 2 means positively inspected but not a Community Scripts updater.
# Transport errors and malformed official launchers remain errors (exit 1).
launcher="${2:-}"
if [[ -z "$launcher" ]]; then
  launcher="$(forge_app_inspect_launcher "$vmid")" || fail "cannot inspect updater in LXC $vmid"
fi
forge_app_load_launcher "$launcher" || fail "invalid updater inspection response for LXC $vmid"
case "$FORGE_LAUNCHER_KIND" in
  absent|unrelated) exit 2 ;;
  official) slug="$FORGE_LAUNCHER_SLUG" ;;
  *) fail "cannot identify an official Community Scripts updater in LXC $vmid" ;;
esac
command -v curl >/dev/null 2>&1 || fail "curl is unavailable"

# Follow the official helper's script rename conventions. Fetch from the
# canonical official repository; do not follow redirects or execute on the host.
# Only a missing script permits trying a successor, not a network failure.
candidates=("$slug")
[[ "$slug" != alpine-* ]] || candidates+=("${slug#alpine-}")
without_version="$(printf '%s' "$slug" | sed -E 's/-v[0-9]+$//')"
[[ "$without_version" == "$slug" ]] || candidates+=("$without_version")
[[ "$slug" != pbs ]] || candidates+=(proxmox-backup-server)

definition=""
for name in "${candidates[@]}"; do
  [[ "$name" =~ ^[a-z0-9_-]+$ ]] || continue
  response="$(curl --fail --silent --show-error \
    --connect-timeout 3 --max-time 10 --max-filesize 1048576 \
    --proto '=https' --write-out '\n%{http_code}' \
    "https://raw.githubusercontent.com/community-scripts/ProxmoxVE/main/ct/$name.sh")"
  rc=$?
  http_status="${response##*$'\n'}"
  if (( rc == 22 )) && [[ "$http_status" == 404 ]]; then
    continue
  fi
  (( rc == 0 )) && [[ "$http_status" == 200 ]] ||
    fail "cannot download the official resource definition for LXC $vmid ($name)"
  definition="${response%$'\n'*}"
  break
done
[[ -n "$definition" ]] || fail "no official application definition found for LXC $vmid"

# Keep only application declarations: omit the remote bootstrap, header_info,
# variables(), update_script(), start and the rest of the installation/update.
# The current official ct scripts declare their defaults from APP= through
# the first top-level header_info call, including their OS-dependent branches.
# Unknown layouts fail instead of evaluating the entire application script.
declarations="$(printf '%s\n' "$definition" | awk '
  /^APP=/ && !started { started=1 }
  started && /^header_info([[:space:]]|$)/ { ended=1; exit }
  started { print }
  END { if (!started || !ended) exit 1 }
')" || fail "unsupported resource declaration layout for LXC $vmid ($name)"
[[ -n "$declarations" && "${#declarations}" -le 16384 ]] ||
  fail "invalid resource declaration block for LXC $vmid ($name)"

# Mirror Community Scripts OS initialization and the three APP_DEFAULT_*
# exports, without sourcing the engine or invoking any application updater.
# The block is passed as data through pct; evaluation is inside the guest only.
# This shares the trust model of running official Community Scripts updates.
probe="$(cat <<'PROBE'
unset var_cpu var_ram var_disk var_os var_version
unset APP_DEFAULT_CPU APP_DEFAULT_RAM APP_DEFAULT_DISK
[[ -r /etc/os-release ]] || exit 1
var_os="$(. /etc/os-release && printf '%s' "${ID:-}")"
var_version="$(. /etc/os-release && printf '%s' "${VERSION_ID:-}")"
[[ -n "$var_os" ]] || exit 1

eval "$1"

if [[ "${var_cpu:-}" =~ ^[1-9][0-9]{0,6}$ ]]; then
  export APP_DEFAULT_CPU="$var_cpu"
else
  exit 1
fi
if [[ "${var_ram:-}" =~ ^[1-9][0-9]{0,6}$ ]]; then
  export APP_DEFAULT_RAM="$var_ram"
else
  exit 1
fi
if [[ "${var_disk:-}" =~ ^[1-9][0-9]{0,6}$ ]]; then
  export APP_DEFAULT_DISK="$var_disk"
else
  exit 1
fi
printf 'APP_DEFAULT_CPU=%s\nAPP_DEFAULT_RAM=%s\nAPP_DEFAULT_DISK=%s\n' \
  "$APP_DEFAULT_CPU" "$APP_DEFAULT_RAM" "$APP_DEFAULT_DISK"
PROBE
)" || exit 1

output="$(pct exec "$vmid" -- env -u BASH_ENV -u ENV \
  bash --noprofile --norc -e -c "$probe" _ "$declarations" </dev/null 200>&-)" ||
  fail "could not resolve Community Scripts resources in LXC $vmid ($name)"

# Accept exactly one complete record; never source guest output on the host.
mapfile -t fields <<< "$output"
[[ "${#fields[@]}" == 3 &&
   "${fields[0]}" =~ ^APP_DEFAULT_CPU=[1-9][0-9]{0,6}$ &&
   "${fields[1]}" =~ ^APP_DEFAULT_RAM=[1-9][0-9]{0,6}$ &&
   "${fields[2]}" =~ ^APP_DEFAULT_DISK=[1-9][0-9]{0,6}$ ]] ||
  fail "invalid Community Scripts resource response from LXC $vmid ($name)"
printf '%s\n' "$output"
