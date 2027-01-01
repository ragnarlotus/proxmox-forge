#!/bin/bash
# Caddy's delegated OS updater does not identify its installed package.
output="$(caddy version)" || exit 2
[[ "$output" =~ ^(v[0-9][A-Za-z0-9._+~-]{0,127})([[:space:]]|$) ]] || exit 2
printf '%s\n' "${BASH_REMATCH[1]}"
