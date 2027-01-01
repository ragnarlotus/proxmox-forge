#!/bin/bash
# Read the installed Core checkout without invoking Pi-hole's version
# command, which can run updatechecker and write the version cache.
checkout=/etc/.pihole
root="$(git -C "$checkout" rev-parse --show-toplevel)" || exit 2
[[ "$root" == "$checkout" ]] || exit 2
origin="$(git -C "$checkout" remote get-url origin)" || exit 2
[[ "$origin" == https://github.com/pi-hole/pi-hole || "$origin" == https://github.com/pi-hole/pi-hole.git ]] || exit 2
version="$(git -C "$checkout" describe --tags --exact-match HEAD)" || exit 2
[[ "$version" =~ ^v[0-9]+(\.[0-9]+){1,2}$ && ${#version} -le 128 ]] || exit 2
printf '%s\n' "$version"
