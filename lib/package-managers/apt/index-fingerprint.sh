#!/bin/bash
# Optional evidence for reusing a successful APT refresh in this run.
# No guest files are written. Missing tools or unsupported paths mean no reuse.
set -u
[[ -r "${FORGE_RUNTIME_GUARD:-}" ]] && bash "$FORGE_RUNTIME_GUARD" || exit 1
[[ $# == 2 && "$1" =~ ^[1-9][0-9]*$ && "$2" =~ ^(config|full)$ ]] || exit 1
probe="$(cat <<'PROBE'
set -euo pipefail
export LC_ALL=C
[[ -z "${APT_CONFIG:-}" ]] || exit 1
# Only reuse the usual APT layout; custom paths require a fresh update.
paths="$(apt-config shell ETC Dir::Etc/d LISTS Dir::State::lists/d \
  SOURCES Dir::Etc::sourcelist/f PARTS Dir::Etc::sourceparts/d \
  CONFIG Dir::Etc::main/f CONFIGPARTS Dir::Etc::parts/d \
  TRUSTED Dir::Etc::trusted/f TRUSTEDPARTS Dir::Etc::trustedparts/d \
  PREF Dir::Etc::preferences/f PREFPARTS Dir::Etc::preferencesparts/d \
  AUTH Dir::Etc::netrc/f AUTHPARTS Dir::Etc::netrcparts/d)"
while IFS= read -r line; do
  case "$line" in
    "ETC='/etc/apt/'"|"LISTS='/var/lib/apt/lists/'"|\
    "SOURCES='/etc/apt/sources.list'"|"PARTS='/etc/apt/sources.list.d/'"|\
    "CONFIG='/etc/apt/apt.conf'"|"CONFIGPARTS='/etc/apt/apt.conf.d/'"|\
    "TRUSTED='/etc/apt/trusted.gpg'"|"TRUSTEDPARTS='/etc/apt/trusted.gpg.d/'"|\
    "PREF='/etc/apt/preferences'"|"PREFPARTS='/etc/apt/preferences.d/'"|\
    "AUTH='/etc/apt/auth.conf'"|"AUTHPARTS='/etc/apt/auth.conf.d/'") ;;
    *) exit 1 ;;
  esac
done <<< "$paths"
grep -Fxq "ETC='/etc/apt/'" <<< "$paths"
grep -Fxq "LISTS='/var/lib/apt/lists/'" <<< "$paths"
grep -Fxq "SOURCES='/etc/apt/sources.list'" <<< "$paths"
grep -Fxq "PARTS='/etc/apt/sources.list.d/'" <<< "$paths"
[[ -d /etc/apt && -d /var/lib/apt/lists && ! -L /var/lib/apt/lists ]]
effective="$(apt-config dump)"
# apt-get can apply binary-specific directory overrides not resolved by apt-config.
if grep -Eiq '^Binary::apt-get::(Dir|RootDir)([ :]|$)' <<< "$effective"; then exit 1; fi
roots=(/etc/apt)
[[ ! -d /usr/share/keyrings ]] || roots+=(/usr/share/keyrings)
# Hash effective settings and the contents of the small configuration/key
# files. Follow file symlinks so changes to the referenced files are visible.
# Never print configuration (it can contain credentials) outside this probe.
config="$(
  {
    printf '%s\n' "$paths"
    printf '%s\n' "$effective"
    find -L "${roots[@]}" -type f -print0 | sort -z | xargs -0 -r sha256sum -- || exit 1
  } | sha256sum
)"
config="${config%% *}"
[[ "$config" =~ ^[0-9a-f]{64}$ ]]
if [[ "$1" == config ]]; then
  printf '%s\n' "$config"
  exit 0
fi
# Index files are potentially huge. Device/inode, length and nanosecond
# mtime/ctime detect ordinary replacement and modification without rereading
# package indexes. Exclude the lock file, which does not carry package data.
unexpected="$(find /var/lib/apt/lists -mindepth 1 ! -type f ! -type d -print -quit)"
[[ -z "$unexpected" ]]
indexes="$(find /var/lib/apt/lists -type f ! -path /var/lib/apt/lists/lock -print -quit)"
[[ -n "$indexes" ]]
if [[ -d /var/lib/apt/lists/partial ]]; then
  partial="$(find /var/lib/apt/lists/partial -mindepth 1 -print -quit)"
  [[ -z "$partial" ]]
fi
lists="$(find /var/lib/apt/lists -type f ! -path /var/lib/apt/lists/lock \
  -printf '%p|%D|%i|%s|%T@|%C@\0' | sort -z | sha256sum)"
lists="${lists%% *}"
[[ "$lists" =~ ^[0-9a-f]{64}$ ]]
printf '%s:%s\n' "$config" "$lists"
PROBE
)" || exit 1
timeout 30 pct exec "$1" -- env LC_ALL=C DEBIAN_FRONTEND=noninteractive \
  bash -c "$probe" _ "$2" </dev/null 200>&-
