#!/bin/bash
# Describe installed Forge revisions using immutable annotated SemVer Git tags.
# Read-only library shared by the public CLI and guarded self-update.

forge_version_tag() {
  [[ "$1" =~ ^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]
}

forge_git_version() {
  local repo="$1" revision="$2" records type tag
  local -a matches=()
  records="$(git -C "$repo" for-each-ref --format='%(objecttype) %(refname:strip=2)' refs/tags)" || return 1
  while read -r type tag; do
    if [[ "$type" == tag ]] && forge_version_tag "$tag"; then
      matches+=(--match "$tag")
    fi
  done <<< "$records"
  if (( ${#matches[@]} )); then
    git -C "$repo" describe --always --abbrev=7 "${matches[@]}" "$revision"
  else
    git -C "$repo" rev-parse --short=7 "$revision"
  fi
}
