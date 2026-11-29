#!/bin/bash
# Read-only package availability, except refreshing APT indexes.
# 0 pending, 1 confirmed no package changes, 2 unknown.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 2
[[ $# -eq 1 && ( "$1" == host || "$1" =~ ^[1-9][0-9]*$ ) ]] || exit 2
target="$1"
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
run apt-get -o APT::Update::Error-Mode=any update >/dev/null 2>&1 || exit 2
# A dry-run returns success even if actions are planned. Require the complete
# English summary and distinguish held/not-upgraded packages from changes.
upgrade=dist-upgrade
[[ "$target" != host ]] || upgrade=full-upgrade
for operation in "$upgrade" autoremove; do
  output="$(run apt-get -s "$operation" 2>&1)" || exit 2
  summary="$(printf '%s\n' "$output" | awk '
    /^[0-9]+ upgraded, [0-9]+ newly installed, [0-9]+ to remove and [0-9]+ not upgraded\.$/ {
      count++; changes=($1>0 || $3>0 || $6>0)
    }
    END { if (count!=1) exit 1; print changes ? "pending" : "current" }
  ')" || exit 2
  [[ "$summary" != pending ]] || exit 0
  if grep -Eq '^(Inst|Remv|Conf) ' <<< "$output"; then exit 0; fi
done
exit 1
