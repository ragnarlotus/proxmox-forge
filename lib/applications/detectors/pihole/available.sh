#!/bin/bash
# Compare the verified installed Pi-hole Core version with its latest
# stable release; report version evidence independently of updater policy.
installed="${1:-}"
[[ "$installed" =~ ^v[0-9]+(\.[0-9]+){1,2}$ && ${#installed} -le 128 ]] || exit 2
checkout=/etc/.pihole
root="$(git -C "$checkout" rev-parse --show-toplevel)" || exit 2
[[ "$root" == "$checkout" ]] || exit 2
origin="$(git -C "$checkout" remote get-url origin)" || exit 2
[[ "$origin" == https://github.com/pi-hole/pi-hole || "$origin" == https://github.com/pi-hole/pi-hole.git ]] || exit 2
branch="$(git -C "$checkout" symbolic-ref --short HEAD)" || exit 2
[[ "$branch" == master ]] || exit 2
version="$(git -C "$checkout" describe --tags --exact-match HEAD)" || exit 2
[[ "$version" == "$installed" ]] || exit 2
release="$(curl --fail --silent --show-error --connect-timeout 3 --max-time 10 \
  --max-filesize 1048576 --proto '=https' --proto-redir '=https' \
  https://api.github.com/repos/pi-hole/pi-hole/releases/latest)" || exit 2
candidate="$(jq -er 'select(.draft == false and .prerelease == false) | .tag_name | strings' <<< "$release")" || exit 2
[[ "$candidate" =~ ^v[0-9]+(\.[0-9]+){1,2}$ && ${#candidate} -le 128 ]] || exit 2
if [[ "$installed" == "$candidate" ]]; then
  printf '%s\n' "$candidate"
  exit 1
fi
dpkg --compare-versions "${installed#v}" lt "${candidate#v}" || exit 2
printf '%s\n' "$candidate"
