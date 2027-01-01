#!/bin/bash
# Observe the executable, not the independent Web-Vault version.
version=
for binary in /opt/vaultwarden/bin/vaultwarden /usr/bin/vaultwarden; do
  [[ -x "$binary" ]] || continue
  output="$("$binary" --version)" || exit 2
  first_line="${output%%$'\n'*}"
  [[ "$first_line" =~ ^[Vv]aultwarden[[:space:]]+(v?[0-9][A-Za-z0-9._+~-]{0,127})$ ]] || exit 2
  token="${BASH_REMATCH[1]}"
  [[ -z "$version" || "${version#v}" == "${token#v}" ]] || exit 2
  version="$token"
done
[[ -n "$version" ]] || exit 2
printf '%s\n' "$version"
