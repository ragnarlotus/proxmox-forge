#!/bin/bash
# Read-only installed package snapshots and comparisons for guarded workflows.

forge_apt_snapshot() (
  set -o pipefail
  local target="$1"
  local format='${binary:Package}\t${Version}\t${db:Status-Abbrev}\n'
  if [[ "$target" == host ]]; then
    dpkg-query -W "-f=$format"
  elif [[ "$target" =~ ^[0-9]+$ ]]; then
    pct exec "$target" -- dpkg-query -W "-f=$format" </dev/null 200>&-
  else
    return 2
  fi | awk -F '\t' 'NF == 3 && $3 ~ /^ii/ && $1 != "" && $2 != "" { print $1 "\t" $2 }'
)

# For conditional post-update hooks, compare complete installed package states,
# including installations/removals/downgrades (not just the upgrade count).
forge_apt_snapshot_sorted() {
  local target="$1" path="$2"
  forge_apt_snapshot "$target" > "$path" && [[ -s "$path" ]] &&
    LC_ALL=C sort -o "$path" "$path"
}

# 0 changed, 1 unchanged, 2 unobservable.
forge_apt_state_changed() {
  local target="$1" before="$2" after="$3" rc
  [[ -s "$before" ]] || return 2
  forge_apt_snapshot_sorted "$target" "$after" || return 2
  cmp -s "$before" "$after"
  rc=$?
  case "$rc" in 0) return 1 ;; 1) return 0 ;; *) return 2 ;; esac
}

forge_apt_delta() {
  local before="$1" after="$2" changed="$3" old new result count=0
  [[ -s "$before" && -s "$after" ]] || return 1
  command -v dpkg >/dev/null 2>&1 || return 1
  awk -F '\t' '
    FNR == NR { installed[$1]=$2; next }
    ($1 in installed) && installed[$1] != $2 {
      print installed[$1] "\t" $2
    }
  ' "$before" "$after" > "$changed" || return 1

  while IFS=$'\t' read -r old new; do
    [[ -n "$old" && -n "$new" ]] || return 1
    dpkg --compare-versions "$old" lt "$new"
    result=$?
    case "$result" in
      0) count=$((count + 1)) ;;
      1) ;; # A downgrade or unchanged version is not an upgrade.
      *) return 1 ;;
    esac
  done < "$changed"
  printf '%s\n' "$count"
}
